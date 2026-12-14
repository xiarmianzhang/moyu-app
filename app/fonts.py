"""中文字体安装。

Kivy 自带的 Roboto 没有汉字，安卓上如果不换字体，界面会全是方框。
这里按优先级找一个能用的 CJK 字体并顶替默认字体 "Roboto"：

1. 应用自带 assets/fonts/cjk.ttf（想保证任何机型都正常，放一个即可）
2. 安卓系统字体 /system/fonts/NotoSansCJK-Regular.ttc 等
3. 桌面端：Windows 微软雅黑 / macOS 苹方 / Linux Noto

同时注册 "Mono" 等宽字体供代码块使用。
"""

from __future__ import annotations

import os
import sys

from kivy.core.text import LabelBase

_ANDROID_CANDIDATES = [
    "/system/fonts/NotoSansCJK-Regular.ttc",
    "/system/fonts/NotoSansSC-Regular.otf",
    "/system/fonts/NotoSansSC-Regular.ttf",
    "/system/fonts/SourceHanSansSC-Regular.otf",
    "/system/fonts/NotoSansCJKsc-Regular.otf",
    "/system/fonts/DroidSansFallbackFull.ttf",
    "/system/fonts/DroidSansFallback.ttf",
    "/system/fonts/HanSans-Regular.ttf",
    "/system/fonts/MiSans-Regular.ttf",
    "/system/fonts/MiSansVF.ttf",
]

_DESKTOP_CANDIDATES = [
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
]

_BOLD_CANDIDATES = [
    "C:/Windows/Fonts/msyhbd.ttc",
    "/system/fonts/NotoSansCJK-Bold.ttc",
    "/System/Library/Fonts/PingFang.ttc",
]

_LOCAL_NAMES = [
    "cjk.ttf",
    "cjk.otf",
    "cjk.ttc",
    "NotoSansSC-Regular.otf",
    "NotoSansSC-Regular.ttf",
    "SourceHanSansSC-Regular.otf",
    "LXGWWenKai-Regular.ttf",
]

installed_font = None


def _app_dirs():
    dirs = []
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dirs.append(os.path.join(here, "assets", "fonts"))
    dirs.append(os.path.join(os.getcwd(), "assets", "fonts"))
    try:
        from kivy.app import App

        dirs.append(os.path.join(App.get_running_app().directory or ".", "assets", "fonts"))
    except Exception:
        pass
    return dirs


def find_cjk_font():
    for directory in _app_dirs():
        for name in _LOCAL_NAMES:
            path = os.path.join(directory, name)
            if os.path.exists(path) and os.path.getsize(path) > 1024:
                return path
    pool = list(_ANDROID_CANDIDATES) + list(_DESKTOP_CANDIDATES)
    if sys.platform.startswith("win"):
        pool = _DESKTOP_CANDIDATES[:4] + _ANDROID_CANDIDATES
    for path in pool:
        if os.path.exists(path) and os.path.getsize(path) > 1024:
            return path
    return None


def find_bold_font():
    for path in _BOLD_CANDIDATES:
        if os.path.exists(path) and os.path.getsize(path) > 1024:
            return path
    return None


def install(base_dir=None, log=print):
    """注册 CJK 字体重排；返回实际使用的字体路径（找不到返回 None）。"""
    global installed_font
    path = find_cjk_font()
    if not path:
        log("[fonts] 没找到中文字体，界面可能显示方框。请把字体放到 assets/fonts/cjk.ttf")
        _register_mono(log)
        return None
    bold = find_bold_font() or path
    try:
        # 顶替默认字体名，这样所有没显式指定字体的控件都会跟着变
        LabelBase.register(
            name="Roboto",
            fn_regular=path,
            fn_bold=bold,
            fn_italic=path,
            fn_bolditalic=bold,
        )
        installed_font = path
        log("[fonts] 中文字体：%s" % path)
    except Exception as exc:  # 字体文件损坏 / 不支持的格式
        log("[fonts] 注册失败：%s" % exc)
        installed_font = None
    _register_mono(log)
    return installed_font


def _register_mono(log=print):
    try:
        import kivy

        mono = os.path.join(os.path.dirname(kivy.__file__), "data", "fonts", "RobotoMono-Regular.ttf")
        if os.path.exists(mono):
            LabelBase.register(name="Mono", fn_regular=mono, fn_bold=mono, fn_italic=mono, fn_bolditalic=mono)
    except Exception as exc:
        log("[fonts] 等宽字体注册失败：%s" % exc)
