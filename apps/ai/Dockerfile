FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY apps/ai/pyproject.toml ./
COPY apps/ai/app ./app
# 国内服务器构建时默认使用清华镜像；其他环境可通过 Compose 构建参数覆盖。
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PIP_TRUSTED_HOST=pypi.tuna.tsinghua.edu.cn
# LangGraph 检查点依赖随包安装，启动命令负责在 ai schema 幂等建表。
RUN PIP_INDEX_URL="${PIP_INDEX_URL}" \
    PIP_TRUSTED_HOST="${PIP_TRUSTED_HOST}" \
    PIP_DEFAULT_TIMEOUT=60 \
    pip install --no-cache-dir . \
    && useradd --create-home ai
USER ai
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/ai/health', timeout=3)"
# 初始化显式失败时停止容器，避免在缺失表结构时假装就绪。
CMD ["sh", "-c", "python -m app.db.init && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
