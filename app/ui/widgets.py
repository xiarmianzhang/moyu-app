"""聊天界面的基础控件。

这里的控件都是纯 Python 构造（不用 .kv 文件），方便单独调试，
也避免打包时 kv 路径找不到的问题。
"""

from __future__ import annotations

import time

from kivy.clock import Clock
from kivy.graphics import Color, RoundedRectangle
from kivy.metrics import dp, sp
from kivy.properties import BooleanProperty, ListProperty, NumericProperty, StringProperty
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

from ..md2kivy import escape_markup, group_blocks, to_kivy_blocks
from ..theme import rgba
from ..tokens import estimate_tokens, format_tokens, message_reasoning_tokens, message_usage


# --------------------------------------------------------------------- 基础

class RoundBox(BoxLayout):
    """带圆角背景的容器。"""

    bg_color = ListProperty([0, 0, 0, 0])
    radius = NumericProperty(dp(12))

    def __init__(self, **kwargs):
        bg = kwargs.pop("bg_color", None)
        radius = kwargs.pop("radius", None)
        super().__init__(**kwargs)
        if bg is not None:
            self.bg_color = list(rgba(bg)) if isinstance(bg, str) else list(bg)
        if radius is not None:
            self.radius = radius
        with self.canvas.before:
            self._bg_instruction = Color(*self.bg_color)
            self._bg_rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[self.radius])
        self.bind(pos=self._sync_canvas, size=self._sync_canvas,
                  bg_color=self._sync_color, radius=self._sync_canvas)

    def _sync_canvas(self, *_args):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._bg_rect.radius = [self.radius]

    def _sync_color(self, *_args):
        self._bg_instruction.rgba = list(self.bg_color)


class Pill(ButtonBehavior, RoundBox):
    """胶囊按钮：思考开关、模型选择、底部操作都用它。"""

    active = BooleanProperty(False)
    text = StringProperty("")

    def __init__(self, text="", theme=None, active=False, font_size=None,
                 height=dp(28), padding_x=dp(11), **kwargs):
        theme = theme or {}
        self.theme = theme
        kwargs.setdefault("orientation", "horizontal")
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("padding", (padding_x, 0, padding_x, 0))
        kwargs.setdefault("radius", height / 2.0)
        super().__init__(**kwargs)
        self.height = height
        self._label = Label(
            text="",
            markup=True,
            font_size=sp(font_size if font_size is not None else theme.get("tiny_font", 11)),
            halign="center",
            valign="middle",
            size_hint=(None, None),
        )
        self._label.color = rgba(theme.get("muted", "#888888"))
        self.add_widget(self._label)
        self.text = text
        self.active = active
        self.bind(text=self._refresh_text, active=self._refresh_style)
        self._refresh_text()
        self._refresh_style()

    def _refresh_text(self, *_args):
        # 先解除宽度约束，量出真实文本宽度，再设回去；
        # 否则第二次改文案时会按旧宽度重新排版，出现「文字被截断/换行」。
        self._label.text_size = (None, None)
        self._label.text = "[b]%s[/b]" % escape_markup(self.text) if self.text else ""
        self._label.texture_update()
        width = self._label.texture_size[0] + self.padding[0] + self.padding[2]
        self.width = max(self.height, width)
        inner = max(dp(10), width - self.padding[0] - self.padding[2])
        self._label.width = inner
        self._label.height = self.height
        self._label.text_size = (inner, self.height)

    def set_colors(self, bg, fg):
        """直接指定底色/文字色（发送按钮忙时变红之类）。"""
        self.active = False
        self.bg_color = list(rgba(bg)) if isinstance(bg, str) else list(bg)
        self._label.color = rgba(fg) if isinstance(fg, str) else tuple(fg)

    def _refresh_style(self, *_args):
        theme = self.theme
        if self.active:
            self.bg_color = list(rgba(theme.get("accent", "#4D6BFE")))
            self._label.color = rgba(theme.get("accent_text", "#FFFFFF"))
        else:
            self.bg_color = list(rgba(theme.get("surface2", "#222222")))
            self._label.color = rgba(theme.get("muted", "#888888"))

    def on_state(self, _instance, state):
        self.opacity = 0.65 if state == "down" else 1.0


class FlatButton(Pill):
    """文字型小按钮（无底色）。"""

    def _refresh_style(self, *_args):
        theme = self.theme
        self.bg_color = list(rgba(theme.get("surface2", "#222222"), 0.0))
        self._label.color = rgba(theme.get("muted", "#888888"))

    def on_state(self, _instance, state):
        self.bg_color = list(rgba(self.theme.get("surface2", "#222222"), 0.9 if state == "down" else 0.0))


# --------------------------------------------------------------------- 富文本

class RichText(BoxLayout):
    """可增量追加的富文本块。

    * 流式阶段：直接往最后一个 Label 里塞纯文本（快，160ms 刷一次）
    * 结束阶段：整体重新按 Markdown 渲染，并按 900 字切块，
      避免单张纹理超过手机的 GL 纹理上限（长文写 5000 字也不会糊）
    """

    def __init__(self, theme, base_size=None, color=None, **kwargs):
        kwargs.setdefault("orientation", "vertical")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("spacing", dp(2))
        super().__init__(**kwargs)
        self.theme = theme
        self.base_size = base_size or theme.get("body_font", 15)
        self.color = color or theme.get("text", "#FFFFFF")
        self._pending = ""
        self._flush_event = None
        self._labels = []
        self._live = None
        self._text = ""
        self.bind(minimum_height=self._sync_height)

    # -- 高度 ------------------------------------------------------------
    def _sync_height(self, *_args):
        self.height = self.minimum_height

    def _new_label(self, text=""):
        label = Label(
            text=text,
            markup=True,
            size_hint_y=None,
            height=dp(1),
            halign="left",
            valign="top",
            color=rgba(self.color),
            font_size=sp(self.base_size),
        )
        label.bind(width=self._on_label_width, texture_size=self._on_label_texture)
        label.text_size = (max(dp(40), self.width), None)
        self.add_widget(label)
        self._labels.append(label)
        return label

    @staticmethod
    def _on_label_width(instance, width):
        instance.text_size = (max(dp(40), width), None)

    @staticmethod
    def _on_label_texture(instance, texture_size):
        instance.height = max(dp(1), texture_size[1])

    # -- 流式追加 --------------------------------------------------------
    def append(self, delta):
        if not delta:
            return
        self._text += delta
        self._pending += delta
        if self._flush_event is None:
            self._flush_event = Clock.schedule_once(self._flush, 0.08)

    def _flush(self, *_args):
        self._flush_event = None
        if not self._pending:
            return
        chunk, self._pending = self._pending, ""
        self._append_plain(chunk)

    def _append_plain(self, text):
        if self._live is None or len(self._live.text) > 2400:
            self._live = self._new_label("")
        self._live.text += escape_markup(text)

    # -- 整体替换 --------------------------------------------------------
    def set_text(self, text):
        if self._flush_event is not None:
            self._flush_event.cancel()
            self._flush_event = None
        self._pending = ""
        self._text = text or ""
        self.clear_widgets()
        self._labels = []
        self._live = None
        blocks = to_kivy_blocks(self._text, base_size=self.base_size, palette=self.theme)
        for group in group_blocks(blocks, 900):
            self._new_label(group)
        self._sync_height()

    def set_plain(self, text):
        """不解析 Markdown 的纯文本渲染（思考过程用）。"""
        self.set_text(text)

    @property
    def text(self):
        return self._text

    def clear(self):
        self.set_text("")


# --------------------------------------------------------------------- 消息行

class Collapsible(BoxLayout):
    """可折叠容器（思考过程）。

    折叠时把正文控件整个摘下来：既不占高度，也省掉长思考文本的排版开销。
    """

    def __init__(self, header, body, **kwargs):
        kwargs.setdefault("orientation", "vertical")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("spacing", dp(1))
        super().__init__(**kwargs)
        self.header = header
        self.body = body
        self.collapsed = False
        self.add_widget(header)
        self.add_widget(body)
        self.bind(minimum_height=self.setter("height"))
        self.height = self.minimum_height

    def set_collapsed(self, collapsed):
        self.collapsed = bool(collapsed)
        if self.collapsed:
            if self.body.parent is self:
                self.remove_widget(self.body)
        else:
            if self.body.parent is None:
                self.add_widget(self.body)

    def toggle(self):
        self.set_collapsed(not self.collapsed)
        return self.collapsed


class MessageRow(RoundBox):
    """一条消息：头部 + 思考过程（可折叠）+ 正文 + 底部信息/操作。"""

    __events__ = ("on_grow",)

    def on_grow(self, *_args):
        """默认处理器（EventDispatcher 要求必须有）。"""

    def __init__(self, message, theme, on_action=None, **kwargs):
        self.message = message
        self.theme = theme
        self.on_action = on_action
        role = message.get("role", "assistant")
        self.is_user = role == "user"
        self._think_started = 0.0
        self._think_seconds = 0.0
        self._has_reasoning = False
        self._placeholder = None

        left = dp(26) if self.is_user else dp(8)
        right = dp(8) if self.is_user else dp(26)
        super().__init__(
            orientation="vertical",
            size_hint_y=None,
            padding=(left, dp(8), right, dp(7)),
            spacing=dp(4),
            bg_color=theme["user_bubble" if self.is_user else "ai_bubble"],
            radius=dp(13),
            **kwargs
        )
        self.bind(minimum_height=self.setter("height"))

        self._build_header()
        self._build_reasoning()
        self._build_content()
        self._build_footer()
        self.refresh(streaming=not (message.get("content") or message.get("reasoning")))

    # -- 结构 ------------------------------------------------------------
    def _small(self, text, color, size=None, bold=False, halign="left", height=None):
        label = Label(
            text=text,
            markup=True,
            size_hint=(None, None),
            halign=halign,
            valign="middle",
            color=rgba(color),
            font_size=sp(size if size is not None else self.theme["tiny_font"]),
        )
        label.height = height if height else dp(18)
        # 不换行：text_size 的宽度留空，宽度跟着文字走，避免被截成半句话
        label.text_size = (None, label.height)
        label.bind(texture_size=lambda inst, ts: setattr(inst, "width", ts[0]))
        return label

    def _build_header(self):
        row = BoxLayout(size_hint_y=None, height=dp(18), spacing=dp(6))
        color = self.theme["accent"] if not self.is_user else self.theme["muted"]
        name = self._small("[b]%s[/b]" % ("你" if self.is_user else "墨语"), color, bold=True, height=dp(18))
        row.add_widget(name)
        row.add_widget(Widget())
        self.model_label = self._small("", self.theme["muted"], halign="right", height=dp(18))
        row.add_widget(self.model_label)
        self.add_widget(row)

    def _build_reasoning(self):
        header_row = BoxLayout(size_hint_y=None, height=dp(24), spacing=dp(4))
        self.reasoning_pill = Pill("思考中…", self.theme, active=False,
                                   font_size=self.theme["tiny_font"], height=dp(22))
        self.reasoning_pill.bind(on_release=lambda *_a: self.toggle_reasoning())
        header_row.add_widget(self.reasoning_pill)
        header_row.add_widget(Widget())
        self.reasoning_text = RichText(self.theme, base_size=self.theme["small_font"],
                                       color=self.theme["reasoning_text"])
        self.reasoning_box = Collapsible(header_row, self.reasoning_text)
        self.reasoning_box.set_collapsed(True)
        self.reasoning_box.opacity = 0
        self.add_widget(self.reasoning_box)

    def _build_content(self):
        self.content = RichText(self.theme, base_size=self.theme["body_font"], color=self.theme["text"])
        self.add_widget(self.content)

    def _build_footer(self):
        self.footer = BoxLayout(size_hint_y=None, height=dp(26), spacing=dp(2))
        self.meta = self._small("", self.theme["muted"], halign="left", height=dp(24))
        self.footer.add_widget(self.meta)
        self.footer.add_widget(Widget())
        actions = ["复制", "重试", "删"] if not self.is_user else ["复制", "删"]
        for text in actions:
            button = FlatButton(text, self.theme, font_size=self.theme["tiny_font"],
                                height=dp(24), padding_x=dp(7))
            button.bind(on_release=lambda inst, name=text: self._action(name))
            self.footer.add_widget(button)
        self.add_widget(self.footer)

    # -- 行为 ------------------------------------------------------------
    def _action(self, name):
        if self.on_action:
            self.on_action(name, self.message)

    def action_widths(self):
        return [child.width for child in self.footer.children]

    # -- 渲染 ------------------------------------------------------------
    def refresh(self, streaming=False):
        message = self.message
        content = message.get("content") or ""
        reasoning = message.get("reasoning") or ""
        self.model_label.text = (message.get("model") or "") if not self.is_user else ""
        # 注意：流式过程中新建的气泡，message 里可能已经有几个字（子线程先写进 dict 了），
        # 但增量事件会从头重放一遍，所以这里不能再 set_text，否则开头会重复。
        if reasoning and not streaming:
            self._show_reasoning()
            self.reasoning_text.set_text(reasoning)
            self._collapse_reasoning(auto=True)
        elif reasoning:
            self._show_reasoning()
        if content and not streaming:
            self._drop_placeholder()
            self.content.set_text(content)
        elif not streaming:
            self._drop_placeholder()
        elif not self.is_user and not reasoning:
            self._ensure_placeholder()
        self.update_meta()

    def _show_reasoning(self):
        if self._has_reasoning:
            return
        self._has_reasoning = True
        self._think_started = time.time()
        self.reasoning_box.opacity = 1
        self.reasoning_box.set_collapsed(False)
        self.reasoning_pill.text = "思考中…"

    def _collapse_reasoning(self, auto=False):
        if not self._has_reasoning:
            return
        seconds = self._think_seconds or self.message.get("duration") or 0
        if not seconds and self._think_started:
            seconds = time.time() - self._think_started
        self._think_seconds = seconds
        reasoning_tokens, real = message_reasoning_tokens(self.message)
        tokens = format_tokens(max(1, reasoning_tokens))
        text = "已深度思考"
        if seconds and seconds >= 1:
            text += " · %.0fs" % seconds
        if tokens:
            text += " · %s%s tokens" % ("" if real else "≈", tokens)
        self.reasoning_pill.text = text
        if auto:
            self.reasoning_box.set_collapsed(True)

    def toggle_reasoning(self):
        self.reasoning_box.toggle()

    # -- 流式 ------------------------------------------------------------
    def _ensure_placeholder(self):
        if self._placeholder is not None:
            return
        self._placeholder = self._small("正在生成…", self.theme["muted"], height=dp(20))
        self.add_widget(self._placeholder)

    def _drop_placeholder(self):
        if self._placeholder is not None:
            try:
                self.remove_widget(self._placeholder)
            except ValueError:
                pass
            self._placeholder = None

    def append_reasoning(self, text):
        self._drop_placeholder()
        self._show_reasoning()
        self.reasoning_text.append(text)
        self.dispatch("on_grow")

    def append_content(self, text):
        self._drop_placeholder()
        if self._has_reasoning and not self.reasoning_box.collapsed:
            self._collapse_reasoning(auto=True)
        self.content.append(text)
        self.dispatch("on_grow")

    def finish(self):
        self._drop_placeholder()
        if self._has_reasoning:
            # 收尾时按 message 里的完整文本重新渲染一次，保证不会有多余/重复片段
            self.reasoning_text.set_text(self.message.get("reasoning") or "")
            self._collapse_reasoning(auto=True)
        self.content.set_text(self.message.get("content") or "")
        self.update_meta()
        self.dispatch("on_grow")

    def set_error(self, text):
        self._drop_placeholder()
        self.content.set_text("**生成失败：**%s\n\n> 点「重试」可以重新生成，或到设置里检查 API Key / 模型。" % text)
        self.dispatch("on_grow")

    def update_meta(self):
        prompt, completion, total, real = message_usage(self.message)
        if self.is_user:
            self.meta.text = "[color=%s]≈%s tokens[/color]" % (self.theme["muted"], format_tokens(total))
        else:
            if real:
                text = "↑%s ↓%s" % (format_tokens(prompt), format_tokens(completion))
            else:
                text = "≈%s" % format_tokens(total)
            reasoning_tokens, reasoning_real = message_reasoning_tokens(self.message)
            if reasoning_tokens:
                text += " · 思考%s%s" % ("" if reasoning_real else "≈",
                                         format_tokens(reasoning_tokens))
            duration = self.message.get("duration") or 0
            if duration:
                text += " · %.1fs" % duration
            if self.message.get("error"):
                text = "[color=%s]失败[/color] · " + text
                text = text % self.theme["danger"]
            self.meta.text = "[color=%s]%s[/color]" % (self.theme["muted"], text)


# --------------------------------------------------------------------- 列表

class ChatView(ScrollView):
    """消息列表。每条消息一个 MessageRow，自动跟随到底部。"""

    def __init__(self, theme, **kwargs):
        kwargs.setdefault("bar_width", dp(2))
        kwargs.setdefault("scroll_type", ["bars"])
        kwargs.setdefault("bar_color", rgba(theme["muted"], 0.35))
        super().__init__(**kwargs)
        self.theme = theme
        self.rows = {}
        self.box = BoxLayout(orientation="vertical", size_hint_y=None,
                             spacing=dp(7), padding=(dp(8), dp(10), dp(8), dp(10)))
        self.box.bind(minimum_height=self.box.setter("height"))
        self.box.bind(minimum_height=self._on_content_height)
        self.add_widget(self.box)

    def _on_content_height(self, *_args):
        if self.scroll_y <= 0.08:
            Clock.schedule_once(lambda _dt: setattr(self, "scroll_y", 0), 0)

    def clear(self):
        self.box.clear_widgets()
        self.rows = {}

    def add(self, message, on_action=None):
        row = MessageRow(message, self.theme, on_action=on_action)
        row.bind(on_grow=self._on_row_grow)
        self.box.add_widget(row)
        self.rows[message["id"]] = row
        return row

    def row_for(self, message):
        return self.rows.get(message.get("id"))

    def row_for_id(self, message_id):
        return self.rows.get(message_id)

    def render(self, conversation, on_action=None):
        self.clear()
        for message in conversation.get("messages", []):
            if not (message.get("content") or message.get("reasoning") or message.get("error")):
                continue
            self.add(message, on_action=on_action)
        Clock.schedule_once(lambda _dt: setattr(self, "scroll_y", 0), 0.05)

    def _on_row_grow(self, *_args):
        if self.scroll_y <= 0.08:
            Clock.schedule_once(lambda _dt: setattr(self, "scroll_y", 0), 0)

    def scroll_bottom(self):
        Clock.schedule_once(lambda _dt: setattr(self, "scroll_y", 0), 0)


# --------------------------------------------------------------------- 输入区

QUICK_PROMPTS = [
    ("大纲", "请先给出这篇长文的分节大纲，每节用一句话说明要点，暂时不要展开正文。\n\n主题："),
    ("扩写", "请把下面这段扩写成一节完整的正文，保持原有语气，补充细节、场景和动作描写：\n\n"),
    ("润色", "请润色下面这段文字：改正语病、收紧句子、去掉重复，保持原意和个人风格：\n\n"),
    ("续写", "请接着上文继续写，不要重复已有内容，保持同样的语气和节奏。"),
    ("缩写", "请把下面的内容压缩到原文一半的篇幅，保留所有关键信息：\n\n"),
]


class Composer(BoxLayout):
    """底部输入区：状态胶囊 + 输入框 + 发送/停止 + 快捷指令。"""

    def __init__(self, theme, on_send, on_stop, on_model, on_thinking,
                 on_effort, on_quick=None, **kwargs):
        kwargs.setdefault("orientation", "vertical")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(170))
        kwargs.setdefault("padding", (dp(8), dp(6), dp(8), dp(8)))
        kwargs.setdefault("spacing", dp(5))
        super().__init__(**kwargs)
        self.theme = theme
        self._on_send = on_send
        self._on_stop = on_stop
        self._on_model = on_model
        self._on_thinking = on_thinking
        self._on_effort = on_effort
        self._token_event = None

        # 第一行：模型 / 思考 / 强度 / 估算
        toolbar = BoxLayout(size_hint_y=None, height=dp(30), spacing=dp(4))
        self.model_chip = Pill("模型", theme, height=dp(28))
        self.model_chip.bind(on_release=lambda *_a: self._on_model())
        self.thinking_chip = Pill("思考", theme, height=dp(28))
        self.thinking_chip.bind(on_release=lambda *_a: self._on_thinking())
        self.effort_chip = Pill("中", theme, height=dp(28))
        self.effort_chip.bind(on_release=lambda *_a: self._on_effort())
        toolbar.add_widget(self.model_chip)
        toolbar.add_widget(self.thinking_chip)
        toolbar.add_widget(self.effort_chip)
        toolbar.add_widget(Widget())
        self.token_label = Label(text="", markup=True, size_hint=(None, 1), halign="right",
                                 valign="middle", color=rgba(theme["muted"]),
                                 font_size=sp(theme["tiny_font"]))
        self.token_label.bind(texture_size=lambda inst, ts: setattr(inst, "width", ts[0]))
        toolbar.add_widget(self.token_label)
        self.add_widget(toolbar)

        # 第二行：输入框 + 发送
        input_row = BoxLayout(size_hint_y=None, height=dp(88), spacing=dp(6))
        self.input = TextInput(
            text="",
            hint_text="写点什么…（长文可以让它先列大纲）",
            multiline=True,
            background_normal="",
            background_active="",
            background_color=rgba(theme["input_bg"]),
            foreground_color=rgba(theme["text"]),
            cursor_color=rgba(theme["accent"]),
            selection_color=rgba(theme["accent"], 0.35),
            hint_text_color=rgba(theme["muted"], 0.8),
            font_size=sp(theme["body_font"]),
            padding=(dp(10), dp(9)),
            write_tab=False,
        )
        self.input.bind(text=self._on_text_changed)
        input_row.add_widget(self.input)
        self.send_button = Pill("发送", theme, active=True, font_size=theme["title_font"],
                                height=dp(88), padding_x=dp(12))
        self.send_button.radius = dp(12)
        self.send_button.bind(on_release=lambda *_a: self._on_send_pressed())
        input_row.add_widget(self.send_button)
        self.add_widget(input_row)

        # 第三行：快捷指令
        quick_wrap = ScrollView(size_hint_y=None, height=dp(28), do_scroll_x=True,
                                do_scroll_y=False, bar_width=0)
        quick_row = BoxLayout(size_hint=(None, None), height=dp(28), spacing=dp(4))
        quick_row.bind(minimum_width=quick_row.setter("width"))
        for label, prompt in QUICK_PROMPTS:
            chip = Pill(label, theme, font_size=theme["tiny_font"], height=dp(26), padding_x=dp(9))
            chip.bind(on_release=lambda inst, text=prompt: self.insert_prompt(text))
            quick_row.add_widget(chip)
        quick_wrap.add_widget(quick_row)
        self.add_widget(quick_wrap)

        self.busy = False

    # -- 外部调用 --------------------------------------------------------
    def set_state(self, model_text, thinking, effort_label, effort_enabled):
        """更新底部三个胶囊的状态。

        thinking       : 思考模式是否开启
        effort_label   : 强度文案（低/中/高）
        effort_enabled : 该服务商是否支持强度参数
        """
        self.model_chip.text = model_text
        self.thinking_chip.text = "思考 开" if thinking else "思考 关"
        self.thinking_chip.active = bool(thinking)
        if not effort_enabled:
            self.effort_chip.text = "强度 —"
            self.effort_chip.active = False
            self.effort_chip.opacity = 0.4
        else:
            self.effort_chip.text = "强度 %s" % effort_label
            self.effort_chip.active = bool(thinking)
            self.effort_chip.opacity = 1.0 if thinking else 0.5

    def set_busy(self, busy):
        self.busy = busy
        self.send_button.text = "停止" if busy else "发送"
        if busy:
            self.send_button.set_colors(self.theme["danger"], "#FFFFFF")
        else:
            self.send_button.active = True
            self.send_button._refresh_style()

    def _on_send_pressed(self):
        if self.busy:
            self._on_stop()
        else:
            self._on_send()

    def insert_prompt(self, text):
        current = self.input.text or ""
        if current.strip():
            self.input.text = current.rstrip() + "\n\n" + text
        else:
            self.input.text = text
        self.input.cursor = (len(self.input.text), 0)

    def take_text(self):
        text = (self.input.text or "").strip()
        if text:
            self.input.text = ""
        return text

    def get_text(self):
        """只看不清空（发送失败时不该把用户写的内容弄丢）。"""
        return (self.input.text or "").strip()

    def clear_text(self):
        self.input.text = ""

    def focus(self):
        self.input.focus = True

    # -- 字数估算 --------------------------------------------------------
    def _on_text_changed(self, *_args):
        if self._token_event is None:
            self._token_event = Clock.schedule_once(self._update_tokens, 0.35)

    def _update_tokens(self, *_args):
        self._token_event = None
        from ..tokens import estimate_tokens

        text = self.input.text or ""
        if text.strip():
            self.token_label.text = "[color=%s]≈%s tokens[/color]" % (
                self.theme["muted"], format_tokens(estimate_tokens(text)))
        else:
            self.token_label.text = ""


class TopBar(RoundBox):
    def __init__(self, theme, on_menu, on_new, on_more, **kwargs):
        kwargs.setdefault("orientation", "horizontal")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(50))
        kwargs.setdefault("padding", (dp(6), dp(6), dp(6), dp(4)))
        kwargs.setdefault("spacing", dp(4))
        kwargs.setdefault("bg_color", theme["surface"])
        kwargs.setdefault("radius", 0)
        super().__init__(**kwargs)
        self.theme = theme

        menu = FlatButton("≡", theme, font_size=theme["title_font"] + 4, height=dp(38), padding_x=dp(10))
        menu.bind(on_release=lambda *_a: on_menu())
        self.add_widget(menu)

        self.title = Label(
            text="新对话",
            markup=False,
            size_hint=(1, 1),
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            color=rgba(theme["text"]),
            font_size=sp(theme["title_font"]),
        )
        self.title.bind(size=lambda inst, size: setattr(inst, "text_size", (size[0], size[1])))
        self.add_widget(self.title)

        new = FlatButton("＋", theme, font_size=theme["title_font"] + 2, height=dp(38), padding_x=dp(10))
        new.bind(on_release=lambda *_a: on_new())
        self.add_widget(new)

        more = FlatButton("…", theme, font_size=theme["title_font"] + 2, height=dp(38), padding_x=dp(10))
        more.bind(on_release=lambda *_a: on_more())
        self.add_widget(more)


class StatusBar(Label):
    def __init__(self, theme, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(22))
        kwargs.setdefault("markup", True)
        kwargs.setdefault("halign", "left")
        kwargs.setdefault("valign", "middle")
        kwargs.setdefault("padding", (dp(10), 0))
        kwargs.setdefault("color", rgba(theme["muted"]))
        kwargs.setdefault("font_size", sp(theme["tiny_font"]))
        super().__init__(**kwargs)
        self.bind(size=lambda inst, size: setattr(inst, "text_size", (size[0], size[1])))


class Toast(Label):
    """桌面端用的轻提示（安卓走原生 Toast）。"""

    def __init__(self, theme, **kwargs):
        kwargs.setdefault("markup", False)
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("halign", "center")
        kwargs.setdefault("valign", "middle")
        kwargs.setdefault("color", rgba(theme["text"]))
        kwargs.setdefault("font_size", sp(theme["small_font"]))
        super().__init__(**kwargs)
        self.theme = theme

    def show(self, text, duration=1.9):
        from kivy.core.window import Window

        self.text = text
        self.opacity = 1
        self.texture_update()
        width = min(max(self.texture_size[0] + dp(28), dp(140)), Window.width - dp(40))
        height = self.texture_size[1] + dp(18)
        self.size = (width, height)
        self.text_size = (width - dp(20), height)
        self.pos = ((Window.width - width) / 2, dp(96))
        if self.parent is None:
            Window.add_widget(self)
        Clock.unschedule(self._hide)
        Clock.schedule_once(self._hide, duration)

    def _hide(self, *_args):
        from kivy.core.window import Window

        self.opacity = 0
        if self.parent is not None:
            Window.remove_widget(self)
