FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY apps/ai/pyproject.toml ./
COPY apps/ai/app ./app
# LangGraph 检查点依赖随包安装，启动命令负责在 ai schema 幂等建表。
RUN pip install --no-cache-dir . && useradd --create-home ai
USER ai
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/ai/health', timeout=3)"
# 初始化显式失败时停止容器，避免在缺失表结构时假装就绪。
CMD ["sh", "-c", "python -m app.db.init && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
