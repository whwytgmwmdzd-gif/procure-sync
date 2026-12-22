"""用户显式偏好：只保存回答风格等白名单设置，不推断或保存业务事实。"""

from datetime import UTC, datetime
from typing import Any

from psycopg_pool import AsyncConnectionPool

# 白名单键与允许值；未知键直接拒绝，避免把自由文本做成隐蔽记忆。
PREFERENCE_VALUES: dict[str, set[str]] = {
    "response_style": {"concise", "detailed"},
    "use_markdown": {"true", "false"},
}


def normalize_preferences(values: dict[str, Any]) -> dict[str, str]:
    """校验偏好键和值；空字符串表示删除该偏好。"""
    normalized: dict[str, str] = {}
    for key, raw in values.items():
        if key not in PREFERENCE_VALUES:
            raise ValueError(f"不支持的偏好项：{key}")
        value = str(raw).strip().lower()
        if not value:
            normalized[key] = ""
            continue
        if value not in PREFERENCE_VALUES[key]:
            allowed = "、".join(sorted(PREFERENCE_VALUES[key]))
            raise ValueError(f"偏好项 {key} 只能取：{allowed}")
        normalized[key] = value
    return normalized


def _public(values: dict[str, str]) -> dict[str, Any]:
    """把字符串偏好转换为前端易用的布尔或稳定枚举值。"""
    style = values.get("response_style")
    markdown = values.get("use_markdown")
    return {
        "response_style": style if style in {"concise", "detailed"} else None,
        "use_markdown": None if markdown is None else markdown == "true",
    }


class PreferenceStore:
    """偏好仓储按 user_id 隔离，只访问 ai.user_preferences。"""

    def __init__(self, pool: AsyncConnectionPool):
        """复用应用连接池，避免每次读写偏好重新连接数据库。"""
        self.pool = pool

    async def get(self, user_id: str) -> dict[str, Any]:
        """读取当前用户的显式偏好；没有记录时返回空设置。"""
        owner = user_id.strip()
        if not owner:
            return _public({})
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT key, value
                FROM ai.user_preferences
                WHERE user_id = %s
                """,
                (owner,),
            )
            rows = await cursor.fetchall()
        values = {str(row["key"]): str(row["value"]) for row in rows}
        return _public(values)

    async def put(self, user_id: str, values: dict[str, Any]) -> dict[str, Any]:
        """合并写入白名单偏好，空值删除；返回合并后的完整设置。"""
        owner = user_id.strip()
        if not owner:
            raise ValueError("偏好必须绑定登录用户")
        normalized = normalize_preferences(values)
        async with self.pool.connection() as connection:
            async with connection.transaction():
                for key, value in normalized.items():
                    if not value:
                        await connection.execute(
                            """
                            DELETE FROM ai.user_preferences
                            WHERE user_id = %s AND key = %s
                            """,
                            (owner, key),
                        )
                        continue
                    await connection.execute(
                        """
                        INSERT INTO ai.user_preferences (user_id, key, value, updated_at)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (user_id, key) DO UPDATE
                        SET value = EXCLUDED.value,
                            updated_at = EXCLUDED.updated_at
                        """,
                        (owner, key, value, datetime.now(UTC)),
                    )
        return await self.get(owner)
