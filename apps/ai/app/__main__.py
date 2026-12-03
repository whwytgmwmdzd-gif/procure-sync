"""本地启动入口，兼容 Windows 上 psycopg 对事件循环的要求。"""

import asyncio
import sys

import uvicorn


def main() -> None:
    """Windows 默认 Proactor 不支持 psycopg，创建服务器前切换 Selector。"""
    config = uvicorn.Config("app.main:app", host="127.0.0.1", port=8000)
    server = uvicorn.Server(config)
    # 直接运行 serve，避免新版 uvicorn 的内部工厂再次切回 Proactor。
    with asyncio.Runner(
        loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None
    ) as runner:
        runner.run(server.serve())


if __name__ == "__main__":
    main()
