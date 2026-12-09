"""测试环境统一事件循环，保证 Windows 下 psycopg 异步连接可用。"""

import asyncio
import sys

if sys.platform == "win32":
    # psycopg 不支持 Windows 默认 Proactor，测试进程与本地入口保持一致。
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
