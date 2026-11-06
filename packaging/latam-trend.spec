# -*- mode: python ; coding: utf-8 -*-
"""拉美体育文娱趋势选品助手 —— PyInstaller 打包配置（onedir）。

用法（在项目根目录或任意目录执行均可，路径按 spec 所在目录推导）：
    python -m PyInstaller packaging/latam-trend.spec --noconfirm

产物：packaging/dist/LatamTrendAssistant/  （内含 LatamTrendAssistant.exe 与 _internal）
"""

import os
import sys
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

# SPECPATH 是本 spec 文件所在目录（packaging/），项目根目录为其上一级。
ROOT = os.path.abspath(os.path.join(SPECPATH, os.pardir))

APP_NAME = "LatamTrendAssistant"

# 随包内置的只读资源：静态前端、来源配置、含密钥的 .env（内部使用）。
# 目标目录保持与源码一致，settings.py 在冻结态会从 _MEIPASS 读取它们。
datas = [
    (os.path.join(ROOT, "app", "static"), os.path.join("app", "static")),
    (os.path.join(ROOT, "config"), "config"),
    (os.path.join(ROOT, ".env"), "."),
]

# uvicorn / apscheduler / anyio 存在按名字动态导入的实现模块，需显式收集，
# 否则冻结后运行期会 MissingModule。certifi 提供 https 根证书。
hiddenimports = []
hiddenimports += collect_submodules("uvicorn")
hiddenimports += collect_submodules("apscheduler")
hiddenimports += collect_submodules("feedparser")
hiddenimports += [
    "anyio._backends._asyncio",
    "h11",
    "websockets",
    "email.utils",
    "encodings.idna",
    "app.main",
    "app.settings",
    "app.netinfo",
    "app.research",
    "app.sources",
    "app.storage",
    "app.scheduler",
    "app.ai_image",
    "app.analyzer",
    "app.artwork",
    "app.print_artwork",
    "app.print_png",
    "app.models",
    "app.tiktok_shop_br",
]

# certifi 的 cacert.pem 作为数据文件带上，保证 httpx 走 https 时能校验证书。
datas += collect_data_files("certifi")

# conda 环境把 ssl/sqlite/ctypes/expat 等原生 DLL 放在 Library/bin，
# 不在 PyInstaller 默认扫描路径上，会导致 _ssl/_sqlite3/_hashlib/pyexpat 等 .pyd 报
# "Library not found"。这里显式把这些 DLL 打进包里，否则冻结后 import ssl/sqlite3 会直接崩。
CONDA_LIB_BIN = os.path.join(sys.prefix, "Library", "bin")
_CONDA_DLL_KEYS = (
    # 运行时基础库（ssl/sqlite/ctypes/expat 等）
    "libssl", "libcrypto", "sqlite3", "ffi", "libexpat",
    "liblzma", "libbz2", "zlib", "yaml", "libiconv", "libintl",
    # cairo 渲染栈（PNG 导出所需，必须整套同频道一致，否则 fontconfig/cairo 加载失败）
    "cairo", "fontconfig", "freetype", "pixman", "pango", "harfbuzz",
    "fribidi", "graphite", "gobject", "glib", "gio", "gthread", "gmodule",
    "pcre2", "libpng", "intl",
    # Pillow(_imaging) 编解码依赖（conda 放在 Library/bin，PyInstaller 默认钩子漏收）
    "tiff", "jpeg", "turbojpeg", "openjp", "webp", "sharpyuv", "lcms",
    "deflate", "brotli", "zlib-ng", "lzma",
)
binaries = []
if os.path.isdir(CONDA_LIB_BIN):
    for _fn in sorted(os.listdir(CONDA_LIB_BIN)):
        _low = _fn.lower()
        if _low.endswith(".dll") and any(key in _low for key in _CONDA_DLL_KEYS):
            binaries.append((os.path.join(CONDA_LIB_BIN, _fn), "."))

a = Analysis(
    [os.path.join(ROOT, "packaging", "freeze_main.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[os.path.join(SPECPATH, "rthook_cairo.py")],
    excludes=["pytest", "tkinter"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,  # 保留控制台窗口，方便查看日志、关窗即停服务
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name=APP_NAME,
)
