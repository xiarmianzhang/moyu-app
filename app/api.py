"""OpenAI 兼容接口客户端（DeepSeek / 硅基流动 / OpenRouter / 自建网关都能用）。

对外只暴露三样东西：
* :func:`build_request` —— 由设置构造 URL / headers / payload（可单测）
* :func:`parse_sse_line` —— 解析一行 SSE（可单测）
* :class:`ChatClient`    —— 流式请求，产出事件字典

事件字典格式::

    {"type": "reasoning", "text": "..."}   # 思考过程增量
    {"type": "content",   "text": "..."}   # 正文增量
    {"type": "usage",     "usage": {...}}  # 服务端 token 用量
    {"type": "finish",    "reason": "stop"}
    {"type": "done"}                        # [DONE]
    {"type": "error",     "message": "..."}
"""

from __future__ import annotations

import json
import time

try:  # 安卓/桌面都装了 requests；没装时退回标准库
    import requests

    _HAVE_REQUESTS = True
except Exception:  # pragma: no cover
    requests = None
    _HAVE_REQUESTS = False

import urllib.error
import urllib.request

CONNECT_TIMEOUT = 20
READ_TIMEOUT = 300

# 这些参数在部分服务商上会报 400，收到 400 时按顺序尝试去掉
_OPTIONAL_PARAMS = ["stream_options", "reasoning_effort", "thinking", "max_tokens", "temperature"]


class ApiError(Exception):
    def __init__(self, message, status=None, retryable=False):
        super().__init__(message)
        self.message = message
        self.status = status
        self.retryable = retryable

    def __str__(self):
        return self.message


class _UnsupportedParam(ApiError):
    def __init__(self, param, message):
        super().__init__(message)
        self.param = param


# --------------------------------------------------------------------- 构造

def build_request(settings, messages, stream=True):
    """把设置 + 消息列表翻译成一次 HTTP 请求的三要素。"""
    base = (settings.get("api_base") or "").strip().rstrip("/")
    if not base:
        raise ApiError("还没有填写 API 地址，请到「设置」里填写服务商 Base URL")
    url = base if base.endswith("/chat/completions") else base + "/chat/completions"

    api_key = (settings.get("api_key") or "").strip()
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream" if stream else "application/json",
    }
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    if "openrouter.ai" in base:
        headers["HTTP-Referer"] = "https://github.com/moyu-writer"
        headers["X-Title"] = "MoYu"

    style = settings.effective_style()
    thinking = bool(settings.get("thinking"))
    preset = settings.preset
    model = (settings.get("model") or "").strip()
    if not model:
        models = settings.model_list()
        model = models[0] if models else "deepseek-flash"

    payload = {
        "model": model,
        "messages": messages,
        "stream": bool(stream),
    }

    # ---- 思考模式：三种下发方式 ----
    if style == "model":
        if thinking and preset.get("thinking_model"):
            payload["model"] = preset["thinking_model"]
        elif not thinking and preset.get("plain_model") and payload["model"] == preset.get("thinking_model"):
            payload["model"] = preset["plain_model"]
    elif style == "thinking_param":
        # DeepSeek 新接口：思考默认是开的，所以必须显式关掉，否则「关思考」根本没效果
        payload["thinking"] = {"type": "enabled" if thinking else "disabled"}
        if thinking:
            payload["reasoning_effort"] = settings.effort_value()
    elif style == "effort":
        if thinking:
            payload["reasoning_effort"] = settings.effort_value()
    elif style == "budget":
        if thinking:
            payload["thinking"] = {"type": "enabled", "budget_tokens": settings.effort_value()}
        else:
            payload["thinking"] = {"type": "disabled"}

    temperature = settings.get("temperature")
    if temperature is not None and not (thinking and preset.get("thinking_ignores_temperature")):
        try:
            payload["temperature"] = round(float(temperature), 3)
        except (TypeError, ValueError):
            pass

    max_tokens = settings.get("max_tokens")
    # 0 / 空 = 不传，交给服务端默认（DeepSeek：非思考 8K，思考 64K，max 档 128K）
    if max_tokens:
        try:
            value = int(max_tokens)
            if value > 0:
                payload["max_tokens"] = value
        except (TypeError, ValueError):
            pass

    if stream:
        payload["stream_options"] = {"include_usage": True}

    extra = settings.get("extra_params") or {}
    if isinstance(extra, dict):
        payload.update(extra)

    for name in settings.get("skip_params") or []:
        payload.pop(name, None)

    return url, headers, payload


def normalize_usage(usage):
    try:
        prompt = int(usage.get("prompt_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
    except (TypeError, ValueError):
        prompt = completion = 0
    total = usage.get("total_tokens")
    try:
        total = int(total) if total else prompt + completion
    except (TypeError, ValueError):
        total = prompt + completion
    details = usage.get("completion_tokens_details") or {}
    try:
        reasoning_tokens = int(details.get("reasoning_tokens") or 0)
    except (TypeError, ValueError, AttributeError):
        reasoning_tokens = 0
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "reasoning_tokens": reasoning_tokens,
        "cache_hit_tokens": int(usage.get("prompt_cache_hit_tokens") or 0),
        "cache_miss_tokens": int(usage.get("prompt_cache_miss_tokens") or 0),
    }


# --------------------------------------------------------------------- 解析

def parse_sse_line(raw):
    """一行 SSE -> dict（不是数据行返回 None）。"""
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        try:
            line = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
    else:
        line = raw
    line = line.strip()
    if not line or line.startswith(":"):
        return None
    if line.startswith("event:"):
        return None
    if line.startswith("data:"):
        data = line[5:].strip()
    elif line.startswith("{") or line.startswith("["):
        data = line
    else:
        return None
    if data == "[DONE]":
        return {"type": "done"}
    try:
        return json.loads(data)
    except ValueError:
        return None


def events_from_chunk(obj):
    """把一条 SSE 的 JSON 解析成若干事件。"""
    events = []
    if not isinstance(obj, dict):
        return events
    if obj.get("type") == "done":
        events.append({"type": "done"})
        return events

    error = obj.get("error")
    if error:
        if isinstance(error, dict):
            message = error.get("message") or error.get("code") or json.dumps(error, ensure_ascii=False)
        else:
            message = str(error)
        events.append({"type": "error", "message": message})
        return events

    choices = obj.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta")
            if not isinstance(delta, dict):
                delta = choice.get("message") if isinstance(choice.get("message"), dict) else {}
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(reasoning, str) and reasoning:
                events.append({"type": "reasoning", "text": reasoning})
            content = delta.get("content")
            if isinstance(content, list):
                parts = []
                for item in content:
                    if isinstance(item, dict) and isinstance(item.get("text"), str):
                        parts.append(item["text"])
                content = "".join(parts)
            if isinstance(content, str) and content:
                events.append({"type": "content", "text": content})
            if choice.get("finish_reason"):
                events.append({"type": "finish", "reason": choice["finish_reason"]})

    usage = obj.get("usage")
    if isinstance(usage, dict):
        events.append({"type": "usage", "usage": normalize_usage(usage)})
    return events


def _explain_status(status, body):
    """把 HTTP 错误翻译成人话。"""
    detail = ""
    if body:
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                err = parsed.get("error")
                if isinstance(err, dict):
                    detail = err.get("message") or ""
                elif isinstance(err, str):
                    detail = err
                detail = detail or parsed.get("message") or parsed.get("detail") or ""
        except ValueError:
            detail = body.strip()[:300]
    if status == 400:
        prefix = "请求被拒绝（400）"
    elif status == 401:
        prefix = "API Key 无效或未填写（401）"
    elif status == 402:
        prefix = "账户余额不足（402）"
    elif status == 403:
        prefix = "没有访问权限（403）"
    elif status == 404:
        prefix = "接口地址不存在（404），请检查 Base URL 是否以 /v1 结尾"
    elif status == 429:
        prefix = "请求太频繁或额度用尽（429），稍后再试"
    elif status and status >= 500:
        prefix = "服务端错误（%d），稍后重试" % status
    else:
        prefix = "请求失败（%s）" % status
    return prefix + ("：" + detail[:400] if detail else "")


def _detect_bad_param(status, message):
    if status != 400:
        return None
    text = (message or "").lower()
    for name in _OPTIONAL_PARAMS:
        if name in text:
            return name
    return None


# --------------------------------------------------------------------- 客户端

class ChatClient:
    def __init__(self, settings):
        self.settings = settings

    # -- 流式 -----------------------------------------------------------
    def stream(self, messages, cancel=None):
        url, headers, payload = build_request(self.settings, messages, stream=True)
        attempts = 0
        while True:
            attempts += 1
            try:
                for event in self._stream_once(url, headers, payload, cancel):
                    yield event
                return
            except _UnsupportedParam as exc:
                if attempts >= 3 or not self._drop_param(payload, exc.param):
                    raise
            except ApiError:
                raise

    def _drop_param(self, payload, name):
        if name in payload:
            payload.pop(name, None)
            skip = list(self.settings.get("skip_params") or [])
            if name not in skip:
                skip.append(name)
                self.settings.set("skip_params", skip)
            return True
        return False

    def _stream_once(self, url, headers, payload, cancel):
        if _HAVE_REQUESTS:
            source = self._raw_lines_requests(url, headers, payload)
        else:
            source = self._raw_lines_urllib(url, headers, payload)
        finished = False
        for raw in source:
            if cancel is not None and cancel.is_set():
                return
            obj = parse_sse_line(raw)
            if obj is None:
                continue
            for event in events_from_chunk(obj):
                if event["type"] == "done":
                    return
                if event["type"] == "error":
                    raise ApiError(event["message"], retryable=True)
                if event["type"] == "finish":
                    finished = True
                yield event
        if cancel is not None and cancel.is_set():
            return
        if not finished:
            yield {"type": "finish", "reason": "stop"}

    # -- 传输层 ---------------------------------------------------------
    def _raw_lines_requests(self, url, headers, payload):
        try:
            resp = requests.post(
                url, headers=headers, json=payload, stream=True,
                timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            )
        except requests.exceptions.Timeout:
            raise ApiError("连接超时，请检查网络或 API 地址")
        except requests.exceptions.RequestException as exc:
            raise ApiError("网络错误：%s" % exc)
        try:
            if resp.status_code >= 400:
                body = ""
                try:
                    body = resp.text
                except Exception:
                    body = ""
                message = _explain_status(resp.status_code, body)
                bad = _detect_bad_param(resp.status_code, body)
                if bad:
                    raise _UnsupportedParam(bad, message)
                raise ApiError(message, resp.status_code, retryable=resp.status_code in (429, 502, 503, 504))
            for raw in resp.iter_lines(chunk_size=512):
                if raw:
                    yield raw
        finally:
            resp.close()

    def _raw_lines_urllib(self, url, headers, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            resp = urllib.request.urlopen(req, timeout=READ_TIMEOUT)
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")
            except Exception:
                pass
            message = _explain_status(exc.code, body)
            bad = _detect_bad_param(exc.code, body)
            if bad:
                raise _UnsupportedParam(bad, message)
            raise ApiError(message, exc.code, retryable=exc.code in (429, 502, 503, 504))
        except urllib.error.URLError as exc:
            raise ApiError("网络错误：%s" % getattr(exc, "reason", exc))
        except OSError as exc:
            raise ApiError("网络错误：%s" % exc)
        try:
            for raw in resp:
                if raw:
                    yield raw
        finally:
            try:
                resp.close()
            except Exception:
                pass

    # -- 非流式 ---------------------------------------------------------
    def complete(self, messages):
        """非流式请求，一次性拿回完整结果。"""
        url, headers, payload = build_request(self.settings, messages, stream=False)
        payload.pop("stream_options", None)
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            if _HAVE_REQUESTS:
                resp = requests.post(url, headers=headers, data=data, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
                status = resp.status_code
                body = resp.text
            else:
                req = urllib.request.Request(url, data=data, headers=headers, method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=READ_TIMEOUT) as r:
                        status = r.status
                        body = r.read().decode("utf-8", "replace")
                except urllib.error.HTTPError as exc:
                    status = exc.code
                    body = exc.read().decode("utf-8", "replace")
        except Exception as exc:
            raise ApiError("网络错误：%s" % exc)
        if status >= 400:
            raise ApiError(_explain_status(status, body), status)
        try:
            obj = json.loads(body)
        except ValueError:
            raise ApiError("返回内容不是 JSON：%s" % body[:200])
        events = events_from_chunk(obj)
        text = "".join(e["text"] for e in events if e["type"] == "content")
        reasoning = "".join(e["text"] for e in events if e["type"] == "reasoning")
        usage = next((e["usage"] for e in events if e["type"] == "usage"), None)
        return {"content": text, "reasoning": reasoning, "usage": usage}

    # -- 测试连接 -------------------------------------------------------
    def probe(self):
        """测试 Key / 地址是否可用，返回一句人类可读的结论。"""
        base = (self.settings.get("api_base") or "").strip().rstrip("/")
        if not base:
            return False, "还没填 API 地址"
        models_url = base if base.endswith("/models") else base + "/models"
        headers = {}
        key = (self.settings.get("api_key") or "").strip()
        if key:
            headers["Authorization"] = "Bearer " + key
        if _HAVE_REQUESTS:
            try:
                resp = requests.get(models_url, headers=headers, timeout=15)
                if resp.status_code == 200:
                    try:
                        items = resp.json().get("data") or []
                        names = [it.get("id") for it in items if isinstance(it, dict)]
                        return True, "连接正常，服务端报告 %d 个模型" % len(names)
                    except ValueError:
                        return True, "连接正常"
                if resp.status_code in (401, 403):
                    return False, "Key 被拒绝（%d）" % resp.status_code
            except Exception:
                pass
        # 部分服务商没有 /models，用一次极小的对话来探活
        try:
            result = self.complete([{"role": "user", "content": "ping"}])
            if result.get("content") is not None:
                return True, "连接正常（以一次极短对话验证）"
        except ApiError as exc:
            return False, str(exc)
        return False, "无法确认连接状态"


def preview_request(settings, messages, stream=True):
    """设置页里展示请求预览用：隐藏 Authorization，返回字符串。"""
    _url, headers, payload = build_request(settings, messages, stream=stream)
    safe_headers = dict(headers)
    if "Authorization" in safe_headers:
        safe_headers["Authorization"] = "Bearer ******"
    return json.dumps({"headers": safe_headers, "body": payload}, ensure_ascii=False, indent=2)
