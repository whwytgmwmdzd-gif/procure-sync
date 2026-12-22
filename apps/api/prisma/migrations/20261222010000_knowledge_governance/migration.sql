-- 为知识库部门级可见范围补充用户归属部门；列可为空，不影响历史账号。
ALTER TABLE "users" ADD COLUMN IF NOT EXISTS "department" TEXT;

-- 预置知识库管理员角色；仅补充缺失项，不覆盖管理员后续维护的权限。
INSERT INTO "roles" ("id", "code", "name", "description", "created_at", "updated_at")
VALUES (
    gen_random_uuid(),
    'knowledge-admin',
    '知识库管理员',
    '维护知识库文档、审核发布、版本回滚与重建索引',
    CURRENT_TIMESTAMP,
    CURRENT_TIMESTAMP
)
ON CONFLICT ("code") DO NOTHING;

INSERT INTO "role_permissions" ("role_id", "permission")
SELECT r.id, p.permission
FROM (VALUES
    ('knowledge-admin', 'knowledge:view'),
    ('knowledge-admin', 'knowledge:manage')
) AS p(role_code, permission)
JOIN "roles" r ON r.code = p.role_code
ON CONFLICT ("role_id", "permission") DO NOTHING;
