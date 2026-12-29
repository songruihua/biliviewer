"""Entry point for running the BiliViewer local dashboard."""

from __future__ import annotations

import argparse
import threading
import webbrowser
from pathlib import Path

from server import start_server
from version import VERSION


def main() -> None:
    parser = argparse.ArgumentParser(description="BiliViewer - B 站频道更新聚合看板")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址 (默认 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="监听端口 (默认 8765)")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    parser.add_argument(
        "--password",
        default=None,
        help="设置访问密码 (也可通过环境变量 BILIVIEWER_PASSWORD 配置)",
    )
    parser.add_argument("--version", action="version", version=f"BiliViewer v{VERSION}")
    args = parser.parse_args()

    base_dir = Path(__file__).resolve().parent
    server, storage, refresher, auth = start_server(
        base_dir,
        host=args.host,
        port=args.port,
        password=args.password,
    )
    url = f"http://{args.host}:{server.server_port}"
    summary = storage.get_summary()

    print(f"BiliViewer v{VERSION} 已启动: {url}")
    print(f"已加载频道: {summary['total_channels']} 个 | 当前未读视频: {summary['unread_count']} 条")
    print(f"访问鉴权: {'已开启 (30天记住登录)' if auth.enabled else '未开启 (本地免密模式)'}")
    print("按 Ctrl+C 停止服务")

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭 BiliViewer...")
    finally:
        refresher.stop_scheduler()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
