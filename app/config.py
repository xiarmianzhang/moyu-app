"""应用配置：服务商预设、思考模式适配、设置读写。

设计要点
--------
* 所有设置都存在一个 json 里，未知字段会被原样保留（便于以后升级不丢配置）。
* "思考模式" 各家 API 支持方式不同，用 ``thinking_style`` 抽象：
    - ``thinking_param`` : 下发 ``thinking:{type:enabled/disabled}`` + ``reasoning_effort``
                           （DeepSeek 官方 2026 版接口就是这个协议）
    - ``effort``         : 只发 ``reasoning_effort``（多数 OpenAI 兼容网关）
    - ``budget``         : 下发 ``thinking:{type, budget_tokens}``（硅基流动 / Anthropic 兼容）
    - ``model``          : 靠换模型实现（只有模型名区分思考/非思考的旧服务）
    - ``none``           : 不下发参数
"""

from __future__ import annotations

import json
import os
import time
from copy import deepcopy

APP_NAME = "墨语"
APP_ID = "com.moyu.writer"
VERSION = "1.0.0"

# ---------------------------------------------------------------- 思考强度

EFFORTS = {
    "low": {
        "label": "低",
        "budget": 2048,
        "openai": "low",
        "deepseek": "low",
        "tip": "快速思考，适合润色、改写、短文案，几秒出结果",
    },
    "medium": {
        "label": "中",
        "budget": 8192,
        "openai": "medium",
        "deepseek": "high",
        "tip": "平衡速度与质量，日常长文写作的默认档",
    },
    "high": {
        "label": "高",
        "budget": 24576,
        "openai": "high",
        "deepseek": "max",
        "tip": "深度构思，适合长篇结构、复杂设定，耗时和花费更高",
    },
}
EFFORT_ORDER = ["low", "medium", "high"]

# ---------------------------------------------------------------- 服务商预设

PRESETS = {
    "deepseek": {
        "label": "DeepSeek 官方",
        "api_base": "https://api.deepseek.com/v1",
        "models": ["deepseek-flash", "deepseek-v4-pro"],
        "thinking_style": "thinking_param",
        # DeepSeek 只认 low / high / max，中间档 medium 官方会映射成 high
        "effort_map": {"low": "low", "medium": "high", "high": "max"},
        "context_window": 1048576,
        "supports_effort": True,
        # 思考模式下 temperature 官方不生效，别发出去免得误导
        "thinking_ignores_temperature": True,
        "note": "下发 thinking:{type:enabled/disabled} + reasoning_effort:low/high/max；"
                "上下文 1M，思考模式默认开启（本 App 会显式关掉或打开）。",
    },
    "siliconflow": {
        "label": "硅基流动 SiliconFlow",
        "api_base": "https://api.siliconflow.cn/v1",
        "models": [
            "deepseek-ai/DeepSeek-V3.2-Exp",
            "deepseek-ai/DeepSeek-R1",
            "Qwen/Qwen3-235B-A22B-Instruct-2507",
            "moonshotai/Kimi-K2-Instruct-0905",
        ],
        "thinking_style": "budget",
        "effort_map": {"low": "low", "medium": "medium", "high": "high"},
        "thinking_model": "",
        "plain_model": "",
        "context_window": 131072,
        "supports_effort": True,
        "note": "下发生成参数 thinking={type:enabled, budget_tokens}，强度直接映射到预算。",
    },
    "openrouter": {
        "label": "OpenRouter",
        "api_base": "https://openrouter.ai/api/v1",
        "models": [
            "deepseek/deepseek-chat-v3.1",
            "deepseek/deepseek-r1",
            "qwen/qwen3-235b-a22b-thinking-2507",
            "openai/gpt-4.1",
        ],
        "thinking_style": "effort",
        "effort_map": {"low": "low", "medium": "medium", "high": "high"},
        "thinking_model": "",
        "plain_model": "",
        "context_window": 131072,
        "supports_effort": True,
        "note": "下发 reasoning_effort=low/medium/high。",
    },
    "custom": {
        "label": "自建 / 其他兼容接口",
        "api_base": "http://127.0.0.1:8000/v1",
        "models": [],
        "thinking_style": "effort",
        "effort_map": {"low": "low", "medium": "medium", "high": "high"},
        "thinking_model": "",
        "plain_model": "",
        "context_window": 65536,
        "supports_effort": True,
        "note": "任何 OpenAI 兼容的 /chat/completions 服务都可以填这里。",
    },
}

THINKING_STYLE_CHOICES = [
    ("auto", "自动（跟随服务商）"),
    ("thinking_param", "thinking 开关 + reasoning_effort"),
    ("effort", "只发 reasoning_effort"),
    ("model", "切换模型"),
    ("budget", "thinking.budget_tokens"),
    ("none", "不下发（仅提示词）"),
]

# 老模型名（2025 版 deepseek-chat / deepseek-reasoner）已经下线，读到就自动迁到新名字
LEGACY_MODELS = {
    "deepseek-chat": "deepseek-flash",
    "deepseek-reasoner": "deepseek-flash",
    "deepseek-coder": "deepseek-flash",
}

DEFAULT_SYSTEM_PROMPT = (
    "你是一位擅长中文长文写作的助手，尤其擅长小说、文章、报告和方案。\n"
    "写作要求：结构清晰、细节具体、语言自然，避免空话和套话；"
    "篇幅较长时使用小标题分节，必要时先给结构再展开。\n"
    "除非用户另有要求，否则直接输出成稿，不要复述我的问题。"
)

# ---------------------------------------------------------------- 默认设置

DEFAULT_SETTINGS = {
    "preset": "deepseek",
    "api_base": PRESETS["deepseek"]["api_base"],
    "api_key": "",
    "models": list(PRESETS["deepseek"]["models"]),
    "model": "deepseek-flash",
    "thinking": False,
    "effort": "medium",
    "thinking_style": "auto",
    "temperature": 0.7,
    "max_tokens": 0,  # 0 = 交给服务端默认（非思考 8K / 思考 64K，max 档 128K）
    "context_window": 1048576,
    "system_prompt": DEFAULT_SYSTEM_PROMPT,
    "stream": True,
    "theme": "dark",
    "font_scale": 1.0,
    "max_parallel": 3,
    "extra_params": {},
    "skip_params": [],
    "onboarded": False,
}


def default_data_dir():
    """设置/会话的存放目录；桌面端优先 ~/.moyu，不可写时退回当前目录。"""
    override = os.environ.get("MOYU_DATA_DIR")
    if override:
        try:
            os.makedirs(override, exist_ok=True)
            return os.path.abspath(override)
        except OSError:
            pass
    candidates = []
    home = os.path.expanduser("~")
    if home and home != "~":
        candidates.append(os.path.join(home, ".moyu"))
    candidates.append(os.path.join(os.path.expanduser("."), "moyu-data"))
    for path in candidates:
        try:
            os.makedirs(path, exist_ok=True)
            probe = os.path.join(path, ".write_test")
            with open(probe, "w", encoding="utf-8") as fh:
                fh.write("ok")
            os.remove(probe)
            return path
        except OSError:
            continue
    return os.path.abspath("moyu-data")


class Settings:
    """轻量设置容器（dict 存储，属性访问更方便）。"""

    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, "settings.json")
        self.data = deepcopy(DEFAULT_SETTINGS)
        self._dirty = False

    # -- 读写 ------------------------------------------------------------
    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                merged = deepcopy(DEFAULT_SETTINGS)
                merged.update(raw)
                self.data = merged
        except (OSError, ValueError):
            pass
        self._migrate()
        return self

    def _migrate(self):
        """把旧版本留下的模型名/默认值迁到当前接口。"""
        models = []
        for name in self.get("models") or []:
            models.append(LEGACY_MODELS.get(name, name))
        # 去重且保序
        seen = []
        for name in models:
            if name not in seen:
                seen.append(name)
        if seen:
            self.data["models"] = seen
        model = self.get("model") or ""
        if model in LEGACY_MODELS:
            self.data["model"] = LEGACY_MODELS[model]
        if self.get("preset") == "deepseek":
            if not self.data.get("model"):
                self.data["model"] = "deepseek-flash"
            # 老默认值跟着换成新接口的默认值（1M 上下文 / max_tokens 交给服务端）
            if self.data.get("context_window") in (0, 131072):
                self.data["context_window"] = 1048576
            if self.data.get("max_tokens") == 8192:
                self.data["max_tokens"] = 0

    def save(self):
        payload = json.dumps(self.data, ensure_ascii=False, indent=2)
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, self.path)
            self._dirty = False
            return True
        except OSError:
            return False

    # -- 访问 ------------------------------------------------------------
    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        self._dirty = True

    def update(self, values):
        self.data.update(values)
        self._dirty = True

    def as_dict(self):
        return deepcopy(self.data)

    # -- 派生值 ----------------------------------------------------------
    @property
    def preset(self):
        return PRESETS.get(self.get("preset"), PRESETS["deepseek"])

    def effective_style(self):
        style = self.get("thinking_style", "auto")
        if style and style != "auto":
            return style
        return self.preset.get("thinking_style", "none")

    def supports_effort(self):
        return self.effective_style() in ("effort", "budget", "thinking_param")

    def context_window(self):
        try:
            return int(self.get("context_window") or 0) or int(self.preset.get("context_window", 1048576))
        except (TypeError, ValueError):
            return 1048576

    def effort_info(self):
        return EFFORTS.get(self.get("effort", "medium"), EFFORTS["medium"])

    def effort_value_for(self, key):
        """某个强度档在该服务商下应该下发的值。

        DeepSeek 只认 low/high/max；OpenAI 系认 low/medium/high；
        budget 系直接用 token 预算。映射写在预设的 ``effort_map`` 里。
        """
        style = self.effective_style()
        info = EFFORTS.get(key, EFFORTS["medium"])
        if style == "budget":
            return info["budget"]
        if style == "model":
            return None
        mapping = self.preset.get("effort_map") or {
            "low": "low",
            "medium": "medium",
            "high": "high",
        }
        return mapping.get(key, "high")

    def effort_value(self):
        return self.effort_value_for(self.get("effort", "medium"))

    def effort_hint(self, key=None):
        """人话描述这一档实际会下发什么参数（面板里直接给用户看）。"""
        key = key or self.get("effort", "medium")
        style = self.effective_style()
        if style == "model":
            return "仅切换模型，无强度参数"
        if style == "budget":
            return "budget_tokens: %s" % self.effort_value_for(key)
        if style in ("effort", "thinking_param"):
            return "reasoning_effort: %s" % self.effort_value_for(key)
        return "不下发参数"

    def request_preview(self):
        """给设置/强度面板展示「实际会发什么参数」。"""
        style = self.effective_style()
        thinking = bool(self.get("thinking"))
        if style == "model":
            preset = self.preset
            name = preset.get("thinking_model") if thinking else preset.get("plain_model")
            return "model: %s" % (name or self.get("model") or "-")
        if style == "thinking_param":
            if not thinking:
                return 'thinking: {"type": "disabled"}'
            return 'thinking: {"type": "enabled"} · reasoning_effort: %s' % self.effort_value()
        if style == "effort":
            if not thinking:
                return "思考已关闭（不下发 reasoning_effort）"
            return "reasoning_effort: %s" % self.effort_value()
        if style == "budget":
            if not thinking:
                return 'thinking: {"type": "disabled"}'
            return 'thinking: {"type": "enabled", "budget_tokens": %s}' % self.effort_value()
        return "不下发思考参数（仅依赖模型自身行为）"

    def model_list(self):
        models = [m for m in (self.get("models") or []) if m]
        if not models:
            models = list(self.preset.get("models") or [])
        return models

    # -- 操作 ------------------------------------------------------------
    def apply_preset(self, name):
        preset = PRESETS.get(name)
        if not preset:
            return
        self.data["preset"] = name
        self.data["api_base"] = preset["api_base"]
        self.data["models"] = list(preset["models"])
        self.data["model"] = preset["models"][0] if preset["models"] else ""
        self.data["context_window"] = preset["context_window"]
        self.data["thinking_style"] = "auto"
        if preset["thinking_style"] != "model":
            self.data["thinking"] = False
        self._dirty = True

    def add_model(self, name):
        name = (name or "").strip()
        if not name:
            return False
        models = list(self.get("models") or [])
        if name in models:
            return False
        models.append(name)
        self.data["models"] = models
        self._dirty = True
        return True

    def remove_model(self, name):
        models = [m for m in (self.get("models") or []) if m != name]
        self.data["models"] = models
        if self.data.get("model") == name and models:
            self.data["model"] = models[0]
        self._dirty = True

    def toggle_thinking(self):
        return self.set_thinking(not self.get("thinking", False))

    def cycle_effort(self):
        order = EFFORT_ORDER
        cur = self.get("effort", "medium")
        idx = order.index(cur) if cur in order else 1
        self.data["effort"] = order[(idx + 1) % len(order)]
        self._dirty = True
        return self.data["effort"]

    def set_effort(self, key):
        if key in EFFORTS:
            self.data["effort"] = key
            self._dirty = True
            return True
        return False

    def set_thinking(self, value):
        self.data["thinking"] = bool(value)
        if self.effective_style() == "model":
            preset = self.preset
            if value and preset.get("thinking_model"):
                self.data["model"] = preset["thinking_model"]
            elif not value and preset.get("plain_model"):
                self.data["model"] = preset["plain_model"]
        self._dirty = True
        return bool(value)

    # -- 展示 ------------------------------------------------------------
    def describe(self):
        effort = self.effort_info()
        if self.get("thinking"):
            if self.supports_effort():
                return "思考：开 · %s强度（%s）" % (effort["label"], self.effort_value())
            return "思考：开"
        return "思考：关"


def timestamp_str(ts=None):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts or time.time()))
