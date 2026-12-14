"""核心逻辑单元测试（不依赖 Kivy，可以直接在桌面跑）：

    cd moyu && python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import exporter, md2kivy, tokens  # noqa: E402
from app.api import (  # noqa: E402
    ApiError,
    build_request,
    events_from_chunk,
    normalize_usage,
    parse_sse_line,
)
from app.config import Settings, default_data_dir  # noqa: E402
from app.engine import ChatSession  # noqa: E402
from app.store import Store, new_conversation, new_message  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_TMP = os.path.join(ROOT, ".testtmp")


def make_dir(prefix):
    """在工作区内建临时目录（系统 Temp 目录可能受沙箱限制）。"""
    os.makedirs(TEST_TMP, exist_ok=True)
    path = os.path.join(TEST_TMP, "%s-%s" % (prefix, uuid.uuid4().hex[:8]))
    os.makedirs(path, exist_ok=True)
    return path


class SettingsCase(unittest.TestCase):
    def setUp(self):
        self.dir = make_dir("moyu-test")
        self.settings = Settings(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_defaults_and_preset(self):
        self.assertEqual(self.settings.get("preset"), "deepseek")
        # DeepSeek 2026 版接口本身就支持思考开关 + reasoning_effort
        self.assertEqual(self.settings.effective_style(), "thinking_param")
        self.assertTrue(self.settings.supports_effort())
        self.assertEqual(self.settings.get("model"), "deepseek-flash")
        self.assertEqual(self.settings.context_window(), 1048576)
        self.settings.apply_preset("openrouter")
        self.assertEqual(self.settings.effective_style(), "effort")
        self.assertTrue(self.settings.supports_effort())

    def test_toggle_thinking_flag(self):
        self.assertFalse(self.settings.get("thinking"))
        self.assertTrue(self.settings.toggle_thinking())
        self.assertTrue(self.settings.get("thinking"))
        self.assertFalse(self.settings.toggle_thinking())
        self.assertFalse(self.settings.get("thinking"))

    def test_thinking_switch_keeps_model_for_param_style(self):
        # thinking_param 风格下开关不该动模型名
        self.settings.set("model", "deepseek-v4-pro")
        self.settings.toggle_thinking()
        self.assertEqual(self.settings.get("model"), "deepseek-v4-pro")

    def test_model_style_still_switches_model(self):
        # 老服务商（只有思考/非思考两个模型名）仍然走 model 风格
        from app import config as config_module

        config_module.PRESETS["legacy-test"] = {
            "label": "Legacy",
            "api_base": "https://legacy.example.com/v1",
            "models": ["plain-model"],
            "thinking_style": "model",
            "thinking_model": "thinking-model",
            "plain_model": "plain-model",
            "context_window": 8192,
            "supports_effort": False,
            "note": "",
        }
        try:
            self.settings.apply_preset("legacy-test")
            self.settings.toggle_thinking()
            self.assertEqual(self.settings.get("model"), "thinking-model")
            self.settings.toggle_thinking()
            self.assertEqual(self.settings.get("model"), "plain-model")
        finally:
            config_module.PRESETS.pop("legacy-test", None)

    def test_effort_mapping_per_provider(self):
        # DeepSeek: low/high/max
        self.assertEqual(self.settings.effort_value_for("low"), "low")
        self.assertEqual(self.settings.effort_value_for("medium"), "high")
        self.assertEqual(self.settings.effort_value_for("high"), "max")
        # OpenRouter: low/medium/high
        self.settings.apply_preset("openrouter")
        self.assertEqual(self.settings.effort_value_for("medium"), "medium")
        self.assertEqual(self.settings.effort_value_for("high"), "high")
        # SiliconFlow: budget tokens
        self.settings.apply_preset("siliconflow")
        self.assertEqual(self.settings.effort_value_for("low"), 2048)
        self.assertIn("budget_tokens", self.settings.effort_hint("low"))

    def test_request_preview(self):
        self.settings.set("thinking", True)
        self.settings.set("effort", "high")
        self.assertIn("reasoning_effort: max", self.settings.request_preview())
        self.settings.set("thinking", False)
        self.assertIn("disabled", self.settings.request_preview())

    def test_legacy_model_migration(self):
        from app.config import Settings as SettingsClass

        path = os.path.join(self.dir, "settings.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"preset": "deepseek", "model": "deepseek-reasoner",
                       "models": ["deepseek-chat", "deepseek-reasoner"],
                       "context_window": 131072, "max_tokens": 8192}, fh)
        migrated = SettingsClass(self.dir).load()
        self.assertEqual(migrated.get("model"), "deepseek-flash")
        self.assertEqual(migrated.get("models"), ["deepseek-flash"])
        self.assertEqual(migrated.get("context_window"), 1048576)
        self.assertEqual(migrated.get("max_tokens"), 0)

    def test_cycle_effort(self):
        self.settings.set("effort", "low")
        self.assertEqual(self.settings.cycle_effort(), "medium")
        self.assertEqual(self.settings.cycle_effort(), "high")
        self.assertEqual(self.settings.cycle_effort(), "low")

    def test_save_load_roundtrip(self):
        self.settings.set("api_key", "sk-test-123")
        self.settings.set("theme", "light")
        self.assertTrue(self.settings.save())
        other = Settings(self.dir).load()
        self.assertEqual(other.get("api_key"), "sk-test-123")
        self.assertEqual(other.get("theme"), "light")

    def test_unknown_keys_preserved(self):
        self.settings.data["future_option"] = 42
        self.settings.save()
        other = Settings(self.dir).load()
        self.assertEqual(other.get("future_option"), 42)


class TokenCase(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(tokens.estimate_tokens(""), 0)

    def test_chinese_vs_english(self):
        zh = tokens.estimate_tokens("今天天气很好，我们一起去公园散步吧。")
        en = tokens.estimate_tokens("The weather is nice today, let us go for a walk.")
        self.assertGreater(zh, 8)
        self.assertLess(zh, 30)
        self.assertGreater(en, 5)
        self.assertLess(en, 25)

    def test_monotonic(self):
        base = "长文写作需要一个清晰的结构。"
        self.assertLess(tokens.estimate_tokens(base), tokens.estimate_tokens(base * 4))

    def test_format(self):
        self.assertEqual(tokens.format_tokens(999), "999")
        self.assertEqual(tokens.format_tokens(1234), "1.2k")
        self.assertEqual(tokens.format_tokens(1000000), "1M")

    def test_message_usage_prefers_server(self):
        msg = {"content": "abcdef", "usage": {"prompt_tokens": 10, "completion_tokens": 20}}
        self.assertEqual(tokens.message_usage(msg)[:3], (10, 20, 30))

    def test_conversation_stats(self):
        conv = {
            "messages": [
                {"role": "user", "content": "你好"},
                {"role": "assistant", "content": "你好呀", "usage": {"prompt_tokens": 5, "completion_tokens": 3}},
            ]
        }
        stats = tokens.conversation_stats(conv)
        self.assertEqual(stats["completion_tokens"], 3)
        self.assertEqual(stats["context_tokens"], 8)


class RequestCase(SettingsCase):
    def _messages(self):
        return [{"role": "user", "content": "写一篇关于秋天的散文"}]

    def test_deepseek_thinking_params(self):
        self.settings.set("thinking", True)
        self.settings.set("model", "deepseek-flash")
        self.settings.set("effort", "high")
        url, headers, payload = build_request(self.settings, self._messages())
        self.assertEqual(url, "https://api.deepseek.com/v1/chat/completions")
        self.assertEqual(payload["model"], "deepseek-flash")
        self.assertEqual(payload["thinking"], {"type": "enabled"})
        self.assertEqual(payload["reasoning_effort"], "max")
        self.assertTrue(payload["stream"])
        self.assertEqual(payload["stream_options"], {"include_usage": True})
        self.assertNotIn("Authorization", headers)
        self.assertNotIn("max_tokens", payload)  # 0 = 不传

    def test_thinking_off_is_explicit(self):
        # DeepSeek 默认开启思考，所以「关」必须显式下发 disabled
        self.settings.set("thinking", False)
        _u, _h, payload = build_request(self.settings, self._messages())
        self.assertEqual(payload["thinking"], {"type": "disabled"})
        self.assertNotIn("reasoning_effort", payload)
        self.assertEqual(payload["temperature"], 0.7)

    def test_thinking_ignores_temperature(self):
        self.settings.set("thinking", True)
        _u, _h, payload = build_request(self.settings, self._messages())
        self.assertNotIn("temperature", payload)

    def test_max_tokens_sent_when_positive(self):
        self.settings.set("max_tokens", 16384)
        _u, _h, payload = build_request(self.settings, self._messages())
        self.assertEqual(payload["max_tokens"], 16384)

    def test_effort_style_sends_reasoning_effort(self):
        self.settings.apply_preset("openrouter")
        self.settings.set("thinking", True)
        self.settings.set("effort", "high")
        _u, _h, payload = build_request(self.settings, self._messages())
        self.assertEqual(payload["reasoning_effort"], "high")

    def test_budget_style_sends_thinking_budget(self):
        self.settings.apply_preset("siliconflow")
        self.settings.set("thinking", True)
        self.settings.set("effort", "low")
        _u, _h, payload = build_request(self.settings, self._messages())
        self.assertEqual(payload["thinking"], {"type": "enabled", "budget_tokens": 2048})

    def test_budget_style_disabled(self):
        self.settings.apply_preset("siliconflow")
        self.settings.set("thinking", False)
        _u, _h, payload = build_request(self.settings, self._messages())
        self.assertEqual(payload["thinking"], {"type": "disabled"})

    def test_auth_and_custom_url(self):
        self.settings.set("api_key", "sk-abc")
        self.settings.set("api_base", "https://example.com/v1/")
        url, headers, _payload = build_request(self.settings, self._messages())
        self.assertEqual(url, "https://example.com/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer sk-abc")

    def test_full_endpoint_url_kept(self):
        self.settings.set("api_base", "https://example.com/v1/chat/completions")
        url, _h, _p = build_request(self.settings, self._messages())
        self.assertEqual(url, "https://example.com/v1/chat/completions")

    def test_extra_params_and_skip(self):
        self.settings.set("extra_params", {"top_p": 0.9, "presence_penalty": 0.2})
        _u, _h, payload = build_request(self.settings, self._messages())
        self.assertEqual(payload["top_p"], 0.9)
        self.settings.set("skip_params", ["temperature"])
        _u, _h, payload = build_request(self.settings, self._messages())
        self.assertNotIn("temperature", payload)

    def test_empty_base_raises(self):
        self.settings.set("api_base", "")
        with self.assertRaises(ApiError):
            build_request(self.settings, self._messages())


class SseCase(unittest.TestCase):
    def test_parse_data_line(self):
        obj = parse_sse_line(b'data: {"choices":[{"delta":{"content":"hi"}}]}')
        self.assertEqual(obj["choices"][0]["delta"]["content"], "hi")

    def test_parse_done_and_noise(self):
        self.assertEqual(parse_sse_line(b"data: [DONE]"), {"type": "done"})
        self.assertIsNone(parse_sse_line(b": keep-alive"))
        self.assertIsNone(parse_sse_line(b"event: message"))
        self.assertIsNone(parse_sse_line(b""))

    def test_reasoning_and_content_events(self):
        chunk = {
            "choices": [{"delta": {"reasoning_content": "先想想", "content": "开头"}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
        }
        events = events_from_chunk(chunk)
        kinds = [e["type"] for e in events]
        self.assertIn("reasoning", kinds)
        self.assertIn("content", kinds)
        self.assertIn("usage", kinds)
        usage = [e for e in events if e["type"] == "usage"][0]["usage"]
        self.assertEqual(usage["total_tokens"], 15)

    def test_error_event(self):
        events = events_from_chunk({"error": {"message": "invalid key"}})
        self.assertEqual(events[0]["type"], "error")
        self.assertEqual(events[0]["message"], "invalid key")

    def test_content_list_form(self):
        chunk = {"choices": [{"delta": {"content": [{"type": "text", "text": "多模态"}]}}]}
        events = events_from_chunk(chunk)
        self.assertEqual(events[0]["text"], "多模态")

    def test_normalize_usage_cache(self):
        usage = normalize_usage({"prompt_tokens": 100, "completion_tokens": 20, "prompt_cache_hit_tokens": 64})
        self.assertEqual(usage["cache_hit_tokens"], 64)
        self.assertEqual(usage["total_tokens"], 120)

    def test_normalize_usage_reasoning_tokens(self):
        usage = normalize_usage({
            "prompt_tokens": 30,
            "completion_tokens": 500,
            "total_tokens": 530,
            "completion_tokens_details": {"reasoning_tokens": 420},
        })
        self.assertEqual(usage["reasoning_tokens"], 420)

    def test_reasoning_tokens_fallback_estimate(self):
        msg = {"content": "答案", "reasoning": "先想一想这个问题的结构。"}
        value, real = tokens.message_reasoning_tokens(msg)
        self.assertFalse(real)
        self.assertGreater(value, 3)
        msg["usage"] = {"reasoning_tokens": 99}
        self.assertEqual(tokens.message_reasoning_tokens(msg), (99, True))

    def test_conversation_stats_counts_reasoning(self):
        conv = {"messages": [
            {"role": "user", "content": "问"},
            {"role": "assistant", "content": "答",
             "usage": {"prompt_tokens": 10, "completion_tokens": 50, "reasoning_tokens": 40}},
        ]}
        stats = tokens.conversation_stats(conv)
        self.assertEqual(stats["reasoning_tokens"], 40)


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.dir = make_dir("moyu-store")
        self.store = Store(self.dir).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_create_and_persist(self):
        conv = self.store.create(model="deepseek-chat")
        conv["messages"].append(new_message("user", "写点东西"))
        self.store.touch(conv, auto_title_from="写点东西")
        self.store.save()
        other = Store(self.dir).load()
        self.assertEqual(len(other.conversations), 1)
        self.assertEqual(other.current["title"], "写点东西")
        self.assertEqual(other.current["messages"][0]["content"], "写点东西")

    def test_delete_and_select(self):
        a = self.store.create()
        b = self.store.create()
        self.assertTrue(self.store.select(a["id"]))
        self.assertEqual(self.store.current["id"], a["id"])
        self.assertTrue(self.store.delete(b["id"]))
        self.assertEqual(len(self.store.conversations_sorted), 1)
        self.store.delete(a["id"])
        self.assertIsNone(self.store.current)

    def test_rename(self):
        conv = self.store.create()
        self.store.rename(conv["id"], "  新标题  ")
        self.assertEqual(self.store.current["title"], "新标题")


class ExporterCase(SettingsCase):
    def _conv(self):
        conv = new_conversation("秋天的散文", "deepseek-reasoner", True, "high")
        conv["messages"].append(new_message("user", "写一篇散文"))
        assistant = new_message("assistant", "秋天来了，风把树叶吹得沙沙响。", "先想结构，再写细节。")
        assistant["usage"] = {"prompt_tokens": 120, "completion_tokens": 340, "total_tokens": 460}
        assistant["duration"] = 12.5
        conv["messages"].append(assistant)
        return conv

    def test_markdown_content(self):
        text = exporter.conversation_to_markdown(self._conv(), self.settings)
        self.assertIn("# 秋天的散文", text)
        self.assertIn("`deepseek-reasoner`", text)
        self.assertIn("开启（高强度）", text)
        self.assertIn("## 用户", text)
        self.assertIn("## 助手", text)
        self.assertIn("<details>", text)
        self.assertIn("先想结构，再写细节。", text)
        self.assertIn("秋天来了", text)
        self.assertIn("输入 120", text)
        self.assertIn("输出 340", text)

    def test_export_file(self):
        out = os.path.join(self.dir, "out")
        path = exporter.export_markdown(self._conv(), out, self.settings)
        self.assertTrue(os.path.exists(path))
        self.assertTrue(path.endswith(".md"))
        with open(path, encoding="utf-8") as fh:
            self.assertIn("秋天的散文", fh.read())

    def test_export_all(self):
        out = os.path.join(self.dir, "out")
        path = exporter.export_all([self._conv(), self._conv()], out, self.settings)
        with open(path, encoding="utf-8") as fh:
            self.assertIn("全部对话", fh.read())

    def test_safe_filename(self):
        self.assertEqual(exporter.safe_filename('a/b:c*d?"e"'), "a_b_c_d_e")
        self.assertEqual(exporter.safe_filename("   "), "conversation")
        self.assertEqual(len(exporter.safe_filename("长" * 80)), 40)


class MarkdownCase(unittest.TestCase):
    def test_bold_and_heading(self):
        blocks = md2kivy.to_kivy_blocks("# 标题\n\n这是**重点**内容。")
        self.assertTrue(any("[b][size=" in b for b in blocks))
        self.assertTrue(any("[b]重点[/b]" in b for b in blocks))

    def test_escape_brackets(self):
        blocks = md2kivy.to_kivy_blocks("数组 a[0] 的写法")
        joined = "".join(blocks)
        self.assertIn("&bl;0&br;", joined)

    def test_code_block(self):
        md = "```python\nprint('hi')\n```"
        blocks = md2kivy.to_kivy_blocks(md)
        joined = "".join(blocks)
        self.assertIn("[font=Mono]", joined)
        self.assertIn("print", joined)

    def test_list_and_quote(self):
        blocks = md2kivy.to_kivy_blocks("- 第一点\n- 第二点\n\n> 引用一句")
        joined = "".join(blocks)
        self.assertIn("•", joined)
        self.assertIn("▏", joined)

    def test_placeholder_not_leaked(self):
        blocks = md2kivy.to_kivy_blocks("**粗体**和`code()`和[链接](https://a.com)")
        joined = "".join(blocks)
        self.assertNotIn("\x01", joined)
        self.assertIn("[u][color=", joined)  # 链接高亮
        self.assertIn("[b]粗体[/b]", joined)
        self.assertIn("[font=Mono]", joined)

    def test_chinese_inline_code_keeps_default_font(self):
        # 等宽字体没有汉字，含中文的行内代码应退回默认字体，避免方框
        blocks = md2kivy.to_kivy_blocks("调用`参数`即可")
        joined = "".join(blocks)
        self.assertNotIn("[font=Mono]", joined)
        self.assertIn("参数", joined)

    def test_group_blocks_limits_each_label(self):
        blocks = ["x" * 400] * 10
        groups = md2kivy.group_blocks(blocks, max_chars=900)
        self.assertGreaterEqual(len(groups), 4)
        self.assertTrue(all(len(g) <= 1400 for g in groups))

    def test_table_separator_skipped(self):
        md = "| 章节 | 内容 |\n|---|---|\n| 一 | 开头 |"
        blocks = md2kivy.to_kivy_blocks(md)
        joined = "\n".join(blocks)
        self.assertNotIn("---", joined)
        self.assertIn("章节", joined)


class FakeClient:
    """模拟流式客户端，用来测引擎（不需要联网）。"""

    def __init__(self, chunks=None, error=None):
        self.chunks = chunks or ["你好", "，", "世界"]
        self.error = error
        self.requests = []

    def stream(self, messages, cancel=None):
        self.requests.append(messages)
        for text in self.chunks:
            if cancel is not None and cancel.is_set():
                return
            yield {"type": "content", "text": text}
            time.sleep(0.01)
        if self.error:
            raise ApiError(self.error)
        yield {"type": "usage", "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14}}
        yield {"type": "finish", "reason": "stop"}


class EngineCase(SettingsCase):
    def _session(self, client):
        conv = new_conversation()
        events = []
        session = ChatSession(
            conv,
            self.settings,
            emit=lambda event: events.append(event),
            on_update=lambda: None,
            client=client,
        )
        return conv, session, events

    def _wait(self, session, timeout=3.0):
        deadline = time.time() + timeout
        while session.busy and time.time() < deadline:
            time.sleep(0.01)

    def test_send_streams_and_records_usage(self):
        conv, session, events = self._session(FakeClient())
        self.assertTrue(session.send("  写一段  "))
        self._wait(session)
        self.assertEqual(conv["messages"][0]["content"], "写一段")
        assistant = conv["messages"][1]
        self.assertEqual(assistant["content"], "你好，世界")
        self.assertEqual(assistant["usage"]["total_tokens"], 14)
        kinds = [e["type"] for e in events]
        self.assertIn("user_added", kinds)
        self.assertIn("assistant_added", kinds)
        self.assertIn("content", kinds)
        self.assertIn("finally" if "finally" in kinds else "finished", kinds)

    def test_error_is_captured(self):
        conv, session, _events = self._session(FakeClient(error="接口炸了"))
        session.send("你好")
        self._wait(session)
        assistant = conv["messages"][-1]
        self.assertEqual(assistant["error"], "接口炸了")
        self.assertEqual(session.last_error, "接口炸了")

    def test_regenerate_removes_last_answer(self):
        conv, session, events = self._session(FakeClient())
        session.send("第一问")
        self._wait(session)
        self.assertEqual(len(conv["messages"]), 2)
        self.assertTrue(session.regenerate())
        self._wait(session)
        self.assertEqual(len(conv["messages"]), 2)
        self.assertEqual(conv["messages"][0]["content"], "第一问")
        self.assertIn("rebuild", [e["type"] for e in events])

    def test_build_messages_has_system_prompt(self):
        _conv, session, _events = self._session(FakeClient())
        conv = session.conv
        conv["messages"].append(new_message("user", "问题"))
        messages = session.build_messages()
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(messages[-1]["content"], "问题")

    def test_trim_keeps_last_user_message(self):
        conv, session, _events = self._session(FakeClient())
        self.settings.set("context_window", 400)
        for i in range(60):
            conv["messages"].append(new_message("user", "第%d轮问题，内容稍微长一点点。" % i))
            conv["messages"].append(new_message("assistant", "第%d轮回答，也写一点点内容。" % i))
        conv["messages"].append(new_message("user", "最后一问"))
        messages = session.build_messages()
        self.assertEqual(messages[-1]["content"], "最后一问")
        self.assertLess(len(messages), 60)
        self.assertGreaterEqual(len(messages), 2)

    def test_stop(self):
        class SlowClient:
            def stream(self, messages, cancel=None):
                for _ in range(100):
                    if cancel is not None and cancel.is_set():
                        return
                    yield {"type": "content", "text": "字"}
                    time.sleep(0.02)

        conv, session, _events = self._session(SlowClient())
        session.send("写长文")
        time.sleep(0.1)
        session.stop()
        self._wait(session, timeout=3)
        self.assertFalse(session.busy)


class DataDirCase(unittest.TestCase):
    def test_default_data_dir_is_writable(self):
        path = default_data_dir()
        self.assertTrue(os.path.isdir(path))


if __name__ == "__main__":
    unittest.main(verbosity=2)
