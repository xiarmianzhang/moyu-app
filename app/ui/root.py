"""主界面：把聊天、输入、面板、导出串起来。"""

from __future__ import annotations

from kivy.clock import Clock
from kivy.core.clipboard import Clipboard
from kivy.uix.boxlayout import BoxLayout

from .. import exporter
from ..config import VERSION
from ..platform_android import export_dir, is_android
from ..platform_android import toast as android_toast
from ..tasks import TaskManager
from ..tokens import conversation_stats, format_tokens
from .panels import ChatListSheet, EffortSheet, MenuSheet, ModelSheet, RenameSheet, SettingsSheet
from .widgets import ChatView, Composer, StatusBar, Toast, TopBar


class Root(BoxLayout):
    def __init__(self, app, **kwargs):
        kwargs.setdefault("orientation", "vertical")
        super().__init__(**kwargs)
        self.app = app
        self.settings = app.settings
        self.store = app.store
        self.theme = app.theme
        self._toast_widget = None
        # 所有会话共用一个任务管理器：可以同时跑多个，互不打断
        self.tasks = TaskManager(self.store, self.settings,
                                 emit=self._emit_threadsafe, on_update=self._persist)

        self.topbar = TopBar(self.theme, self.open_conversations, self.new_conversation, self.open_menu)
        self.statusbar = StatusBar(self.theme)
        self.chat = ChatView(self.theme)
        self.chat.size_hint_y = 1
        self.composer = Composer(
            self.theme,
            on_send=self.on_send,
            on_stop=self.on_stop,
            on_model=self.pick_model,
            on_thinking=self.toggle_thinking,
            on_effort=self.pick_effort,
        )
        self.add_widget(self.topbar)
        self.add_widget(self.statusbar)
        self.add_widget(self.chat)
        self.add_widget(self.composer)

        self.reload()
        Clock.schedule_once(self._maybe_onboard, 0.8)

    # ------------------------------------------------------------------ 状态
    def _maybe_onboard(self, *_args):
        if not (self.settings.get("api_key") or "").strip() and not self.settings.get("onboarded"):
            self._toast("先到「设置」里填 API Key，才能开始写作", long=True)
            self.open_settings()

    def _emit_threadsafe(self, event):
        Clock.schedule_once(lambda _dt: self._handle_event(event), 0)

    def _persist(self, conv=None):
        """落盘。注意：可能从子线程调用，所以这里不碰任何 UI。"""
        conv = conv if conv is not None else self.store.current
        if conv is None:
            return
        if (conv.get("title") or "新对话") == "新对话":
            # 自动起名：用第一条用户消息
            for message in reversed(conv.get("messages") or []):
                if message.get("role") == "user" and (message.get("content") or "").strip():
                    self.store.touch(conv, auto_title_from=message["content"])
                    break
        self.store.touch(conv)
        self.store.save()

    # ------------------------------------------------------------------ 渲染
    def reload(self):
        conv = self.store.current
        if conv is None:
            conv = self.store.create(model=self.settings.get("model"),
                                     thinking=bool(self.settings.get("thinking")),
                                     effort=self.settings.get("effort"))
        self.topbar.title.text = conv.get("title") or "新对话"
        self.chat.clear()
        self.chat.render(conv, self._on_row_action)
        self.composer.set_busy(self.tasks.is_busy(conv["id"]))
        self._refresh_composer()
        self._update_status()

    def _refresh_composer(self):
        model = self.settings.get("model") or "未选模型"
        if len(model) > 18:
            model = model[:17] + "…"
        effort = self.settings.effort_info()
        self.composer.set_state(model, bool(self.settings.get("thinking")),
                                effort["label"], self.settings.supports_effort())

    def _update_status(self):
        conv = self.store.current
        stats = conversation_stats(conv)
        window = self.settings.context_window() or 1
        percent = min(999, stats["context_tokens"] / float(window) * 100)
        text = "上下文 %s/%s · %.0f%% · 累计 ↑%s ↓%s" % (
            format_tokens(stats["context_tokens"]),
            format_tokens(window),
            percent,
            format_tokens(stats["prompt_tokens"]),
            format_tokens(stats["completion_tokens"]),
        )
        if stats.get("reasoning_tokens"):
            text += " · 思考 %s" % format_tokens(stats["reasoning_tokens"])
        running = self.tasks.busy_count()
        if running:
            text += " · 并行 %d" % running
        self.statusbar.text = "[color=%s]%s[/color]" % (self.theme["muted"], text)

    # ------------------------------------------------------------------ 事件
    def _handle_event(self, event):
        kind = event.get("type")
        conv = self.store.current
        current_id = (conv or {}).get("id")
        is_current = bool(event.get("conv_id")) and event["conv_id"] == current_id

        if kind in ("user_added", "assistant_added"):
            if not is_current:
                return
            message = event.get("message") or {}
            self.chat.add(message, self._on_row_action)
            self.chat.scroll_bottom()
            if kind == "user_added":
                self.topbar.title.text = conv.get("title") or "新对话"
            return

        if kind in ("content", "reasoning", "usage"):
            if not is_current:
                return  # 后台会话：内容已经在 dict 里，切回去再渲染
            row = self.chat.row_for_id(event.get("message_id"))
            if row is None:
                return
            if kind == "content":
                row.append_content(event.get("text") or "")
            elif kind == "reasoning":
                row.append_reasoning(event.get("text") or "")
            else:
                row.update_meta()
            return

        if kind == "error":
            if is_current:
                message = event.get("message") or {}
                row = self.chat.row_for_id(message.get("id"))
                if row is not None:
                    row.set_error(event.get("text") or "生成失败")
            return

        if kind == "finished":
            message = event.get("message") or {}
            if is_current:
                row = self.chat.row_for_id(message.get("id"))
                if row is not None:
                    if message.get("error"):
                        row.set_error(message["error"])
                    else:
                        row.finish()
                self.composer.set_busy(False)
                if event.get("cancelled"):
                    self._toast("已停止生成")
            elif event.get("conv_id"):
                self._notify_background(event["conv_id"], message)
            self._update_status()
            return

        if kind == "rebuild":
            if not is_current:
                return
            self.chat.render(conv, self._on_row_action)
            self.composer.set_busy(self.tasks.is_busy(current_id))
            self._update_status()

    def _notify_background(self, conv_id, message):
        """别的会话在后台跑完时提示一下，不打扰当前编辑。"""
        conv = self.store.get(conv_id)
        if conv is None:
            return  # 会话已经被删了
        title = (conv.get("title") or "对话")[:14]
        if message.get("error"):
            self._toast("《%s》生成失败" % title, long=True)
        else:
            self._toast("《%s》已生成完成" % title, long=True)

    # ------------------------------------------------------------------ 发送
    def on_send(self):
        text = self.composer.get_text()
        if not text:
            self._toast("先写点内容吧")
            return
        if not (self.settings.get("api_key") or "").strip() and "deepseek" in (self.settings.get("api_base") or ""):
            self._toast("还没填 API Key", long=True)
            self.open_settings()
            return
        conv = self.store.current
        if conv is None:
            return
        if self.tasks.is_busy(conv["id"]):
            self._toast("这个对话还在生成，先等等或点「停止」")
            return
        ok, reason = self.tasks.send(conv, text)
        if ok:
            self.composer.clear_text()
            self.composer.set_busy(True)
            self._update_status()
        elif reason == "limit":
            self._toast("最多同时跑 %d 个任务，先停一个再发" % self.tasks.max_parallel, long=True)
        elif reason == "busy":
            self._toast("还在生成中…")
        else:
            self._toast("先写点内容吧")

    def on_stop(self):
        conv = self.store.current
        if conv is not None and self.tasks.is_busy(conv["id"]):
            self.tasks.stop(conv["id"])
            self._toast("正在停止…")

    def regenerate(self):
        conv = self.store.current
        if conv is None:
            return
        ok, reason = self.tasks.regenerate(conv)
        if ok:
            self.composer.set_busy(True)
            self._update_status()
        elif reason == "limit":
            self._toast("最多同时跑 %d 个任务，先停一个再试" % self.tasks.max_parallel, long=True)
        else:
            self._toast("没有可以重试的回复")

    # ------------------------------------------------------------------ 消息操作
    def _on_row_action(self, name, message):
        if name == "复制":
            parts = []
            if message.get("reasoning"):
                parts.append("【思考过程】\n" + message["reasoning"])
            if message.get("content"):
                parts.append(message["content"])
            Clipboard.copy("\n\n".join(parts) or (message.get("content") or ""))
            self._toast("已复制到剪贴板")
        elif name == "重试":
            self._retry_from(message)
        elif name == "删":
            self._delete_message(message)

    def _retry_from(self, message):
        conv = self.store.current
        messages = conv.get("messages") or []
        if not messages or messages[-1].get("id") != message.get("id"):
            self._toast("只能重试最后一条回复")
            return
        self.regenerate()

    def _delete_message(self, message):
        conv = self.store.current
        messages = conv.get("messages") or []
        for index, item in enumerate(messages):
            if item.get("id") == message.get("id"):
                messages.pop(index)
                break
        else:
            return
        self.store.touch(conv)
        self.store.save()
        self.chat.render(conv, self._on_row_action)
        self._update_status()
        self._toast("已删除这条消息")

    # ------------------------------------------------------------------ 会话
    def new_conversation(self):
        self.store.create(model=self.settings.get("model"), thinking=bool(self.settings.get("thinking")),
                          effort=self.settings.get("effort"))
        self.reload()
        others = self.tasks.busy_count()
        if others:
            self._toast("新对话已创建（%d 个任务在后台继续）" % others, long=True)
        else:
            self._toast("新对话已创建")

    def open_conversation(self, cid):
        if self.store.select(cid):
            self.reload()
            if self.tasks.is_busy(cid):
                self._toast("这个对话正在生成，可以直接接着看", long=True)

    def delete_conversation(self, cid):
        self.tasks.forget(cid)
        self.store.delete(cid)
        if self.store.current is None:
            self.store.create(model=self.settings.get("model"))
        self.reload()

    def rename_current(self):
        conv = self.store.current
        if conv is not None:
            self.rename_conversation(conv)

    def rename_conversation(self, conv):
        RenameSheet(self.app, conv, on_done=self._apply_rename).open()

    def _apply_rename(self, conv, title):
        self.store.rename(conv["id"], title)
        if conv is self.store.current:
            self.topbar.title.text = conv.get("title") or "新对话"
        self._toast("已改名为「%s」" % (conv.get("title") or ""), long=True)

    # ------------------------------------------------------------------ 面板
    def open_conversations(self):
        ChatListSheet(self.app, self.open_conversation, self.export_current,
                      self.delete_conversation, self.new_conversation,
                      on_rename=self._apply_rename,
                      tasks=self.tasks).open()

    def open_settings(self):
        SettingsSheet(self.app, on_saved=self._after_settings).open()

    def _after_settings(self):
        self.settings.set("onboarded", True)
        self.settings.save()
        if (self.settings.get("theme") or "dark") != self.app.theme.get("name"):
            self.app.apply_theme()
            return
        self._refresh_composer()
        self._update_status()
        self._toast("设置已保存")

    def pick_model(self, *_args):
        ModelSheet(self.app, on_pick=lambda name: self._on_model_picked(name)).open()

    def _on_model_picked(self, name):
        self._refresh_composer()
        self._toast("已切换到 %s" % name)

    def toggle_thinking(self):
        self.settings.toggle_thinking()
        self.settings.save()
        self._refresh_composer()
        self._toast(self.settings.describe(), long=True)

    def pick_effort(self):
        if not self.settings.supports_effort():
            self._toast("当前服务商没有强度参数，只能开关思考；换 DeepSeek 官方/OpenRouter 等可调",
                        long=True)
            return
        EffortSheet(self.app, on_change=self._on_effort_changed).open()

    def _on_effort_changed(self):
        self._refresh_composer()
        self._toast(self.settings.describe())

    def open_menu(self):
        actions = [
            ("设置（API / 模型 / 提示词）", self.open_settings),
            ("重命名当前对话", self.rename_current),
            ("导出当前对话为 .md", lambda: self.export_current()),
            ("复制当前对话（Markdown）", self.copy_current),
            ("导出全部对话", lambda: self.export_current(all_conversations=True)),
            ("切换深色 / 浅色", self.app.toggle_theme),
            ("关于墨语", self._show_about),
        ]
        MenuSheet(self.app, actions).open()

    # ------------------------------------------------------------------ 导出
    def export_current(self, conv=None, all_conversations=False):
        conv = conv or self.store.current
        if not conv or not (conv.get("messages") or []):
            self._toast("这个对话还没有内容")
            return None
        target_dir = export_dir(self.app.data_dir)
        try:
            if all_conversations:
                path = exporter.export_all(self.store.conversations_sorted, target_dir, self.settings)
            else:
                path = exporter.export_markdown(conv, target_dir, self.settings)
        except OSError as exc:
            self._toast("导出失败：%s" % exc, long=True)
            return None
        self._toast("已导出到：\n%s" % path, long=True)
        return path

    def copy_current(self):
        conv = self.store.current
        if not conv or not (conv.get("messages") or []):
            self._toast("这个对话还没有内容")
            return
        text = exporter.conversation_to_markdown(conv, self.settings)
        Clipboard.copy(text)
        self._toast("整段 Markdown 已复制")

    def _show_about(self):
        self._toast("墨语 v%s · 长文写作客户端 · 本地存储" % VERSION, long=True)

    # ------------------------------------------------------------------ 提示
    def _toast(self, text, long=False):
        if is_android() and android_toast(text, long):
            return
        if not hasattr(self, "_toast_widget") or self._toast_widget is None:
            self._toast_widget = Toast(self.theme)
        try:
            self._toast_widget.show(text, 2.8 if long else 1.8)
        except Exception:
            pass
