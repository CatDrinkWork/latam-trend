"""PyInstaller 冻结入口：把 FastAPI 看板打成可直接双击运行的桌面程序。

- 冻结态下 app.* 已随包内置，直接导入即可；普通脚本运行时补齐项目根目录到 sys.path。
- 用 uvicorn.run(app, ...) 传入 ASGI 对象而非导入字符串，避免冻结后无法按模块名动态导入。
- 启动后延时打开默认浏览器，行为与 run.py 一键启动保持一致。
- 监听地址走 .env 的 SERVER_HOST（默认 0.0.0.0），同事可在同一局域网内直接打开看板。
"""

import sys
import threading
import webbrowser
from pathlib import Path

# 关闭打包运行时可能存在的 stdout 编码问题，保证中文日志正常显示。
for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except (ValueError, OSError):
            pass


def _ensure_app_importable() -> None:
    if getattr(sys, "frozen", False):
        return
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def main() -> None:
    _ensure_app_importable()

    import uvicorn
    from app.main import app
    from app.netinfo import access_lines
    from app.settings import settings

    # 默认监听全网卡，同一局域网内的同事可直接访问；.env 里写 SERVER_HOST=127.0.0.1 可收回本机。
    host = settings.server_host
    port = settings.server_port
    url = f"http://127.0.0.1:{port}/" if host in {"0.0.0.0", "::"} else f"http://{host}:{port}/"

    print("=" * 64)
    print(f"  {settings.app_name}")
    for line in access_lines(host, port):
        print("  " + line.strip())
    if host not in {"127.0.0.1", "localhost", "::1"}:
        print("  首次运行时若 Windows 弹防火墙提示，请勾选“专用网络”允许，否则同事访问不通。")
    print("  关闭本窗口即停止服务；数据库、日报和设计图保存在程序同级的 data 目录。")
    print("=" * 64)

    # 稍等服务起来再打开浏览器，避免打开空白页。
    threading.Timer(1.5, webbrowser.open, [url]).start()

    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
