[app]

# 应用信息
title = 墨语
package.name = writer
package.domain = com.moyu

# 源码
source.dir = .
source.include_exts = py,png,jpg,kv,atlas,json,ttf,otf,md,txt
source.exclude_dirs = tests,.testtmp,.github,__pycache__,data,exports
source.exclude_patterns = *.pyc,*.log,*.md.bak

version = 1.0.0

# 依赖：Kivy 2.3 自身会带 requests/certifi 等纯 Python 包；这里显式锁 charset-normalizer 3.4.4，
# 因为 3.5.x 开始发布 Android 轮子，p4a 的自动解析器会把它当纯 Python 交给宿主 pip，导致安装失败。
requirements = python3,kivy==2.3.1,certifi,charset-normalizer==3.4.4

# 竖屏；长文阅读更顺手
orientation = portrait
fullscreen = 0

# 图标 / 启动图
icon.filename = %(source.dir)s/assets/icon.png
presplash.filename = %(source.dir)s/assets/presplash.png

# 安卓参数
android.permissions = INTERNET,WRITE_EXTERNAL_STORAGE,READ_EXTERNAL_STORAGE
android.api = 34
android.minapi = 24
# p4a 当前推荐 NDK 28c（GitHub Actions / WSL2 都可用）；build-tools 固定稳定版
android.ndk = 28c
android.build_tools_version = 34.0.0
# Redmi 14C 是 64 位机型；只打 arm64 体积更小、编译更快
android.archs = arm64-v8a
android.allow_backup = True
android.accept_sdk_license = True
# 产物格式（不是文件名）：apk / aab / aar
android.debug_artifact = apk
android.release_artifact = apk

[buildozer]

log_level = 2
# 0 = 允许以 root 运行（WSL/容器里编译时不会弹交互确认）
warn_on_root = 0
