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

        # 文档治理字段全部带兼容默认值：旧库首次升级时既有文档自动成为全员可见的已发布文档。
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'published'
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS review_decision text NOT NULL DEFAULT ''
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS visibility_scope text NOT NULL DEFAULT 'all'
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS visibility_roles text[] NOT NULL DEFAULT '{}'
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS visibility_departments text[] NOT NULL DEFAULT '{}'
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS department text NOT NULL DEFAULT ''
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS effective_from timestamptz
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS expires_at timestamptz
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS current_version_no integer NOT NULL DEFAULT 1
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS created_by text NOT NULL DEFAULT ''
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS updated_by text NOT NULL DEFAULT ''
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS reviewed_by text NOT NULL DEFAULT ''
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS reviewed_at timestamptz
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS published_by text NOT NULL DEFAULT ''
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS published_at timestamptz
        """)
        connection.execute("""
            ALTER TABLE ai.documents
            ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now()
        """)
        # 约束名固定，重复执行时只补缺失项，不覆盖已有文档状态。
        connection.execute("""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'documents_status_check'
                      AND conrelid = 'ai.documents'::regclass
                ) THEN
                    ALTER TABLE ai.documents ADD CONSTRAINT documents_status_check
                    CHECK (
                        status IN ('draft', 'pending_review', 'published', 'expired', 'archived')
                    );
                END IF;
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'documents_review_decision_check'
                      AND conrelid = 'ai.documents'::regclass
                ) THEN
                    ALTER TABLE ai.documents ADD CONSTRAINT documents_review_decision_check
                    CHECK (review_decision IN ('', 'approved', 'rejected'));
                END IF;
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'documents_visibility_scope_check'
                      AND conrelid = 'ai.documents'::regclass
                ) THEN
                    ALTER TABLE ai.documents ADD CONSTRAINT documents_visibility_scope_check
                    CHECK (visibility_scope IN ('all', 'roles', 'departments'));
                END IF;
            END $$;
        """)
        # 兼容旧版本仅写入 meta 的生效日期与部门；逐行转换避免个别非法日期中断整次初始化。
        connection.execute("""
            DO $$
            DECLARE
                item RECORD;
            BEGIN
                FOR item IN
                    SELECT id, meta->>'effective_from' AS raw_value
                    FROM ai.documents
                    WHERE effective_from IS NULL
                      AND (meta->>'effective_from') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
                LOOP
                    BEGIN
                        UPDATE ai.documents
                        SET effective_from = ((item.raw_value)::date)::timestamptz
                        WHERE id = item.id AND effective_from IS NULL;
                    EXCEPTION WHEN others THEN
                        -- 非法日历日期保留在 meta 中，跳过回填但不阻断其他文档。
                        NULL;
                    END;
                END LOOP;
            END $$;
        """)
        connection.execute("""
            UPDATE ai.documents
            SET department = BTRIM(meta->>'department')
            WHERE department = ''
              AND NULLIF(BTRIM(meta->>'department'), '') IS NOT NULL
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS documents_status_updated_idx
            ON ai.documents (status, updated_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS documents_department_idx
            ON ai.documents (department)
        """)
        # 不可变版本快照：正文、切块配置、元数据、审核与发布轨迹均保留在 ai schema。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.document_versions (
                id uuid PRIMARY KEY,
                document_id uuid NOT NULL REFERENCES ai.documents(id) ON DELETE CASCADE,
                version_no integer NOT NULL,
                filename text NOT NULL,
                content_type text NOT NULL,
                content text NOT NULL,
                chunk_size integer NOT NULL,
                overlap integer NOT NULL,
                embedding_provider text NOT NULL,
                meta jsonb NOT NULL DEFAULT '{}',
                action text NOT NULL CHECK (
                    action IN ('create', 'edit', 'publish', 'rollback', 'reindex', 'migration')
                ),
                lifecycle_status text NOT NULL CHECK (
                    lifecycle_status IN (
                        'draft', 'pending_review', 'published', 'expired', 'archived'
                    )
                ),
                source_version_id uuid REFERENCES ai.document_versions(id),
                reviewed_by text NOT NULL DEFAULT '',
                reviewed_at timestamptz,
                published_by text NOT NULL DEFAULT '',
                published_at timestamptz,
                created_by text NOT NULL DEFAULT '',
                audit jsonb NOT NULL DEFAULT '{}',
                reindex_signature text,
                created_at timestamptz NOT NULL DEFAULT now(),
                UNIQUE (document_id, version_no)
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS document_versions_document_idx
            ON ai.document_versions (document_id, version_no DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS document_versions_signature_idx
            ON ai.document_versions (document_id, reindex_signature)
            WHERE reindex_signature IS NOT NULL
        """)
        connection.execute(f"""
            CREATE TABLE IF NOT EXISTS ai.document_version_chunks (
                id uuid PRIMARY KEY,
                version_id uuid NOT NULL
                    REFERENCES ai.document_versions(id) ON DELETE CASCADE,
                chunk_index integer NOT NULL,
                content text NOT NULL,
                embedding public.vector({dim}) NOT NULL,
                meta jsonb NOT NULL DEFAULT '{{}}',
                UNIQUE (version_id, chunk_index)
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS document_version_chunks_version_idx
            ON ai.document_version_chunks (version_id, chunk_index)
        """)
        # 生命周期事件独立于版本内容，记录提交、审核、发布、归档和回滚审计。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.document_events (
                id uuid PRIMARY KEY,
                document_id uuid NOT NULL REFERENCES ai.documents(id) ON DELETE CASCADE,
                version_no integer NOT NULL DEFAULT 1,
                action text NOT NULL,
                from_status text NOT NULL DEFAULT '',
                to_status text NOT NULL DEFAULT '',
                actor_id text NOT NULL DEFAULT '',
                actor_name text NOT NULL DEFAULT '',
                detail jsonb NOT NULL DEFAULT '{}',
                created_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS document_events_document_idx
            ON ai.document_events (document_id, created_at DESC)
        """)
        # 为升级前已有文档补第 1 版快照；旧库没有正文原文，只能按切块拼接后留作审计基线。
        connection.execute("""
            INSERT INTO ai.document_versions
            (id, document_id, version_no, filename, content_type, content,
             chunk_size, overlap, embedding_provider, meta, action,
             lifecycle_status, source_version_id, reviewed_by, reviewed_at,
             published_by, published_at, created_by, audit, reindex_signature)
            SELECT
                gen_random_uuid(),
                d.id,
                1,
                d.filename,
                d.content_type,
                COALESCE(
                    NULLIF(d.meta->>'source_text', ''),
                    (
                        SELECT string_agg(c.content, E'\n\n' ORDER BY c.chunk_index)
                        FROM ai.chunks c
                        WHERE c.document_id = d.id
                    ),
                    d.filename
                ),
                CASE
                    WHEN d.meta->>'chunk_size' ~ '^[0-9]+$'
                    THEN (d.meta->>'chunk_size')::integer
                    ELSE 800
                END,
                CASE
                    WHEN d.meta->>'overlap' ~ '^[0-9]+$'
                    THEN (d.meta->>'overlap')::integer
                    ELSE 120
                END,
                d.embedding_provider,
                d.meta || jsonb_build_object(
                    'department', d.department,
                    'visibility_scope', d.visibility_scope,
                    'visibility_roles', to_jsonb(d.visibility_roles),
                    'visibility_departments', to_jsonb(d.visibility_departments),
                    'effective_from', COALESCE(d.effective_from::text, ''),
                    'expires_at', COALESCE(d.expires_at::text, '')
                ),
                'migration',
                d.status,
                NULL,
                '系统迁移',
                COALESCE(d.published_at, d.created_at),
                '系统迁移',
                COALESCE(d.published_at, d.created_at),
                '系统迁移',
                jsonb_build_object(
                    'migrated', true, 'legacy_meta', d.meta, 'migrated_status', d.status
                ),
                NULL
            FROM ai.documents d
            WHERE NOT EXISTS (
                SELECT 1 FROM ai.document_versions v WHERE v.document_id = d.id
            )
        """)
        connection.execute("""
            INSERT INTO ai.document_version_chunks
            (id, version_id, chunk_index, content, embedding, meta)
            SELECT gen_random_uuid(), v.id, c.chunk_index, c.content, c.embedding, c.meta
            FROM ai.document_versions v
            JOIN ai.chunks c ON c.document_id = v.document_id
            WHERE v.action = 'migration'
              AND NOT EXISTS (
                  SELECT 1 FROM ai.document_version_chunks vc WHERE vc.version_id = v.id
              )
        """)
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
        # 运行标识与既有 trace_id 保持一致；旧记录回填后可按运行聚合工具耗时。
        connection.execute("""
            ALTER TABLE ai.tool_traces
            ADD COLUMN IF NOT EXISTS run_id uuid
        """)
        connection.execute("""
            UPDATE ai.tool_traces
            SET run_id = trace_id
            WHERE run_id IS NULL
        """)
        # 保留可空以兼容滚动升级期间旧代码仍按 trace_id 写入的情况。
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tool_traces_run_idx
            ON ai.tool_traces (run_id, created_at)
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
        # 写操作确认回执：确认人、三态结果与未知结果人工处置全部留痕。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.tool_receipts (
                id uuid PRIMARY KEY,
                run_id text NOT NULL DEFAULT '',
                thread_id text NOT NULL DEFAULT '',
                idempotency_key text NOT NULL,
                tool_name text NOT NULL,
                action text NOT NULL DEFAULT '',
                status text NOT NULL CHECK (
                    status IN (
                        'pending_confirmation', 'succeeded', 'failed',
                        'unknown', 'cancelled', 'expired'
                    )
                ),
                confirmed_by text NOT NULL DEFAULT '',
                confirmed_by_name text NOT NULL DEFAULT '',
                confirmed_role text NOT NULL DEFAULT '',
                confirmed_at timestamptz,
                params jsonb NOT NULL DEFAULT '{}',
                preview jsonb NOT NULL DEFAULT '{}',
                result jsonb,
                error jsonb,
                result_ref text NOT NULL DEFAULT '',
                source_scope text NOT NULL DEFAULT '',
                resolution text NOT NULL DEFAULT '',
                resolved_by text NOT NULL DEFAULT '',
                resolved_by_name text NOT NULL DEFAULT '',
                resolved_at timestamptz,
                resolution_note text NOT NULL DEFAULT '',
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        # 幂等键唯一保证同一确认意图只产生一条回执，并支持确认重放的快速回查。
        connection.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS tool_receipts_idempotency_idx
            ON ai.tool_receipts (idempotency_key)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tool_receipts_created_idx
            ON ai.tool_receipts (created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tool_receipts_status_created_idx
            ON ai.tool_receipts (status, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tool_receipts_user_created_idx
            ON ai.tool_receipts (confirmed_by, created_at DESC)
        """)
        # 全量工具审计独立于确认回执，覆盖读工具、越权拒绝、确认门禁与写入结果。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.tool_audit_logs (
                id uuid PRIMARY KEY,
                user_id text NOT NULL DEFAULT '',
                user_name text NOT NULL DEFAULT '',
                role text NOT NULL DEFAULT '',
                department text NOT NULL DEFAULT '',
                tool_name text NOT NULL DEFAULT '',
                display text NOT NULL DEFAULT '',
                read_write text NOT NULL DEFAULT 'read',
                action text NOT NULL DEFAULT 'tool_call',
                arguments jsonb NOT NULL DEFAULT '{}',
                result_status text NOT NULL DEFAULT '',
                result jsonb NOT NULL DEFAULT '{}',
                error_message text NOT NULL DEFAULT '',
                confirmation_required boolean NOT NULL DEFAULT false,
                confirmation_status text NOT NULL DEFAULT '',
                confirmed_by text NOT NULL DEFAULT '',
                confirmed_by_name text NOT NULL DEFAULT '',
                confirmed_role text NOT NULL DEFAULT '',
                confirmed_department text NOT NULL DEFAULT '',
                confirmed_at timestamptz,
                allowed boolean NOT NULL DEFAULT true,
                deny_reason text NOT NULL DEFAULT '',
                run_id text NOT NULL DEFAULT '',
                trace_id text NOT NULL DEFAULT '',
                thread_id text NOT NULL DEFAULT '',
                receipt_id text NOT NULL DEFAULT '',
                source_scope text NOT NULL DEFAULT '',
                source text NOT NULL DEFAULT 'chat',
                client text NOT NULL DEFAULT '',
                duration_ms integer NOT NULL DEFAULT 0,
                created_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        # 升级旧库：MCP 与网页共用审计表，用 source/client 区分入口和客户端。
        connection.execute("""
            ALTER TABLE ai.tool_audit_logs
            ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'chat'
        """)
        connection.execute("""
            ALTER TABLE ai.tool_audit_logs
            ADD COLUMN IF NOT EXISTS client text NOT NULL DEFAULT ''
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tool_audit_source_created_idx
            ON ai.tool_audit_logs (source, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tool_audit_created_idx
            ON ai.tool_audit_logs (created_at DESC, id DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tool_audit_user_created_idx
            ON ai.tool_audit_logs (user_id, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tool_audit_department_created_idx
            ON ai.tool_audit_logs (department, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tool_audit_tool_created_idx
            ON ai.tool_audit_logs (tool_name, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tool_audit_result_created_idx
            ON ai.tool_audit_logs (result_status, allowed, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS tool_audit_run_idx
            ON ai.tool_audit_logs (run_id, trace_id)
        """)
        # 管理员工具开关只保存显式停用状态，缺省行等价于启用。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.tool_settings (
                tool_name text PRIMARY KEY,
                enabled boolean NOT NULL DEFAULT true,
                updated_by text NOT NULL DEFAULT '',
                updated_at timestamptz NOT NULL DEFAULT now()
            )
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
        # 单次运行统一承载模型、节点与检索时间线；工具调用仍关联 ai.tool_traces。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.runs (
                id uuid PRIMARY KEY,
                user_id text NOT NULL DEFAULT '',
                thread_id text NOT NULL DEFAULT '',
                conversation_id uuid REFERENCES ai.sessions(id) ON DELETE SET NULL,
                title text NOT NULL DEFAULT '',
                status text NOT NULL DEFAULT 'running',
                stop_reason text NOT NULL DEFAULT '',
                error jsonb,
                metadata jsonb NOT NULL DEFAULT '{}',
                duration_ms integer NOT NULL DEFAULT 0,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                finished_at timestamptz
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS runs_created_idx
            ON ai.runs (created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS runs_status_created_idx
            ON ai.runs (status, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS runs_thread_created_idx
            ON ai.runs (thread_id, created_at DESC)
        """)
        # 模型 span 记录提示词版本与 TTFT；节点和检索 span 复用同一时间线结构。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.spans (
                id uuid PRIMARY KEY,
                run_id uuid NOT NULL REFERENCES ai.runs(id) ON DELETE CASCADE,
                span_kind text NOT NULL,
                name text NOT NULL,
                status text NOT NULL DEFAULT 'ok',
                started_at timestamptz NOT NULL DEFAULT now(),
                ended_at timestamptz NOT NULL DEFAULT now(),
                duration_ms integer NOT NULL DEFAULT 0,
                ttft_ms integer,
                input_tokens integer,
                output_tokens integer,
                total_tokens integer,
                model_name text NOT NULL DEFAULT '',
                prompt_version text NOT NULL DEFAULT '',
                attributes jsonb NOT NULL DEFAULT '{}',
                error jsonb,
                created_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS spans_run_started_idx
            ON ai.spans (run_id, started_at)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS spans_kind_name_started_idx
            ON ai.spans (span_kind, name, started_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS spans_started_idx
            ON ai.spans (started_at DESC)
        """)
        # 每个用户对每条助手消息仅保留一条反馈，修改时覆盖原因和评论。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.feedback (
                id uuid PRIMARY KEY,
                user_id text NOT NULL,
                run_id uuid REFERENCES ai.runs(id) ON DELETE SET NULL,
                thread_id text NOT NULL DEFAULT '',
                message_id text NOT NULL,
                rating smallint NOT NULL CHECK (rating IN (-1, 1)),
                reasons text[] NOT NULL DEFAULT '{}',
                comment text NOT NULL DEFAULT '',
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                UNIQUE (user_id, message_id)
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS feedback_run_updated_idx
            ON ai.feedback (run_id, updated_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS feedback_updated_idx
            ON ai.feedback (updated_at DESC)
        """)
        # Bad Case 候选独立于正式评测文件，导出后再人工补全并合入基准集。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.bad_cases (
                id uuid PRIMARY KEY,
                run_id uuid NOT NULL REFERENCES ai.runs(id) ON DELETE CASCADE,
                feedback_id uuid REFERENCES ai.feedback(id) ON DELETE SET NULL,
                target text NOT NULL DEFAULT 'agent' CHECK (target IN ('agent', 'rag')),
                status text NOT NULL DEFAULT 'candidate',
                note text NOT NULL DEFAULT '',
                candidate jsonb NOT NULL DEFAULT '{}',
                created_by text NOT NULL DEFAULT '',
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                UNIQUE (run_id, target)
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS bad_cases_created_idx
            ON ai.bad_cases (created_at DESC)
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
        # A2A 任务保存跨请求可见的状态、消息与产物；JSONB 结构直接对应规范对象。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.a2a_tasks (
                id uuid PRIMARY KEY,
                context_id uuid NOT NULL,
                user_id text NOT NULL DEFAULT '',
                user_name text NOT NULL DEFAULT '',
                role text NOT NULL DEFAULT '',
                department text NOT NULL DEFAULT '',
                skill_id text NOT NULL DEFAULT '',
                state text NOT NULL DEFAULT 'submitted' CHECK (
                    state IN (
                        'submitted', 'working', 'input-required', 'completed',
                        'failed', 'canceled', 'rejected', 'auth-required', 'unknown'
                    )
                ),
                status_message jsonb,
                history jsonb NOT NULL DEFAULT '[]',
                artifacts jsonb NOT NULL DEFAULT '[]',
                metadata jsonb NOT NULL DEFAULT '{}',
                error jsonb,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                finished_at timestamptz
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS a2a_tasks_user_created_idx
            ON ai.a2a_tasks (user_id, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS a2a_tasks_context_created_idx
            ON ai.a2a_tasks (context_id, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS a2a_tasks_state_updated_idx
            ON ai.a2a_tasks (state, updated_at DESC)
        """)
        # 状态与产物事件独立留痕，支持重新订阅时按发生顺序回放，而不仅是看最终快照。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.a2a_task_events (
                id uuid PRIMARY KEY,
                task_id uuid NOT NULL REFERENCES ai.a2a_tasks(id) ON DELETE CASCADE,
                seq bigserial NOT NULL,
                event_kind text NOT NULL CHECK (
                    event_kind IN ('status-update', 'artifact-update')
                ),
                payload jsonb NOT NULL DEFAULT '{}',
                created_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS a2a_task_events_task_seq_idx
            ON ai.a2a_task_events (task_id, seq)
        """)
        # 长期记忆按用户强隔离；正文与向量复用现有 embedding 维度，关闭开关不删除历史。
        connection.execute(f"""
            CREATE TABLE IF NOT EXISTS ai.user_memories (
                id uuid PRIMARY KEY,
                user_id text NOT NULL,
                kind text NOT NULL CHECK (
                    kind IN ('preference', 'supplier_fact', 'profile', 'topic')
                ),
                content text NOT NULL,
                content_hash text NOT NULL,
                embedding public.vector({dim}) NOT NULL,
                embedding_provider text NOT NULL DEFAULT '',
                source text NOT NULL DEFAULT 'manual',
                enabled boolean NOT NULL DEFAULT true,
                thread_id text NOT NULL DEFAULT '',
                run_id text NOT NULL DEFAULT '',
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                UNIQUE (user_id, kind, content_hash)
            )
        """)
        # 旧库补列；历史记忆可能没有向量身份，检索时按提供方过滤而不会跨空间混用。
        connection.execute("""
            ALTER TABLE ai.user_memories
            ADD COLUMN IF NOT EXISTS embedding_provider text NOT NULL DEFAULT ''
        """)
        memory_type = connection.execute("""
            SELECT format_type(atttypid, atttypmod) FROM pg_attribute
            WHERE attrelid = 'ai.user_memories'::regclass AND attname = 'embedding'
        """).fetchone()[0]
        if memory_type != f"vector({dim})":
            raise RuntimeError(
                f"已有长期记忆向量类型为 {memory_type}，与配置 {dim} 不符；"
                "请显式迁移并重嵌入记忆"
            )
        connection.execute("""
            CREATE INDEX IF NOT EXISTS user_memories_user_updated_idx
            ON ai.user_memories (user_id, updated_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS user_memories_user_kind_idx
            ON ai.user_memories (user_id, kind, updated_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS user_memories_embedding_cosine_idx
            ON ai.user_memories USING hnsw (embedding public.vector_cosine_ops)
        """)
        # 开关单独存表；没有记录默认开启，关闭后不注入也不自动写入。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.memory_settings (
                user_id text PRIMARY KEY,
                enabled boolean NOT NULL DEFAULT true,
                updated_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        # 转人工只保存可读摘要与处理轨迹，完整业务上下文仍在 LangGraph 检查点。
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai.handoffs (
                id uuid PRIMARY KEY,
                thread_id text NOT NULL,
                run_id text NOT NULL DEFAULT '',
                conversation_id uuid REFERENCES ai.sessions(id) ON DELETE SET NULL,
                user_id text NOT NULL,
                user_name text NOT NULL DEFAULT '',
                user_role text NOT NULL DEFAULT '',
                department text NOT NULL DEFAULT '',
                reason text NOT NULL DEFAULT 'other' CHECK (
                    reason IN (
                        'user_request', 'complaint', 'unresolved', 'tool_issue', 'other'
                    )
                ),
                summary text NOT NULL DEFAULT '',
                status text NOT NULL DEFAULT 'waiting_human' CHECK (
                    status IN ('waiting_human', 'resumed', 'closed')
                ),
                assigned_id text NOT NULL DEFAULT '',
                assigned_name text NOT NULL DEFAULT '',
                reply text NOT NULL DEFAULT '',
                context jsonb NOT NULL DEFAULT '{}',
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                resumed_at timestamptz,
                closed_at timestamptz
            )
        """)
        connection.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS handoffs_waiting_thread_idx
            ON ai.handoffs (thread_id)
            WHERE status = 'waiting_human'
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS handoffs_status_created_idx
            ON ai.handoffs (status, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS handoffs_user_created_idx
            ON ai.handoffs (user_id, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS handoffs_department_status_idx
            ON ai.handoffs (department, status, created_at DESC)
        """)
    print(
        f"AI schema 初始化成功：25 张业务表，embedding=vector({dim})；"
        "LangGraph 检查点表在服务启动时创建"
    )


if __name__ == "__main__":
    initialize()
