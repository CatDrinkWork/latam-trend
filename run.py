"""一键启动拉美体育文娱趋势选品助手看板。

在项目根目录执行即可，无需再手打 uvicorn 命令，也不会有相对导入报错：

    python run.py                 # 启动完整服务并自动打开浏览器
    python run.py --offline       # 启动前先用离线演示数据生成一份日报
    python run.py --port 8080     # 换一个端口
    python run.py --no-browser    # 只启动服务，不自动打开浏览器
    python run.py --host 127.0.0.1  # 只允许本机访问（默认监听 0.0.0.0，局域网可访问）
"""

import argparse
import sys
import threading
import webbrowser
from pathlib import Path

# 把项目根目录放进模块搜索路径，这样 run.py 作为顶层脚本运行时，
# 也能以包的方式导入 app.*，从而正常解析 app 内部的相对导入。
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _check_dependencies() -> bool:
    """启动前检查关键第三方依赖，缺失时给出中文提示而不是直接抛栈。"""
    missing = []
    for package in ("fastapi", "uvicorn"):
        try:
            __import__(package)
        except ImportError:
            missing.append(package)
    if missing:
        print("缺少运行依赖：" + "、".join(missing))
        print("请先在 project 根目录执行：pip install -r requirements.txt")
        return False
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="一键启动拉美趋势选品助手看板")
    parser.add_argument("--host", default=None, help="监听地址，默认取 .env 的 SERVER_HOST（未配置时为 0.0.0.0，局域网可访问）")
    parser.add_argument("--port", type=int, default=None, help="监听端口，默认取 .env 的 SERVER_PORT（未配置时为 8000）")
    parser.add_argument("--offline", action="store_true", help="启动前用离线演示数据生成一份日报")
    parser.add_argument("--reload", action="store_true", help="开发模式，改代码自动重启")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args()

    if not _check_dependencies():
        raise SystemExit(1)

    import uvicorn
    from app.main import app
    from app.netinfo import access_lines
    from app.settings import settings

    if args.offline:
        from app.research import run_research

        print(f"正在用离线演示数据生成 {settings.research_market} 市场日报……")
        run_research(offline=True, market=settings.research_market)

    host = args.host or settings.server_host
    port = args.port or settings.server_port

    # 监听 0.0.0.0 时浏览器仍走 127.0.0.1，局域网地址只在控制台提示给同事用。
    url = f"http://127.0.0.1:{port}/" if host in {"0.0.0.0", "::"} else f"http://{host}:{port}/"
    print(settings.app_name)
    for line in access_lines(host, port):
        print(line)
    print("按 Ctrl+C 可停止服务。")
    if host not in {"127.0.0.1", "localhost", "::1"}:
        print("提示：首次监听全网卡时 Windows 可能弹防火墙提示，请勾选“专用网络”允许，否则同事访问不通。")

    if not args.no_browser:
        # 稍等一秒让服务先起来，再打开默认浏览器，避免打开空白页。
        threading.Timer(1.5, webbrowser.open, [url]).start()

    uvicorn.run("app.main:app" if args.reload else app, host=host, port=port, reload=args.reload)


if __name__ == "__main__":
    main()
