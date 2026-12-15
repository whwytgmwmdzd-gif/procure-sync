"""可替换的向量提供方；不把无密钥开发模式伪装为语义模型。"""

import hashlib
import math
import re
from typing import Protocol

import httpx

from app.config import Settings


class EmbeddingProvider(Protocol):
    """文档写入与查询必须使用同一提供方和维度。"""

    # 提供方标识写入文档，检索只比较同一向量空间。
    identity: str

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """批量生成与数据库维度一致的非零向量。"""
        ...


class HashEmbedding:
    """确定性词袋哈希，仅供无外部 Key 的开发联调。"""

    def __init__(self, dimension: int):
        """维度加入标识，避免不同配置的结果混在一起。"""
        # 使用稳定摘要而非 Python 随机化 hash。
        self.dimension = dimension
        # 固定版本便于未来变更切词方式后识别旧数据。
        self.identity = f"hash-v1:{dimension}"

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """按中文单字与英文词哈希累加，并归一化供余弦检索。"""
        vectors = []
        for text in texts:
            vector = [0.0] * self.dimension
            tokens = re.findall(r"[\u4e00-\u9fff]|[a-z0-9_]+", text.lower()) or [text]
            for token in tokens:
                digest = hashlib.sha256(token.encode("utf-8")).digest()
                vector[int.from_bytes(digest[:8], "big") % self.dimension] += 1.0
            norm = math.sqrt(sum(value * value for value in vector))
            vectors.append([value / norm for value in vector])
        return vectors


class OpenAIEmbedding:
    """只在显式配置完整时调用兼容 OpenAI 的 embeddings 接口。"""

    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        """复用服务 HTTP 客户端，避免每个切片新建连接。"""
        # 配置对象中的密钥保持 SecretStr。
        self.settings = settings
        # 客户端生命周期由应用管理。
        self.client = client
        # 同模型不同网关也可能使用不同权重；显式别名仅用于访问地址不同但模型完全一致的容器。
        self.identity = settings.embedding_identity or (
            f"openai:{settings.embedding_base_url.rstrip('/')}"
            f":{settings.embedding_model}:{settings.embedding_dim}"
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """校验顺序、数量和维度，异常时不回退写入哈希向量。"""
        response = await self.client.post(
            f"{self.settings.embedding_base_url.rstrip('/')}/embeddings",
            headers={
                "Authorization": f"Bearer {self.settings.embedding_api_key.get_secret_value()}"
            },
            json={
                "model": self.settings.embedding_model,
                "input": texts,
                "dimensions": self.settings.embedding_dim,
            },
        )
        response.raise_for_status()
        rows = sorted(response.json()["data"], key=lambda row: row["index"])
        if [row["index"] for row in rows] != list(range(len(texts))):
            raise ValueError("Embedding 返回数量或顺序不正确")
        vectors = [row["embedding"] for row in rows]
        for vector in vectors:
            if len(vector) != self.settings.embedding_dim:
                raise ValueError("Embedding 返回维度与 AI_EMBEDDING_DIM 不符")
            if not all(math.isfinite(value) for value in vector) or not any(vector):
                raise ValueError("Embedding 返回非有限数或零向量")
        return vectors


def create_embedding(settings: Settings, client: httpx.AsyncClient) -> EmbeddingProvider:
    """仅完全未配置远程向量时启用开发哈希提供方。"""
    configured = (
        settings.embedding_base_url,
        settings.embedding_api_key.get_secret_value(),
        settings.embedding_model,
    )
    if any(configured):
        if not all(configured):
            raise ValueError("请同时配置 AI_EMBEDDING_BASE_URL、API_KEY 和 MODEL")
        return OpenAIEmbedding(settings, client)
    return HashEmbedding(settings.embedding_dim)
