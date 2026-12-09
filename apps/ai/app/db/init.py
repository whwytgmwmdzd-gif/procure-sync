"""通过 python -m app.db.init 幂等初始化，不参与 Prisma 迁移。"""

import psycopg

from app.config import get_settings


def initialize() -> None:
    """事务内创建扩展和 AI 表；维度不匹配时拒绝悄悄改变已有向量。"""
    settings = get_settings()
    dim = settings.embedding_dim
    with psycopg.connect(settings.database_dsn, connect_timeout=10) as connection:
        # 防止多个启动实例同时执行建表操作。
        connection.execute("SELECT pg_advisory_xact_lock(804208001)")
        connection.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
        connection.execute("CREATE SCHEMA IF NOT EXISTS ai")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.documents (
                id uuid PRIMARY KEY,
                filename text NOT NULL,
                content_type text NOT NULL,
                embedding_provider text NOT NULL,
                meta jsonb NOT NULL DEFAULT '{}',
                created_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        connection.execute(f"""
            CREATE TABLE IF NOT EXISTS ai.chunks (
                id uuid PRIMARY KEY,
                document_id uuid NOT NULL REFERENCES ai.documents(id) ON DELETE CASCADE,
                chunk_index integer NOT NULL,
                content text NOT NULL,
                embedding public.vector({dim}) NOT NULL,
                meta jsonb NOT NULL DEFAULT '{{}}',
                UNIQUE (document_id, chunk_index)
            )
        """)
        actual = connection.execute("""
            SELECT format_type(atttypid, atttypmod) FROM pg_attribute
            WHERE attrelid = 'ai.chunks'::regclass AND attname = 'embedding'
        """).fetchone()[0]
        if actual != f"vector({dim})":
            raise RuntimeError(
                f"已有 embedding 类型为 {actual}，与配置 {dim} 不符；请显式迁移重嵌入"
            )
        connection.execute("""
            CREATE INDEX IF NOT EXISTS chunks_embedding_cosine_idx
            ON ai.chunks USING hnsw (embedding public.vector_cosine_ops)
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.sessions (
                id uuid PRIMARY KEY,
                meta jsonb NOT NULL DEFAULT '{}',
                created_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.messages (
                id uuid PRIMARY KEY,
                session_id uuid NOT NULL REFERENCES ai.sessions(id) ON DELETE CASCADE,
                role text NOT NULL CHECK (role IN ('system', 'user', 'assistant', 'tool')),
                content text NOT NULL,
                meta jsonb NOT NULL DEFAULT '{}',
                created_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS messages_session_created_idx
            ON ai.messages (session_id, created_at)
        """)
        # 工具调用日志只落在 AI schema，业务数据仍由 NestJS 管理。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.tool_traces (
                id uuid PRIMARY KEY,
                trace_id uuid NOT NULL,
                tool_name text NOT NULL,
                arguments jsonb NOT NULL DEFAULT '{}',
                status text NOT NULL,
                duration_ms integer NOT NULL DEFAULT 0,
                token_usage integer,
                error jsonb,
                created_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tool_traces_created_idx
            ON ai.tool_traces (created_at DESC)
        """)
        # 确认凭证只存令牌摘要，多实例通过同一张表原子消费，避免进程内状态漂移。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.confirmations (
                token_hash text PRIMARY KEY,
                tool_name text NOT NULL,
                trace_id uuid NOT NULL,
                authorization_hash text NOT NULL,
                payload jsonb NOT NULL,
                preview jsonb NOT NULL DEFAULT '{}',
                expires_at timestamptz NOT NULL,
                thread_id text NOT NULL DEFAULT '',
                created_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        # 旧库升级时补充 LangGraph 恢复所需的 thread_id，不改变已有凭证语义。
        connection.execute("""
            ALTER TABLE ai.confirmations
            ADD COLUMN IF NOT EXISTS thread_id text NOT NULL DEFAULT ''
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS confirmations_expires_idx
            ON ai.confirmations (expires_at)
        """)
    print(
        f"AI schema 初始化成功：6 张业务表，embedding=vector({dim})；"
        "LangGraph 检查点表在服务启动时创建"
    )


if __name__ == "__main__":
    initialize()
