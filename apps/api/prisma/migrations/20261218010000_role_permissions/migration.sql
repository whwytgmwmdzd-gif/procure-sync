-- CreateTable
CREATE TABLE "role_permissions" (
    "role_id" UUID NOT NULL,
    "permission" TEXT NOT NULL,

    CONSTRAINT "role_permissions_pkey" PRIMARY KEY ("role_id","permission")
);

-- CreateIndex
CREATE INDEX "role_permissions_permission_idx" ON "role_permissions"("permission");

-- AddForeignKey
ALTER TABLE "role_permissions" ADD CONSTRAINT "role_permissions_role_id_fkey"
    FOREIGN KEY ("role_id") REFERENCES "roles"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- 内置角色仅在首次迁移时创建，后续名称与权限由人员管理页面维护
INSERT INTO "roles" ("id", "code", "name", "description", "created_at", "updated_at")
VALUES
    (gen_random_uuid(), 'admin', '系统管理员', '拥有系统全部管理权限', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    (gen_random_uuid(), 'approver', '采购审批员', '审批采购申请并参与采购流程', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    (gen_random_uuid(), 'user', '普通员工', '提交本人采购申请并查看业务进度', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
ON CONFLICT ("code") DO NOTHING;

-- 管理员角色在服务端始终拥有全部权限，这里同步一份完整映射便于界面展示
INSERT INTO "role_permissions" ("role_id", "permission")
SELECT r.id, p.permission
FROM "roles" r
CROSS JOIN (VALUES
    ('dashboard:view'),
    ('suppliers:view'), ('suppliers:create'), ('suppliers:edit'), ('suppliers:delete'),
    ('materials:view'), ('materials:create'), ('materials:edit'), ('materials:delete'),
    ('purchase-requests:view'), ('purchase-requests:create'), ('purchase-requests:edit'), ('purchase-requests:submit'), ('purchase-requests:delete'),
    ('rfqs:view'), ('rfqs:create'), ('rfqs:edit'), ('rfqs:delete'), ('rfqs:send'), ('rfqs:close'),
    ('quotations:view'), ('quotations:create'), ('quotations:edit'), ('quotations:delete'), ('quotations:select'), ('quotations:reject'),
    ('approvals:view'), ('approvals:approve'), ('approvals:reject'),
    ('orders:view'), ('orders:create'), ('orders:edit'), ('orders:delete'), ('orders:confirm'), ('orders:receive'),
    ('inventory:view'), ('inventory:create'), ('inventory:edit'), ('inventory:delete'),
    ('invoices:view'), ('invoices:create'), ('invoices:edit'), ('invoices:delete'),
    ('payments:view'), ('payments:create'), ('payments:edit'), ('payments:delete'),
    ('users:view'), ('users:create'), ('users:edit'), ('users:delete'),
    ('roles:view'), ('roles:edit'),
    ('settings:view'), ('settings:edit')
) AS p(permission)
WHERE r.code = 'admin'
ON CONFLICT ("role_id", "permission") DO NOTHING;

-- 采购审批员默认保留现有全部采购业务能力，但不进入人员和角色配置
INSERT INTO "role_permissions" ("role_id", "permission")
SELECT r.id, p.permission
FROM "roles" r
CROSS JOIN (VALUES
    ('dashboard:view'),
    ('suppliers:view'), ('suppliers:create'), ('suppliers:edit'), ('suppliers:delete'),
    ('materials:view'), ('materials:create'), ('materials:edit'), ('materials:delete'),
    ('purchase-requests:view'), ('purchase-requests:create'), ('purchase-requests:edit'), ('purchase-requests:submit'), ('purchase-requests:delete'),
    ('rfqs:view'), ('rfqs:create'), ('rfqs:edit'), ('rfqs:delete'), ('rfqs:send'), ('rfqs:close'),
    ('quotations:view'), ('quotations:create'), ('quotations:edit'), ('quotations:delete'), ('quotations:select'), ('quotations:reject'),
    ('approvals:view'), ('approvals:approve'), ('approvals:reject'),
    ('orders:view'), ('orders:create'), ('orders:edit'), ('orders:delete'), ('orders:confirm'), ('orders:receive'),
    ('inventory:view'), ('inventory:create'), ('inventory:edit'), ('inventory:delete'),
    ('invoices:view'), ('invoices:create'), ('invoices:edit'), ('invoices:delete'),
    ('payments:view'), ('payments:create'), ('payments:edit'), ('payments:delete')
) AS p(permission)
WHERE r.code = 'approver'
ON CONFLICT ("role_id", "permission") DO NOTHING;

-- 普通员工默认只能维护本人申请并查看采购进度，管理员可按角色继续勾选按钮权限
INSERT INTO "role_permissions" ("role_id", "permission")
SELECT r.id, p.permission
FROM "roles" r
CROSS JOIN (VALUES
    ('dashboard:view'),
    ('suppliers:view'),
    ('materials:view'),
    ('purchase-requests:view'), ('purchase-requests:create'), ('purchase-requests:edit'), ('purchase-requests:submit'), ('purchase-requests:delete'),
    ('rfqs:view'),
    ('quotations:view'),
    ('orders:view'),
    ('inventory:view'),
    ('invoices:view'),
    ('payments:view')
) AS p(permission)
WHERE r.code = 'user'
ON CONFLICT ("role_id", "permission") DO NOTHING;
