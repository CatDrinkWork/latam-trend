"""PyInstaller 运行时钩子：冻结态下把解包目录加入 DLL 搜索路径。

cairocffi 通过 ctypes.util.find_library() 按 PATH 查找 cairo.dll，conda 版 Pillow 的
_imaging 也依赖同目录下的 jpeg/tiff/openjp2 等 DLL；而 PyInstaller 默认只把 _MEIPASS 加入
os.add_dll_directory，不写进 PATH，导致 find_library 找不到 cairo.dll、PIL 导入降级失败。
这里在解释器启动、导入业务模块之前，把 _MEIPASS 前置进 PATH 并注册为 DLL 目录，保证 cairo
及其依赖（fontconfig/freetype/pixman/intl）与 Pillow 编解码库都能被解析加载，4096 透明 PNG 正常输出。
"""

import os
import sys

if getattr(sys, "frozen", False):
    base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    os.environ["PATH"] = os.pathsep.join([base, os.environ.get("PATH", "")])
    if hasattr(os, "add_dll_directory"):
        try:
            os.add_dll_directory(base)
        except OSError:
            pass
