"""可插拔精排：HTTP 或本地 CrossEncoder，失败时回退原 RRF 顺序。"""

import asyncio
import logging
import math
from pathlib import Path
from typing import Any, Protocol

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)

# 本地模型目录可能来自不同导出工具，按优先级寻找最常见的文件名。
LOCAL_MODEL_FILES = ("model_int8.onnx", "model_quantized.onnx", "model.onnx")
# 已加载的本地模型按路径缓存，避免每个请求都重新初始化 ONNX 会话。
_LOCAL_SESSIONS: dict[str, Any] = {}


class Reranker(Protocol):
    """精排提供方需要实现的最小接口。"""

    # 提供方标识写入日志与评测报告，便于区分模型和协议。
    identity: str

    async def rerank(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        top_k: int,
    ) -> list[dict[str, Any]]:
        """按与查询的相关性重排候选片段并返回前 top_k 条。"""
        ...


class HTTPReranker:
    """调用兼容 TEI 或 SiliconFlow 的 HTTP rerank 接口。"""

    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        """保存服务地址、模型名与共享 HTTP 客户端。"""
        # 地址既可能是服务根路径，也可能已经包含 /rerank。
        self.base_url = settings.rerank_base_url.rstrip("/")
        # 模型名留空时由服务端使用默认重排模型。
        self.model = settings.rerank_model.strip()
        # 密钥保持 SecretStr，仅在请求头发送。
        self.api_key = settings.rerank_api_key.get_secret_value()
        # 客户端生命周期由 FastAPI 应用统一管理。
        self.client = client
        # 标识包含模型名，方便日志定位是哪套精排配置回退。
        self.identity = f"http:{self.model or self.base_url}"

    def _url(self) -> str:
        """补齐 /rerank 路径，兼容 TEI 根地址和 OpenAI 风格 /v1 地址。"""
        return self.base_url if self.base_url.endswith("/rerank") else f"{self.base_url}/rerank"

    def _headers(self) -> dict[str, str]:
        """仅在配置密钥时附加 Bearer，避免本地无鉴权服务被空头拒绝。"""
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    async def rerank(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        top_k: int,
    ) -> list[dict[str, Any]]:
        """先按 SiliconFlow 协议请求，协议不匹配时再用 TEI 字段重试。"""
        documents = [str(item.get("content") or "") for item in candidates]
        payloads = [
            {
                "model": self.model,
                "query": query,
                "documents": documents,
                "top_n": len(documents),
                "return_documents": False,
            },
            {
                "query": query,
                "texts": documents,
                "truncate": True,
                "return_text": False,
            },
        ]
        last_status = 0
        for attempt, payload in enumerate(payloads):
            response = await self.client.post(
                self._url(),
                headers=self._headers(),
                json=payload,
            )
            if response.status_code in {400, 404, 422} and attempt == 0:
                last_status = response.status_code
                continue
            response.raise_for_status()
            return _apply_scores(candidates, response.json(), top_k)
        raise ValueError(f"精排接口不接受请求字段（HTTP {last_status}）")


def _parse_score_rows(data: Any) -> dict[int, float]:
    """兼容 results/data/scores 三种响应结构，返回索引到分值的映射。"""
    rows = None
    if isinstance(data, dict):
        rows = data.get("results") or data.get("data") or data.get("scores")
    elif isinstance(data, list):
        rows = data
    scores: dict[int, float] = {}
    if isinstance(rows, dict):
        # 少数实现返回 {"0": 0.9, "1": 0.2} 直接映射。
        for key, value in rows.items():
            try:
                scores[int(key)] = float(value)
            except (TypeError, ValueError):
                continue
    elif isinstance(rows, list):
        for position, row in enumerate(rows):
            if isinstance(row, dict):
                index = row.get("index", position)
                value = row.get("relevance_score", row.get("score"))
            elif isinstance(row, (list, tuple)) and len(row) >= 2:
                index, value = row[0], row[1]
            else:
                continue
            try:
                scores[int(index)] = float(value)
            except (TypeError, ValueError):
                continue
    # 过滤 NaN/Inf，避免异常分值破坏排序。
    return {
        index: score
        for index, score in scores.items()
        if math.isfinite(score)
    }


def _apply_scores(
    candidates: list[dict[str, Any]],
    payload: Any,
    top_k: int,
) -> list[dict[str, Any]]:
    """按接口分值稳定重排；未返回的候选保持原顺序排在后面。"""
    scores = _parse_score_rows(payload)
    ranked = [
        (scores.get(index, float("-inf")), index)
        for index in range(len(candidates))
    ]
    # 分值相同按粗排顺序，保证结果可复现。
    ranked.sort(key=lambda item: (-item[0], item[1]))
    result = []
    for score, index in ranked[: max(1, top_k)]:
        hit = dict(candidates[index])
        if math.isfinite(score):
            # 仅在内部字段记录精排分，公开响应结构保持不变。
            hit["rerank_score"] = round(score, 6)
        result.append(hit)
    return result


class LocalCrossEncoderReranker:
    """本地 ONNX CrossEncoder，默认面向 bge-reranker-base 的量化导出。"""

    def __init__(self, settings: Settings):
        """保存模型目录与推理参数，模型在首次调用时惰性加载。"""
        # 目录由部署方下载并挂载，仓库不提交模型权重。
        self.model_path = Path(settings.rerank_model_path).expanduser().resolve()
        # 模型标识使用目录名，评测报告可据此复现。
        self.identity = f"local:{self.model_path.name or settings.rerank_model or 'cross-encoder'}"
        # 批大小控制峰值内存，最大长度与训练时的截断策略保持一致。
        self.batch_size = settings.rerank_batch_size
        self.max_length = settings.rerank_max_length

    def _load(self) -> tuple[Any, Any]:
        """加载 tokenizer 与 ONNX 会话；依赖缺失或文件不全时抛出可读错误。"""
        cache_key = str(self.model_path)
        cached = _LOCAL_SESSIONS.get(cache_key)
        if cached is not None:
            return cached
        if not self.model_path.is_dir():
            raise ValueError(f"精排模型目录不存在：{self.model_path}")
        candidates = [
            self.model_path / name
            for name in LOCAL_MODEL_FILES
        ] + [
            self.model_path / "onnx" / name
            for name in LOCAL_MODEL_FILES
        ]
        model_file = next((path for path in candidates if path.is_file()), None)
        if model_file is None:
            raise ValueError("精排目录缺少 model_int8.onnx / model_quantized.onnx / model.onnx")
        try:
            import onnxruntime as ort
            from transformers import AutoTokenizer
        except ImportError as error:
            raise ValueError('本地精排需要安装可选依赖：pip install -e ".[rerank]"') from error
        tokenizer = AutoTokenizer.from_pretrained(str(self.model_path))
        session = ort.InferenceSession(
            str(model_file),
            providers=["CPUExecutionProvider"],
        )
        _LOCAL_SESSIONS[cache_key] = (tokenizer, session)
        logger.info("本地精排模型加载完成：path=%s file=%s", self.model_path, model_file.name)
        return tokenizer, session

    def _rerank_sync(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        top_k: int,
    ) -> list[dict[str, Any]]:
        """在独立线程内批量推理，避免长 CPU 计算阻塞事件循环。"""
        # 先校验模型目录与可选依赖，缺失时交给 rerank_hits 回退，不提前导入 numpy。
        tokenizer, session = self._load()
        import numpy as np

        input_names = {item.name for item in session.get_inputs()}
        scores: list[float] = []
        documents = [str(item.get("content") or "") for item in candidates]
        for start in range(0, len(documents), self.batch_size):
            batch = documents[start : start + self.batch_size]
            encoded = tokenizer(
                [[query, document] for document in batch],
                padding=True,
                truncation=True,
                max_length=self.max_length,
                return_tensors="np",
            )
            inputs = {
                name: np.asarray(value, dtype=np.int64)
                for name, value in encoded.items()
                if name in input_names
            }
            logits = session.run(None, inputs)[0]
            for row in np.asarray(logits).reshape(-1):
                scores.append(float(row))
        ranked = sorted(
            enumerate(scores),
            key=lambda item: (-item[1], item[0]),
        )
        result = []
        for index, score in ranked[: max(1, top_k)]:
            hit = dict(candidates[index])
            hit["rerank_score"] = round(score, 6)
            result.append(hit)
        return result

    async def rerank(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        top_k: int,
    ) -> list[dict[str, Any]]:
        """把同步推理放入线程池，调用方用超时控制最坏延迟。"""
        return await asyncio.to_thread(self._rerank_sync, query, candidates, top_k)


def create_reranker(
    settings: Settings | None,
    client: httpx.AsyncClient | None,
) -> Reranker | None:
    """按配置创建精排器；未开启或配置不完整时返回 None 表示保持原顺序。"""
    if settings is None or not settings.rerank_enabled:
        return None
    if settings.rerank_provider == "http":
        if not settings.rerank_base_url or client is None:
            logger.warning("精排已开启但 HTTP 地址或客户端缺失，保持 RRF 顺序")
            return None
        return HTTPReranker(settings, client)
    if settings.rerank_provider == "local":
        if not settings.rerank_model_path:
            logger.warning("精排已开启但未配置 AI_RERANK_MODEL_PATH，保持 RRF 顺序")
            return None
        return LocalCrossEncoderReranker(settings)
    logger.warning("精排提供方为 none，保持 RRF 顺序")
    return None


async def rerank_hits(
    reranker: Reranker | None,
    query: str,
    hits: list[dict[str, Any]],
    top_k: int,
    timeout_seconds: float,
) -> tuple[list[dict[str, Any]], str]:
    """执行精排并返回 (结果, 回退原因)；失败时回退粗排前 top_k 条。"""
    if reranker is None or not hits:
        return hits[:top_k], ""
    try:
        async with asyncio.timeout(timeout_seconds):
            ranked = await reranker.rerank(query, hits, top_k)
        if not ranked:
            raise ValueError("精排没有返回结果")
        return ranked[:top_k], ""
    except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError, OSError) as error:
        reason = f"{type(error).__name__}: {error}"
        logger.warning(
            "精排失败，回退 RRF 顺序：provider=%s query=%s reason=%s",
            reranker.identity,
            query,
            reason,
        )
        return hits[:top_k], reason
