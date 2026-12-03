FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY apps/ai/pyproject.toml ./
COPY apps/ai/app ./app
RUN pip install --no-cache-dir . && useradd --create-home ai
USER ai
EXPOSE 8000
# 初始化显式失败时停止容器，避免在缺失表结构时假装就绪。
CMD ["sh", "-c", "python -m app.db.init && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
