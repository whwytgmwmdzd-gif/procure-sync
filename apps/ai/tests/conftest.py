"""测试环境统一事件循环，保证 Windows 下 psycopg 异步连接可用。"""

import asyncio
import os
import sys

# 测试固定使用内置 Python 后端，避免开发者根目录 .env 切换 n8n 后污染既有单测。
os.environ["AI_AGENT_BACKEND"] = "python"

if sys.platform == "win32":
    # psycopg 不支持 Windows 默认 Proactor，测试进程与本地入口保持一致。
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
