"""对话引擎：负责拼上下文、发请求、流式回传事件。

刻意不 import kivy，方便在桌面上直接跑单元测试。
UI 层订阅 ``emit(event)`` 拿到增量（注意：emit 在子线程里被调用，
UI 需要自己转到主线程）。
"""

from __future__ import annotations

import threading
import time

from .api import ApiError, ChatClient
from .store import new_message
from .tokens import estimate_messages


class ChatSession:
    def __init__(self, conv, settings, emit, on_update=None, client=None):
        self.conv = conv
        self.settings = settings
        self._emit_raw = emit
        self.on_update = on_update
        self.client = client or ChatClient(settings)
        self.busy = False
        self.last_error = None
        self._cancel = threading.Event()
        self._thread = None
        self._started_at = 0.0

    # -- 事件 ------------------------------------------------------------
    def _emit(self, **event):
        # 带上会话 id：用户切走再回来时，UI 可以丢掉过期事件
        event.setdefault("conv_id", self.conv.get("id"))
        try:
            self._emit_raw(event)
        except Exception:
            pass

    def _persist(self):
        if self.on_update:
            try:
                self.on_update()
            except Exception:
                pass

    # -- 对外操作 --------------------------------------------------------
    def send(self, text):
        if self.busy:
            return False
        text = (text or "").strip()
        if not text:
            return False
        user = new_message("user", text)
        self.conv.setdefault("messages", []).append(user)
        self.conv["model"] = self.settings.get("model")
        self.conv["thinking"] = bool(self.settings.get("thinking"))
        self.conv["effort"] = self.settings.get("effort")
        self._emit(type="user_added", message=user)
        self._persist()
        self._start()
        return True

    def regenerate(self):
        """删掉最后一条助手消息，用同样的上文重开一轮。"""
        if self.busy:
            return False
        messages = self.conv.setdefault("messages", [])
        removed = False
        while messages and messages[-1].get("role") == "assistant":
            messages.pop()
            removed = True
        if removed:
            self._emit(type="rebuild")
            self._persist()
        if not messages or messages[-1].get("role") != "user":
            return False
        self._start()
        return True

    def stop(self):
        if self.busy:
            self._cancel.set()

    @property
    def stopping(self):
        return self._cancel.is_set()

    # -- 内部 ------------------------------------------------------------
    def _start(self):
        assistant = new_message("assistant", "")
        assistant["model"] = self.settings.get("model") or ""
        self.conv.setdefault("messages", []).append(assistant)
        self._emit(type="assistant_added", message=assistant)
        self._cancel = threading.Event()
        self.busy = True
        self._started_at = time.time()
        self._thread = threading.Thread(target=self._run, args=(assistant,), daemon=True)
        self._thread.start()

    def _run(self, assistant):
        cancelled = False
        error_text = None
        try:
            messages = self.build_messages()
            if not messages:
                raise ApiError("没有可发送的内容")
            for event in self.client.stream(messages, cancel=self._cancel):
                kind = event.get("type")
                if kind == "content":
                    assistant["content"] += event.get("text", "")
                    self._emit(type="content", message_id=assistant["id"], text=event.get("text", ""))
                elif kind == "reasoning":
                    assistant["reasoning"] += event.get("text", "")
                    self._emit(type="reasoning", message_id=assistant["id"], text=event.get("text", ""))
                elif kind == "usage":
                    assistant["usage"] = event.get("usage")
                    self._emit(type="usage", message_id=assistant["id"], usage=event.get("usage"))
                elif kind == "error":
                    raise ApiError(event.get("message") or "生成失败")
                if self._cancel.is_set():
                    cancelled = True
                    break
        except ApiError as exc:
            error_text = str(exc)
        except Exception as exc:  # 兜底，绝不让 App 崩掉
            error_text = "出错了：%s" % exc
        finally:
            self.busy = False
            assistant["duration"] = round(time.time() - self._started_at, 1)
            if self._cancel.is_set():
                cancelled = True
            if cancelled and not assistant["content"]:
                assistant["content"] = assistant["content"] or ""
            if error_text:
                assistant["error"] = error_text
                self.last_error = error_text
                self._emit(type="error", message=assistant, text=error_text)
            self._persist()
            self._emit(type="finished", message=assistant, cancelled=cancelled)

    # -- 上下文 ----------------------------------------------------------
    def build_messages(self):
        system = (self.settings.get("system_prompt") or "").strip()
        history = []
        for msg in self.conv.get("messages", []):
            role = msg.get("role")
            if role not in ("user", "assistant"):
                continue
            content = (msg.get("content") or "").strip()
            if not content:
                continue
            if msg.get("error") and not content:
                continue
            history.append({"role": role, "content": content})

        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.extend(history)
        return self._trim(messages)

    def _trim(self, messages):
        """超长对话时从最老的一轮开始丢，保证不撑爆上下文。"""
        try:
            window = int(self.settings.context_window())
        except (TypeError, ValueError):
            window = 131072
        try:
            reserve = int(self.settings.get("max_tokens") or 4096)
        except (TypeError, ValueError):
            reserve = 4096
        # 预留输出空间，但不要因为 max_tokens 设得比窗口还大就把预算压成 0
        budget = int(window * 0.92) - min(reserve, int(window * 0.4))
        budget = max(200, budget)
        if estimate_messages(messages) <= budget:
            return messages

        head = messages[0] if messages and messages[0]["role"] == "system" else None
        body = messages[1:] if head else list(messages)
        while len(body) > 1 and estimate_messages(([head] if head else []) + body) > budget:
            body.pop(0)
        # 保证最后一条一定是用户消息（否则接口会报错）
        while body and body[-1]["role"] != "user":
            body.pop()
        if not body:
            body = [{"role": "user", "content": "继续"}]
        return ([head] if head else []) + body
