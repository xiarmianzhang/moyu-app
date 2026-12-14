"""弹出面板：设置、模型选择、对话列表、更多菜单。"""

from __future__ import annotations

import json
import threading

from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp, sp
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

from ..api import ChatClient
from ..config import EFFORTS, EFFORT_ORDER, PRESETS, THINKING_STYLE_CHOICES, timestamp_str
from ..theme import rgba
from .widgets import FlatButton, Pill, RoundBox


def heading(text, theme, size=None):
    label = Label(
        text=text,
        markup=True,
        size_hint_y=None,
        height=dp(22),
        halign="left",
        valign="middle",
        color=rgba(theme["text"]),
        font_size=sp(size or theme["small_font"] + 0.5),
    )
    label.bind(width=lambda inst, w: setattr(inst, "text_size", (w, inst.height)))
    return label


def hint(text, theme):
    label = Label(
        text=text,
        markup=True,
        size_hint_y=None,
        halign="left",
        valign="top",
        color=rgba(theme["muted"]),
        font_size=sp(theme["tiny_font"]),
    )
    label.bind(width=lambda inst, w: setattr(inst, "text_size", (w, None)))
    label.bind(texture_size=lambda inst, ts: setattr(inst, "height", max(dp(14), ts[1])))
    label.text = text
    return label


def make_input(theme, text="", hint_text="", multiline=False, height=None,
               password=False, input_filter=None, size_hint=(1, None)):
    box_height = height or (dp(88) if multiline else dp(44))
    widget = TextInput(
        text=text or "",
        hint_text=hint_text,
        multiline=multiline,
        password=password,
        input_filter=input_filter,
        background_normal="",
        background_active="",
        background_color=rgba(theme["input_bg"]),
        foreground_color=rgba(theme["text"]),
        cursor_color=rgba(theme["accent"]),
        selection_color=rgba(theme["accent"], 0.35),
        hint_text_color=rgba(theme["muted"], 0.75),
        font_size=sp(theme["body_font"] - 0.5),
        padding=(dp(10), dp(9)),
        size_hint=size_hint,
        height=box_height,
        write_tab=False,
    )
    return widget


def make_spinner(theme, values, text, height=dp(44)):
    return Spinner(
        text=text,
        values=values,
        size_hint=(1, None),
        height=height,
        background_normal="",
        background_color=rgba(theme["surface2"]),
        color=rgba(theme["text"]),
        font_size=sp(theme["body_font"] - 1),
    )


class Sheet(Popup):
    """统一样式的底部弹层。"""

    def __init__(self, title, theme, **kwargs):
        self.theme = theme
        root = BoxLayout(orientation="vertical", spacing=dp(6),
                         padding=(dp(6), dp(8), dp(6), dp(8)))
        self.root_box = root
        self.scroll = ScrollView(bar_width=dp(2), bar_color=rgba(theme["muted"], 0.3))
        self.body = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(10))
        self.body.bind(minimum_height=self.body.setter("height"))
        self.scroll.add_widget(self.body)
        root.add_widget(self.scroll)

        # 手机上全屏面板比悬浮小窗更好用（键盘弹出、长表单滚动都更稳）
        kwargs.setdefault("size_hint", (1, 1))
        kwargs.setdefault("pos_hint", {"x": 0, "y": 0})
        kwargs.setdefault("title_size", sp(theme["title_font"] - 1))
        kwargs.setdefault("title_color", rgba(theme["text"]))
        kwargs.setdefault("separator_color", rgba(theme["border"]))
        kwargs.setdefault("background_color", rgba(theme["surface"]))
        super().__init__(title=title, **kwargs)
        # 不能通过构造参数传 content：Popup 的 kv 规则会先建 _container，
        # 那时候 content 已被占用会导致 PopupException。构造后再赋值最稳。
        self.content = root
        self._closing = False

    # -- 返回键 / ESC 关闭 ------------------------------------------------
    def open(self, *args):
        Window.bind(on_keyboard=self._on_keyboard)
        return super().open(*args)

    def dismiss(self, *args, **kwargs):
        try:
            Window.unbind(on_keyboard=self._on_keyboard)
        except Exception:
            pass
        return super().dismiss(*args, **kwargs)

    def _on_keyboard(self, _window, key, *_args):
        # 27 = ESC，1001 = 安卓返回键
        if key in (27, 1001) and not self._closing:
            self._closing = True
            self.dismiss()
            return True
        return False

    def add_footer(self, widgets):
        self.root_box.add_widget(widgets)

    def button_row(self, specs):
        row = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(6))
        for text, callback, active in specs:
            pill = Pill(text, self.theme, active=active, height=dp(40),
                        font_size=self.theme["small_font"] + 0.5, padding_x=dp(12))
            pill.bind(on_release=lambda inst, cb=callback: cb())
            row.add_widget(pill)
        return row


# --------------------------------------------------------------------- 设置

class SettingsSheet(Sheet):
    def __init__(self, app, on_saved=None, **kwargs):
        self.app = app
        self.settings = app.settings
        theme = app.theme
        self.on_saved = on_saved
        super().__init__("设置", theme, **kwargs)

        self.body.add_widget(hint(
            "填好服务商与 API Key 就能用。点「测试连接」可以立刻验证地址和 Key。\n"
            "所有设置只保存在本机，不会上传。", theme))

        # 服务商
        self.body.add_widget(heading("服务商预设", theme))
        self.preset_spinner = make_spinner(
            theme,
            [PRESETS[key]["label"] for key in PRESETS],
            PRESETS.get(self.settings.get("preset"), PRESETS["deepseek"])["label"],
        )
        self.preset_spinner.bind(text=self._on_preset_change)
        self.body.add_widget(self.preset_spinner)
        self.preset_note = hint("", theme)
        self.body.add_widget(self.preset_note)
        self._refresh_preset_note()

        # API
        self.body.add_widget(heading("API Base URL", theme))
        self.base_input = make_input(theme, self.settings.get("api_base"),
                                     "https://api.deepseek.com/v1")
        self.body.add_widget(self.base_input)

        self.body.add_widget(heading("API Key", theme))
        self.key_input = make_input(theme, self.settings.get("api_key"), "sk-...", password=True)
        self.body.add_widget(self.key_input)

        self.body.add_widget(heading("模型列表（用逗号分隔）", theme))
        self.models_input = make_input(theme, ", ".join(self.settings.model_list()),
                                       "deepseek-chat, deepseek-reasoner")
        self.body.add_widget(self.models_input)

        self.body.add_widget(heading("默认模型", theme))
        self.model_input = make_input(theme, self.settings.get("model"), "deepseek-flash")
        self.body.add_widget(self.model_input)

        # 思考模式
        self.body.add_widget(heading("思考模式适配方式", theme))
        current_style = self.settings.get("thinking_style", "auto")
        self.style_spinner = make_spinner(
            theme, [label for _key, label in THINKING_STYLE_CHOICES],
            dict(THINKING_STYLE_CHOICES).get(current_style, "自动（跟随服务商）"),
        )
        self.body.add_widget(self.style_spinner)
        self.body.add_widget(hint(
            "自动：DeepSeek 官方下发 thinking 开关 + reasoning_effort（low/high/max），"
            "多数兼容网关只发 reasoning_effort，硅基流动发 budget_tokens。"
            "若某服务商报 400，会自动去掉不兼容参数（记录在下面「已跳过参数」里）。", theme))

        # 思考开关 + 强度（也可以在聊天页底部胶囊里快速改）
        self.body.add_widget(heading("思考模式", theme))
        self.thinking_spinner = make_spinner(theme, ["开启", "关闭"],
                                             "开启" if self.settings.get("thinking") else "关闭",
                                             height=dp(40))
        self.body.add_widget(self.thinking_spinner)
        current_effort = self.settings.get("effort", "medium")
        self.effort_spinner = make_spinner(
            theme,
            ["%s强度" % EFFORTS[key]["label"] for key in EFFORT_ORDER],
            "%s强度" % EFFORTS.get(current_effort, EFFORTS["medium"])["label"],
            height=dp(40),
        )
        self.body.add_widget(self.effort_spinner)
        self.body.add_widget(hint(
            "「中强度」在 DeepSeek 上对应 reasoning_effort=high，「高强度」对应 max。"
            "改完保存后，聊天页底部的胶囊会同步更新。", theme))

        # 参数
        self.body.add_widget(heading("上下文窗口（tokens）", theme))
        self.context_input = make_input(theme, str(self.settings.context_window()),
                                        "1048576", input_filter="int")
        self.body.add_widget(self.context_input)

        self.body.add_widget(heading("单次最大输出（tokens，0 = 交给服务端）", theme))
        self.max_input = make_input(theme, str(self.settings.get("max_tokens") or 0),
                                    "0（非思考 8K / 思考 64K / max 档 128K）", input_filter="int")
        self.body.add_widget(self.max_input)
        self.body.add_widget(hint(
            "填 0 表示不传 max_tokens，用服务端默认值 —— 思考模式下通常更合适。", theme))

        self.body.add_widget(heading("温度（0 ~ 2）", theme))
        self.temp_input = make_input(theme, str(self.settings.get("temperature", 0.7)),
                                     "0.7", input_filter="float")
        self.body.add_widget(self.temp_input)

        self.body.add_widget(heading("同时生成的任务数上限（1 ~ 6）", theme))
        self.parallel_input = make_input(theme, str(self.settings.get("max_parallel") or 3),
                                         "3", input_filter="int")
        self.body.add_widget(self.parallel_input)
        self.body.add_widget(hint(
            "多个对话可以同时生成；老手机建议调成 1~2，省内存也更稳。", theme))

        self.body.add_widget(heading("额外请求参数（JSON，可留空）", theme))
        try:
            extra_text = json.dumps(self.settings.get("extra_params") or {}, ensure_ascii=False)
        except (TypeError, ValueError):
            extra_text = "{}"
        self.extra_input = make_input(theme, extra_text, '{"top_p": 0.9}', multiline=True, height=dp(64))
        self.body.add_widget(self.extra_input)

        if self.settings.get("skip_params"):
            self.body.add_widget(hint("已跳过参数：<b>%s</b>" % "、".join(self.settings.get("skip_params")),
                                 theme))

        # 系统提示词
        self.body.add_widget(heading("系统提示词（决定写作风格）", theme))
        self.prompt_input = make_input(theme, self.settings.get("system_prompt"), "你是…",
                                       multiline=True, height=dp(120))
        self.body.add_widget(self.prompt_input)

        # 外观
        self.body.add_widget(heading("外观", theme))
        self.theme_spinner = make_spinner(theme, ["深色", "浅色"],
                                          "浅色" if self.settings.get("theme") == "light" else "深色",
                                          height=dp(40))
        self.body.add_widget(self.theme_spinner)

        self.status_label = hint("", theme)
        self.body.add_widget(self.status_label)

        footer = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(6))
        test_button = Pill("测试连接", theme, height=dp(44), font_size=theme["small_font"])
        test_button.bind(on_release=lambda *_a: self.test_connection())
        cancel_button = Pill("取消", theme, height=dp(44), font_size=theme["small_font"])
        cancel_button.bind(on_release=lambda *_a: self.dismiss())
        save_button = Pill("保存", theme, active=True, height=dp(44), font_size=theme["small_font"] + 0.5)
        save_button.bind(on_release=lambda *_a: self._save())
        footer.add_widget(test_button)
        footer.add_widget(Widget())
        footer.add_widget(cancel_button)
        footer.add_widget(save_button)
        self.add_footer(footer)

    def _save(self):
        error = self.collect()
        if error:
            color = self.theme["danger"]
            self.status_label.text = "[color=%s]%s[/color]" % (color, error)
            return
        self.dismiss()
        if self.on_saved:
            self.on_saved()

    # -- 事件 ------------------------------------------------------------
    def _refresh_preset_note(self):
        preset = PRESETS.get(self.settings.get("preset"), PRESETS["deepseek"])
        self.preset_note.text = "[color=%s]%s[/color]" % (self.theme["muted"], preset.get("note", ""))

    def _on_preset_change(self, _spinner, text):
        for key, preset in PRESETS.items():
            if preset["label"] == text:
                self.settings.apply_preset(key)
                self.base_input.text = preset["api_base"]
                self.models_input.text = ", ".join(preset["models"])
                self.model_input.text = preset["models"][0] if preset["models"] else ""
                self.context_input.text = str(preset["context_window"])
                if preset["thinking_style"] != "model":
                    self.style_spinner.text = "自动（跟随服务商）"
                self._refresh_preset_note()
                break

    def collect(self):
        """把界面上的值写回 settings，返回错误信息（没有错误返回 None）。"""
        extra_raw = (self.extra_input.text or "").strip() or "{}"
        try:
            extra = json.loads(extra_raw)
            if not isinstance(extra, dict):
                raise ValueError
        except ValueError:
            return "额外参数必须是 JSON 对象，例如 {\"top_p\": 0.9}"

        style_label = self.style_spinner.text
        style = "auto"
        for key, label in THINKING_STYLE_CHOICES:
            if label == style_label:
                style = key
                break

        preset_key = self.settings.get("preset")
        for key, preset in PRESETS.items():
            if preset["label"] == self.preset_spinner.text:
                preset_key = key
                break

        try:
            context = int(self.context_input.text or 0)
        except ValueError:
            context = 0
        try:
            max_tokens = int(self.max_input.text or 0)
        except ValueError:
            max_tokens = 0
        try:
            temperature = float(self.temp_input.text or 0.7)
        except ValueError:
            temperature = 0.7
        try:
            max_parallel = int(self.parallel_input.text or 3)
        except ValueError:
            max_parallel = 3

        models = [m.strip() for m in (self.models_input.text or "").split(",") if m.strip()]
        model = (self.model_input.text or "").strip()
        if not model and models:
            model = models[0]
        if model and model not in models:
            models.insert(0, model)

        thinking = self.thinking_spinner.text == "开启"
        effort = "medium"
        for key in EFFORT_ORDER:
            if "%s强度" % EFFORTS[key]["label"] == self.effort_spinner.text:
                effort = key
                break

        self.settings.update({
            "preset": preset_key,
            "api_base": (self.base_input.text or "").strip(),
            "api_key": (self.key_input.text or "").strip(),
            "models": models,
            "model": model,
            "thinking_style": style,
            "effort": effort,
            "context_window": context or 1048576,
            "max_tokens": max_tokens if max_tokens > 0 else 0,
            "temperature": max(0.0, min(2.0, temperature)),
            "max_parallel": max(1, min(6, max_parallel)),
            "system_prompt": self.prompt_input.text or "",
            "extra_params": extra,
            "theme": "light" if self.theme_spinner.text == "浅色" else "dark",
        })
        # set_thinking 会顺带处理「切模型」风格的服务商
        self.settings.set_thinking(thinking)
        self.settings.save()
        return None

    def test_connection(self):
        # 先按界面上的值收集一次，这样「改完地址马上测」也能生效
        error = self.collect()
        if error:
            self.status_label.text = "[color=%s]%s[/color]" % (self.theme["danger"], error)
            return
        self.status_label.text = "正在测试…"
        settings_snapshot = self.settings

        def worker():
            try:
                client = ChatClient(settings_snapshot)
                ok, message = client.probe()
            except Exception as exc:  # 防御
                ok, message = False, str(exc)
            Clock.schedule_once(lambda _dt: self._show_test_result(ok, message), 0)

        threading.Thread(target=worker, daemon=True).start()

    def _show_test_result(self, ok, message):
        color = self.theme["success"] if ok else self.theme["danger"]
        self.status_label.text = "[color=%s]%s：%s[/color]" % (color, "连接成功" if ok else "连接失败", message)


# --------------------------------------------------------------------- 模型

class ModelSheet(Sheet):
    def __init__(self, app, on_pick, **kwargs):
        self.app = app
        self.settings = app.settings
        theme = app.theme
        self.on_pick = on_pick
        super().__init__("选择模型", theme, **kwargs)

        models = list(self.settings.model_list())
        if not models:
            self.body.add_widget(hint("还没有配置模型，先去「设置」里填模型名。", theme))
        for name in models:
            row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(6))
            pill = Pill(name, theme, active=(name == self.settings.get("model")),
                        height=dp(42), font_size=theme["body_font"] - 1, padding_x=dp(12))
            pill.size_hint = (1, None)
            pill.bind(on_release=lambda inst, value=name: self._pick(value))
            row.add_widget(pill)
            if name != self.settings.get("model"):
                remove = FlatButton("删", theme, height=dp(40), padding_x=dp(8))
                remove.bind(on_release=lambda inst, value=name: self._remove(value))
                row.add_widget(remove)
            self.body.add_widget(row)

        self.body.add_widget(heading("添加模型", theme))
        add_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        self.new_model_input = make_input(theme, "", "例如 deepseek-chat")
        add_row.add_widget(self.new_model_input)
        add = Pill("添加", theme, height=dp(42), active=True)
        add.bind(on_release=lambda *_a: self._add())
        add_row.add_widget(add)
        self.body.add_widget(add_row)

    def _pick(self, name):
        self.settings.set("model", name)
        self.settings.save()
        self.on_pick(name)
        self.dismiss()

    def _remove(self, name):
        self.settings.remove_model(name)
        self.settings.save()
        self.dismiss()
        ModelSheet(self.app, self.on_pick).open()

    def _add(self):
        name = (self.new_model_input.text or "").strip()
        if not name:
            return
        self.settings.add_model(name)
        self.settings.set("model", name)
        self.settings.save()
        self.on_pick(name)
        self.dismiss()


# --------------------------------------------------------------------- 对话

class ChoiceRow(ButtonBehavior, RoundBox):
    """可点选的说明行（思考强度用）。"""

    def __init__(self, title, desc, theme, active=False, on_pick=None, **kwargs):
        kwargs.setdefault("orientation", "vertical")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("padding", (dp(12), dp(9), dp(12), dp(9)))
        kwargs.setdefault("spacing", dp(3))
        kwargs.setdefault("radius", dp(10))
        super().__init__(**kwargs)
        self.theme = theme
        self._on_pick = on_pick
        self.active = False

        self.title_label = Label(
            text=title, markup=False, size_hint_y=None, height=dp(22),
            halign="left", valign="middle", color=rgba(theme["text"]),
            font_size=sp(theme["body_font"] - 0.5),
        )
        self.title_label.bind(width=lambda inst, w: setattr(inst, "text_size", (w, None)))
        self.title_label.bind(
            texture_size=lambda inst, ts: setattr(inst, "height", max(dp(22), ts[1])))
        self.add_widget(self.title_label)

        self.desc_label = Label(
            text=desc, markup=False, size_hint_y=None, halign="left", valign="top",
            color=rgba(theme["muted"]), font_size=sp(theme["tiny_font"]),
        )
        self.desc_label.bind(width=lambda inst, w: setattr(inst, "text_size", (w, None)))
        self.desc_label.bind(texture_size=lambda inst, ts: setattr(inst, "height", max(dp(14), ts[1])))
        self.add_widget(self.desc_label)

        self.bind(minimum_height=self.setter("height"))
        self.set_active(active)

    def set_active(self, active):
        self.active = bool(active)
        theme = self.theme
        self.bg_color = list(rgba(theme["accent"] if self.active else theme["surface2"]))
        self.title_label.color = rgba(theme["accent_text"] if self.active else theme["text"])
        self.desc_label.color = rgba(theme["accent_text"] if self.active else theme["muted"])

    def on_release(self):
        if self._on_pick:
            self._on_pick()


class EffortSheet(Sheet):
    """思考模式总开关 + 强度选择。"""

    def __init__(self, app, on_change=None, **kwargs):
        self.app = app
        self.settings = app.settings
        theme = app.theme
        self.on_change = on_change
        super().__init__("思考模式", theme, **kwargs)

        switch_row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        title = Label(
            text="当前状态", markup=False, size_hint=(None, 1),
            halign="left", valign="middle", color=rgba(theme["text"]),
            font_size=sp(theme["body_font"]),
        )
        title.bind(texture_size=lambda inst, ts: setattr(inst, "width", ts[0]))
        switch_row.add_widget(title)
        switch_row.add_widget(Widget())
        self.switch = Pill("", theme, height=dp(40), font_size=theme["small_font"] + 0.5,
                           padding_x=dp(16))
        self.switch.bind(on_release=lambda *_a: self._toggle_thinking())
        switch_row.add_widget(self.switch)
        self.body.add_widget(switch_row)

        self.switch_hint = hint(
            "开启后模型先写思维链再作答，适合长文构思；关闭后直接出稿，更快更省 token。"
            "DeepSeek 官方接口默认是开启的，本 App 会显式下发开/关。", theme)
        self.body.add_widget(self.switch_hint)

        self.body.add_widget(heading("思考强度", theme))
        self.rows = {}
        for key in EFFORT_ORDER:
            info = EFFORTS[key]
            row = ChoiceRow(
                "%s强度" % info["label"],
                "%s · 实际下发 %s" % (info["tip"], self.settings.effort_hint(key)),
                theme,
                active=(self.settings.get("effort") == key),
                on_pick=lambda k=key: self._pick(k),
            )
            self.rows[key] = row
            self.body.add_widget(row)

        self.preview = hint("", theme)
        self.body.add_widget(self.preview)

        footer = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(6))
        footer.add_widget(Widget())
        done = Pill("完成", theme, active=True, height=dp(44),
                    font_size=theme["small_font"] + 0.5, padding_x=dp(20))
        done.bind(on_release=lambda *_a: self.dismiss())
        footer.add_widget(done)
        self.add_footer(footer)

        self._refresh()

    # -- 操作 ------------------------------------------------------------
    def _toggle_thinking(self):
        self.settings.set_thinking(not self.settings.get("thinking"))
        self.settings.save()
        self._refresh()
        self._notify()

    def _pick(self, key):
        if not self.settings.get("thinking"):
            # 选强度时顺手把思考打开，避免「选了没效果」的困惑
            self.settings.set_thinking(True)
        self.settings.set_effort(key)
        self.settings.save()
        self._refresh()
        self._notify()

    def _notify(self):
        if self.on_change:
            self.on_change()

    def _refresh(self):
        theme = self.theme
        thinking = bool(self.settings.get("thinking"))
        self.switch.text = "已开启" if thinking else "已关闭"
        self.switch.active = thinking
        self.switch._refresh_style()
        for key, row in self.rows.items():
            row.set_active(self.settings.get("effort") == key)
        self.preview.text = "[color=%s]当前请求：%s[/color]" % (
            theme["muted"], self.settings.request_preview())


class RenameSheet(Sheet):
    """给对话改名（也用于新建对话后的命名）。"""

    def __init__(self, app, conv, on_done=None, **kwargs):
        self.app = app
        self.conv = conv
        self.on_done = on_done
        theme = app.theme
        kwargs.setdefault("size_hint", (0.92, None))
        kwargs.setdefault("height", dp(232))
        kwargs.setdefault("pos_hint", {"center_x": 0.5, "center_y": 0.5})
        super().__init__("重命名对话", theme, **kwargs)

        self.body.add_widget(heading("对话名称", theme))
        self.input = make_input(theme, conv.get("title") or "", "给这个对话起个名字")
        self.input.multiline = False
        self.input.bind(on_text_validate=lambda *_a: self._save())
        self.body.add_widget(self.input)
        self.body.add_widget(hint("只影响本机显示；导出 .md 时会用这个名字做文件名。", theme))

        footer = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(6))
        footer.add_widget(Widget())
        cancel = Pill("取消", theme, height=dp(44), font_size=theme["small_font"])
        cancel.bind(on_release=lambda *_a: self.dismiss())
        save = Pill("保存", theme, active=True, height=dp(44), font_size=theme["small_font"] + 0.5)
        save.bind(on_release=lambda *_a: self._save())
        footer.add_widget(cancel)
        footer.add_widget(save)
        self.add_footer(footer)
        Clock.schedule_once(lambda *_a: setattr(self.input, "focus", True), 0.35)

    def _save(self):
        title = (self.input.text or "").strip()
        if not title:
            return
        self.dismiss()
        if self.on_done:
            self.on_done(self.conv, title)


class ChatListSheet(Sheet):
    """对话列表：能看谁在生成、随时停止、改名、导出、删除。"""

    def __init__(self, app, on_open, on_export, on_delete, on_new,
                 on_rename=None, tasks=None, **kwargs):
        self.app = app
        self.store = app.store
        self.tasks = tasks
        theme = app.theme
        super().__init__("对话记录", theme, **kwargs)
        # 注意：别用 self.on_xxx 命名，ModalView 自带 on_open 等事件，
        # 覆盖掉默认处理器会在 open() 时被当成回调调用。
        self._open_cb = on_open
        self._export_cb = on_export
        self._delete_cb = on_delete
        self._rename_cb = on_rename
        self._rows = {}

        new_button = Pill("＋ 新建对话", theme, active=True, height=dp(40),
                          font_size=theme["body_font"])
        new_button.size_hint_x = None
        new_button.width = dp(140)
        new_button.bind(on_release=lambda *_a: (self.dismiss(), on_new()))
        self.body.add_widget(new_button)

        conversations = self.store.conversations_sorted
        if not conversations:
            self.body.add_widget(hint("还没有对话。", theme))
        for conv in conversations:
            self.body.add_widget(self._row(conv))

        # 列表开着时也在生成，定时刷新状态
        self._tick = Clock.schedule_interval(lambda _dt: self._refresh_states(), 1.0)

    # -- 行 --------------------------------------------------------------
    def _row(self, conv):
        theme = self.theme
        current = conv["id"] == self.store.current_id
        box = RoundBox(orientation="vertical", size_hint_y=None, padding=(dp(10), dp(8)),
                       spacing=dp(4), bg_color=theme["surface2"] if not current else theme["user_bubble"],
                       radius=dp(10))
        box.bind(minimum_height=box.setter("height"))

        title_row = BoxLayout(size_hint_y=None, height=dp(22), spacing=dp(6))
        title = Label(text=conv.get("title") or "新对话", markup=False, size_hint=(1, 1),
                      halign="left", valign="middle",
                      color=rgba(theme["text"]), font_size=sp(theme["body_font"]),
                      shorten=True, shorten_from="right")
        title.bind(size=lambda inst, size: setattr(inst, "text_size", (size[0], size[1])))
        title_row.add_widget(title)
        status = Pill("生成中…", theme, active=True, height=dp(22),
                      font_size=theme["tiny_font"], padding_x=dp(7))
        status.opacity = 0
        status.disabled = True
        status.bind(on_release=lambda *_a: self._stop(conv["id"]))
        title_row.add_widget(status)
        box.add_widget(title_row)

        count = sum(1 for m in (conv.get("messages") or []) if m.get("role") == "user")
        meta = Label(
            text="%s · %d 轮 · %s" % (timestamp_str(conv.get("updated")), count,
                                      conv.get("model") or "未指定模型"),
            markup=False, size_hint_y=None, height=dp(16), halign="left", valign="middle",
            color=rgba(theme["muted"]), font_size=sp(theme["tiny_font"]),
        )
        meta.bind(width=lambda inst, w: setattr(inst, "text_size", (w, inst.height)))
        box.add_widget(meta)

        actions = BoxLayout(size_hint_y=None, height=dp(28), spacing=dp(4))
        open_button = FlatButton("打开", theme, height=dp(26), padding_x=dp(8))
        open_button.bind(on_release=lambda inst, cid=conv["id"]: (self.dismiss(), self._open_cb(cid)))
        rename_button = FlatButton("改名", theme, height=dp(26), padding_x=dp(8))
        rename_button.bind(on_release=lambda inst, c=conv: self._rename(c))
        export_button = FlatButton("导出", theme, height=dp(26), padding_x=dp(8))
        export_button.bind(on_release=lambda inst, c=conv: (self.dismiss(), self._export_cb(c)))
        delete_button = FlatButton("删除", theme, height=dp(26), padding_x=dp(8))
        delete_button.bind(on_release=lambda inst, cid=conv["id"]: self._delete(cid))
        for button in (open_button, rename_button, export_button, delete_button):
            actions.add_widget(button)
        actions.add_widget(BoxLayout())
        box.add_widget(actions)

        self._rows[conv["id"]] = {"box": box, "title": title, "meta": meta,
                                  "status": status, "conv": conv}
        self._refresh_row(conv["id"])
        return box

    # -- 状态刷新 --------------------------------------------------------
    def _busy(self, cid):
        return bool(self.tasks and self.tasks.is_busy(cid))

    def _refresh_row(self, cid):
        refs = self._rows.get(cid)
        if not refs:
            return
        conv = refs["conv"]
        refs["title"].text = conv.get("title") or "新对话"
        count = sum(1 for m in (conv.get("messages") or []) if m.get("role") == "user")
        refs["meta"].text = "%s · %d 轮 · %s" % (
            timestamp_str(conv.get("updated")), count, conv.get("model") or "未指定模型")
        busy = self._busy(cid)
        refs["status"].opacity = 1 if busy else 0
        refs["status"].disabled = not busy
        if busy:
            refs["status"].text = "生成中 · 停止"
            refs["status"].active = True
            refs["status"]._refresh_style()

    def _refresh_states(self):
        for cid in list(self._rows):
            self._refresh_row(cid)

    # -- 操作 ------------------------------------------------------------
    def _stop(self, cid):
        if self.tasks:
            self.tasks.stop(cid)
        Clock.schedule_once(lambda _dt: self._refresh_row(cid), 0.3)

    def _rename(self, conv):
        def done(target, title):
            if self._rename_cb:
                self._rename_cb(target, title)
            else:
                self.store.rename(target["id"], title)
            self._refresh_row(target["id"])

        RenameSheet(self.app, conv, on_done=done).open()

    def _delete(self, cid):
        self._delete_cb(cid)
        refs = self._rows.pop(cid, None)
        if refs:
            self.body.remove_widget(refs["box"])
        if not self._rows:
            self.dismiss()

    def dismiss(self, *args, **kwargs):
        try:
            Clock.unschedule(self._tick)
        except Exception:
            pass
        return super().dismiss(*args, **kwargs)


# --------------------------------------------------------------------- 菜单

class MenuSheet(Sheet):
    def __init__(self, app, actions, **kwargs):
        theme = app.theme
        super().__init__("更多", theme, **kwargs)
        for label, callback in actions:
            pill = Pill(label, theme, height=dp(44), font_size=theme["body_font"] - 0.5,
                        padding_x=dp(14))
            pill.size_hint = (1, None)
            pill.bind(on_release=lambda inst, cb=callback: (self.dismiss(), cb()))
            self.body.add_widget(pill)
