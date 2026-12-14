"""配色与字号（深色 / 浅色两套，参考 DeepSeek 网页版的克制风格）。"""

from __future__ import annotations

DARK = {
    "name": "dark",
    "bg": "#0F1115",
    "surface": "#151A22",
    "surface2": "#1E2430",
    "border": "#262D3A",
    "text": "#E9ECF2",
    "muted": "#8B94A6",
    "accent": "#4D6BFE",
    "accent_text": "#FFFFFF",
    "user_bubble": "#25314D",
    "ai_bubble": "#151A22",
    "input_bg": "#1A1F29",
    "code": "#7FD1AE",
    "link": "#7FA6FF",
    "reasoning_bg": "#12161E",
    "reasoning_text": "#A7B0C0",
    "danger": "#FF6B6B",
    "success": "#4ECB71",
}

LIGHT = {
    "name": "light",
    "bg": "#F5F6F8",
    "surface": "#FFFFFF",
    "surface2": "#EEF1F5",
    "border": "#DFE3EA",
    "text": "#1B1F26",
    "muted": "#6B7484",
    "accent": "#4D6BFE",
    "accent_text": "#FFFFFF",
    "user_bubble": "#E3EBFF",
    "ai_bubble": "#FFFFFF",
    "input_bg": "#F1F3F7",
    "code": "#0F7B5A",
    "link": "#2C5BD9",
    "reasoning_bg": "#F2F4F8",
    "reasoning_text": "#5B6472",
    "danger": "#D93025",
    "success": "#188038",
}

FONT_BODY = 15.0
FONT_SMALL = 11.5
FONT_TINY = 10.0
FONT_TITLE = 16.0


def get_theme(name="dark"):
    theme = dict(DARK if name != "light" else LIGHT)
    theme["body_font"] = FONT_BODY
    theme["small_font"] = FONT_SMALL
    theme["tiny_font"] = FONT_TINY
    theme["title_font"] = FONT_TITLE
    return theme


def rgba(hex_color, alpha=1.0):
    """'#RRGGBB' -> (r, g, b, a)；Kivy 的颜色值都是 0~1 浮点。"""
    value = (hex_color or "#000000").lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    try:
        r = int(value[0:2], 16) / 255.0
        g = int(value[2:4], 16) / 255.0
        b = int(value[4:6], 16) / 255.0
    except (ValueError, IndexError):
        r = g = b = 0.0
    return (r, g, b, alpha)
