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
        # 中文没有内置分词，用 pg_trgm 提供词法召回；扩展缺失时降级为纯向量检索。
        try:
            with connection.transaction():
                connection.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
                connection.execute("""
                    CREATE INDEX IF NOT EXISTS chunks_content_trgm_idx
                    ON ai.chunks USING gin (content gin_trgm_ops)
                """)
        except Exception:
            print("警告：pg_trgm 不可用，词法召回将回退为纯向量检索")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.sessions (
                id uuid PRIMARY KEY,
                user_id text NOT NULL DEFAULT '',
                title text NOT NULL DEFAULT '新对话',
                meta jsonb NOT NULL DEFAULT '{}',
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        # 旧库中的会话表没有用户归属和标题，升级时补列并保持历史匿名数据不可见。
        connection.execute("""
            ALTER TABLE ai.sessions
            ADD COLUMN IF NOT EXISTS user_id text NOT NULL DEFAULT ''
        """)
        connection.execute("""
            ALTER TABLE ai.sessions
            ADD COLUMN IF NOT EXISTS title text NOT NULL DEFAULT '新对话'
        """)
        connection.execute("""
            ALTER TABLE ai.sessions
            ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now()
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS sessions_user_updated_idx
            ON ai.sessions (user_id, updated_at DESC)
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
        # 工具回执：来源接口、观测时间与回执号，回答里的业务数字据此可追溯。
        connection.execute("""
            ALTER TABLE ai.tool_traces
            ADD COLUMN IF NOT EXISTS result_ref text NOT NULL DEFAULT ''
        """)
        connection.execute("""
            ALTER TABLE ai.tool_traces
            ADD COLUMN IF NOT EXISTS source_scope text NOT NULL DEFAULT ''
        """)
        connection.execute("""
            ALTER TABLE ai.tool_traces
            ADD COLUMN IF NOT EXISTS observed_at timestamptz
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
                idempotency_key text NOT NULL DEFAULT '',
                created_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        # 旧库升级时补充 LangGraph 恢复所需的 thread_id，不改变已有凭证语义。
        connection.execute("""
            ALTER TABLE ai.confirmations
            ADD COLUMN IF NOT EXISTS thread_id text NOT NULL DEFAULT ''
        """)
        # 旧库补幂等键列；空串表示历史凭证没有幂等语义，确认时按普通写入处理。
        connection.execute("""
            ALTER TABLE ai.confirmations
            ADD COLUMN IF NOT EXISTS idempotency_key text NOT NULL DEFAULT ''
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS confirmations_expires_idx
            ON ai.confirmations (expires_at)
        """)
        # 多轮写操作草稿独立于聊天记忆，确保模型换轮或重启后仍能准确计算缺失项。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.write_drafts (
                id uuid PRIMARY KEY,
                session_id text NOT NULL,
                user_id text NOT NULL,
                operation text NOT NULL,
                status text NOT NULL CHECK (
                    status IN (
                        'collecting', 'pending_confirm', 'confirming',
                        'completed', 'cancelled', 'expired', 'failed'
                    )
                ),
                payload jsonb NOT NULL DEFAULT '{}',
                missing_fields jsonb NOT NULL DEFAULT '[]',
                result jsonb,
                error jsonb,
                expires_at timestamptz NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        # 同一会话同一操作只能有一个活动草稿，避免多轮消息并发创建多个草案。
        connection.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS write_drafts_active_unique
            ON ai.write_drafts (session_id, user_id, operation)
            WHERE status IN ('collecting', 'pending_confirm', 'confirming')
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS write_drafts_expires_idx
            ON ai.write_drafts (expires_at)
        """)
        # 任务实体把一轮对话的消息、工具回执与最终单据串在同一个工单号下。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.tasks (
                id uuid PRIMARY KEY,
                thread_id text NOT NULL DEFAULT '',
                user_id text NOT NULL DEFAULT '',
                title text NOT NULL DEFAULT '',
                status text NOT NULL DEFAULT 'running',
                stop_reason text NOT NULL DEFAULT '',
                result_ref text NOT NULL DEFAULT '',
                prompt_version text NOT NULL DEFAULT '',
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        # 旧库补提示词版本列，便于按版本回放评估与定位答案漂移。
        connection.execute("""
            ALTER TABLE ai.tasks
            ADD COLUMN IF NOT EXISTS prompt_version text NOT NULL DEFAULT ''
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tasks_user_updated_idx
            ON ai.tasks (user_id, updated_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tasks_thread_created_idx
            ON ai.tasks (thread_id, created_at DESC)
        """)
        # 显式偏好只保存白名单设置，不把模型推断出的业务事实写入长期记忆。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.user_preferences (
                user_id text NOT NULL,
                key text NOT NULL,
                value text NOT NULL,
                updated_at timestamptz NOT NULL DEFAULT now(),
                PRIMARY KEY (user_id, key)
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS user_preferences_updated_idx
            ON ai.user_preferences (updated_at DESC)
        """)
        # 审批通知去重状态由 n8n 通知工作流读写，避免每轮重复提醒同一张申请单。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.approval_notifications (
                approval_id text PRIMARY KEY,
                request_no text NOT NULL DEFAULT '',
                notified_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS approval_notifications_notified_idx
            ON ai.approval_notifications (notified_at DESC)
        """)
    print(
        f"AI schema 初始化成功：10 张业务表，embedding=vector({dim})；"
        "LangGraph 检查点表在服务启动时创建"
    )


if __name__ == "__main__":
    initialize()
