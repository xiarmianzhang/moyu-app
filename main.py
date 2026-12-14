#!/usr/bin/env python3
"""墨语 · 长文写作客户端（Kivy，可打包成安卓 APK）。

桌面直接跑：
    python main.py

安卓打包见 README.md（buildozer 一条命令，或用 GitHub Actions 免搭建）。
"""

from __future__ import annotations

import os

from kivy.app import App
from kivy.core.window import Window
from kivy.uix.boxlayout import BoxLayout
from kivy.utils import platform

from app.config import APP_NAME, VERSION, Settings, default_data_dir
from app.fonts import install as install_fonts
from app.platform_android import request_storage_permission, set_statusbar_color
from app.store import Store
from app.theme import get_theme, rgba
from app.ui.root import Root


def _setup_ssl_certs():
    """安卓上系统 CA 目录不可用，用 certifi 的证书链；桌面没有 certifi 时也不影响。"""
    try:
        import certifi

        bundle = certifi.where()
        if os.path.isfile(bundle):
            os.environ.setdefault("SSL_CERT_FILE", bundle)
    except Exception:
        pass


_setup_ssl_certs()


class MoyuApp(App):
    title = APP_NAME

    def build(self):
        self.data_dir = default_data_dir()
        self.settings = Settings(self.data_dir).load()
        self.theme = get_theme(self.settings.get("theme"))

        if platform == "android":
            Window.softinput_mode = "below_target"
        elif platform in ("win", "linux", "macosx"):
            # 桌面预览按手机比例开窗，方便看真实排版
            if not os.environ.get("MOYU_FULLSCREEN"):
                Window.size = (380, 720)

        install_fonts(self.data_dir, log=self._log)

        self.store = Store(self.data_dir).load()
        if self.store.current is None and self.store.conversations:
            self.store.select(self.store.conversations[0]["id"])

        Window.clearcolor = rgba(self.theme["bg"])
        set_statusbar_color(self.theme["surface"])

        self.container = BoxLayout(orientation="vertical")
        self.root_widget = Root(self)
        self.container.add_widget(self.root_widget)
        return self.container

    # -- 主题 ------------------------------------------------------------
    def apply_theme(self):
        self.theme = get_theme(self.settings.get("theme"))
        Window.clearcolor = rgba(self.theme["bg"])
        set_statusbar_color(self.theme["surface"])
        self.rebuild_ui()

    def toggle_theme(self):
        name = "light" if self.theme.get("name") != "light" else "dark"
        self.settings.set("theme", name)
        self.settings.save()
        self.apply_theme()

    def rebuild_ui(self):
        if getattr(self, "root_widget", None) is not None:
            self.container.remove_widget(self.root_widget)
        self.root_widget = Root(self)
        self.container.add_widget(self.root_widget)

    # -- 生命周期 --------------------------------------------------------
    def on_start(self):
        if platform == "android":
            # 写「下载/墨语」需要旧版存储权限；不同意也不影响主要功能
            request_storage_permission()

    def on_pause(self):
        # 切到后台别被杀掉，回来还能接着写
        self.settings.save()
        self.store.save()
        return True

    def on_resume(self):
        pass

    def on_stop(self):
        try:
            self.settings.save()
            self.store.save()
        except Exception:
            pass

    @staticmethod
    def _log(message):
        print(message)


if __name__ == "__main__":
    MoyuApp().run()
