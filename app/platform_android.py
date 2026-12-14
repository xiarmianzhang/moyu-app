"""安卓平台相关的小工具（桌面端全部安全降级为空实现）。"""

from __future__ import annotations

import os

try:
    from kivy.utils import platform as _platform
except Exception:  # pragma: no cover - 纯逻辑测试时不装 kivy 也能 import
    _platform = ""


def is_android():
    return _platform == "android"


def _android_context():
    from jnius import autoclass

    return autoclass("org.kivy.android.PythonActivity").mActivity


def toast(message, long_duration=False):
    """安卓原生 Toast 提示；桌面端返回 False 由 UI 自己处理。"""
    if not is_android():
        return False
    try:
        from jnius import autoclass, cast

        Toast = autoclass("android.widget.Toast")
        duration = Toast.LENGTH_LONG if long_duration else Toast.LENGTH_SHORT
        Toast.makeText(_android_context(), cast("java.lang.CharSequence", str(message)), duration).show()
        return True
    except Exception:
        return False


def export_dir(app_data_dir):
    """选一个用户最容易找到的目录写 .md：
    1) 手机公共 Download/墨语（大多数机型的文件管理器首页就能看到）
    2) 应用专属外部目录 Android/data/<包名>/files/exports（免权限一定可写）
    3) 应用内部目录（最后兜底）
    """
    if is_android():
        for candidate in ("/storage/emulated/0/Download/墨语", "/sdcard/Download/墨语"):
            try:
                os.makedirs(candidate, exist_ok=True)
                probe = os.path.join(candidate, ".w")
                with open(probe, "w", encoding="utf-8") as fh:
                    fh.write("1")
                os.remove(probe)
                return candidate
            except OSError:
                continue
        try:
            base = _android_context().getExternalFilesDir(None)
            if base is not None:
                path = os.path.join(base.getAbsolutePath(), "exports")
                os.makedirs(path, exist_ok=True)
                return path
        except Exception:
            pass
    path = os.path.join(app_data_dir, "exports")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        return app_data_dir
    return path


def request_storage_permission():
    """Android 9 及以下申请一次写外部存储权限，失败不影响使用。"""
    if not is_android():
        return False
    try:
        from android.permissions import Permission, request_permissions

        request_permissions([Permission.WRITE_EXTERNAL_STORAGE, Permission.READ_EXTERNAL_STORAGE])
        return True
    except Exception:
        return False


def set_statusbar_color(hex_color):
    """把状态栏改成与主题一致（Android 11+ 可用，失败忽略）。"""
    if not is_android():
        return False
    try:
        from jnius import autoclass, cast

        activity = _android_context()
        window = activity.getWindow()
        WindowManager = autoclass("android.view.WindowManager")
        window.clearFlags(WindowManager.LayoutParams.FLAG_TRANSLUCENT_STATUS)
        window.addFlags(WindowManager.LayoutParams.FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS)
        value = hex_color.lstrip("#")
        color = int("FF" + value, 16) - (1 << 32)  # 转成 Java int
        window.setStatusBarColor(color)
        return True
    except Exception:
        return False


def open_keyboard():  # 预留：不同机型弹出键盘时机不同
    return False
