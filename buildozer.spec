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

# 依赖：只保留必需项。requests 在 p4a 上会拉 charset_normalizer 的 Android 轮子导致装不上，
# 而 api.py 自带 urllib 回退，所以安卓端不装 requests，只带 certifi 提供 CA 证书。
requirements = python3,kivy==2.3.1,certifi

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
android.debug_artifact = moyu-debug
android.release_artifact = moyu-release

[buildozer]

log_level = 2
# 0 = 允许以 root 运行（WSL/容器里编译时不会弹交互确认）
warn_on_root = 0
