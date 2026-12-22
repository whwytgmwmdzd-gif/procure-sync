-- 预置常用采购协同岗位角色；仅补充缺失项，不覆盖管理员后续维护的名称和权限
INSERT INTO "roles" ("id", "code", "name", "description", "created_at", "updated_at")
VALUES
    (gen_random_uuid(), 'purchase-approver', '采购审批人', '查看采购全流程并审批采购申请，不处理询价、订单与财务录入', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    (gen_random_uuid(), 'department-head', '部门负责人', '审批采购申请；当前审批池为全公司待审批申请，后续可扩展部门范围', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    (gen_random_uuid(), 'buyer', '采购专员', '维护供应商与物料档案，发起询价、比价选商并创建确认订单', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    (gen_random_uuid(), 'warehouse', '仓库管理员', '办理采购入库并维护库存流水', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    (gen_random_uuid(), 'accountant', '应付会计', '登记和修改未付款发票，查看订单入库与付款情况', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    (gen_random_uuid(), 'cashier', '出纳', '登记、修改和删除付款记录，查看相关订单与发票', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    (gen_random_uuid(), 'finance-auditor', '财务主管 / 审计', '只读查看采购全流程与财务数据，用于复核和审计', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    (gen_random_uuid(), 'master-data', '主数据管理员', '维护供应商、物料档案及物料下拉选项', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
ON CONFLICT ("code") DO NOTHING;

-- 原“采购审批员”实际拥有全部业务权限，更名为“采购主管”以区分纯审批岗位
UPDATE "roles"
SET "name" = '采购主管',
    "description" = '负责采购审批与全流程业务管理，不含系统配置',
    "updated_at" = CURRENT_TIMESTAMP
WHERE "code" = 'approver'
  AND "name" = '采购审批员';

-- 为预置角色写入按钮级权限；支持只读审计、审批、采购、仓储、财务和主数据职责分离
INSERT INTO "role_permissions" ("role_id", "permission")
SELECT r.id, p.permission
FROM (VALUES
    -- 采购审批人：查看全流程并处理采购申请审批
    ('purchase-approver', 'dashboard:view'),
    ('purchase-approver', 'suppliers:view'),
    ('purchase-approver', 'materials:view'),
    ('purchase-approver', 'purchase-requests:view'),
    ('purchase-approver', 'rfqs:view'),
    ('purchase-approver', 'quotations:view'),
    ('purchase-approver', 'approvals:view'),
    ('purchase-approver', 'approvals:approve'),
    ('purchase-approver', 'approvals:reject'),
    ('purchase-approver', 'orders:view'),
    ('purchase-approver', 'inventory:view'),
    ('purchase-approver', 'invoices:view'),
    ('purchase-approver', 'payments:view'),

    -- 部门负责人：仅申请查看与审批，不下达询价、订单和财务操作
    ('department-head', 'dashboard:view'),
    ('department-head', 'suppliers:view'),
    ('department-head', 'materials:view'),
    ('department-head', 'purchase-requests:view'),
    ('department-head', 'approvals:view'),
    ('department-head', 'approvals:approve'),
    ('department-head', 'approvals:reject'),

    -- 采购专员：维护供应商和物料、询价比价、创建确认订单，不处理入库与财务
    ('buyer', 'dashboard:view'),
    ('buyer', 'suppliers:view'),
    ('buyer', 'suppliers:create'),
    ('buyer', 'suppliers:edit'),
    ('buyer', 'materials:view'),
    ('buyer', 'materials:create'),
    ('buyer', 'materials:edit'),
    ('buyer', 'purchase-requests:view'),
    ('buyer', 'rfqs:view'),
    ('buyer', 'rfqs:create'),
    ('buyer', 'rfqs:edit'),
    ('buyer', 'rfqs:delete'),
    ('buyer', 'rfqs:send'),
    ('buyer', 'rfqs:close'),
    ('buyer', 'quotations:view'),
    ('buyer', 'quotations:create'),
    ('buyer', 'quotations:edit'),
    ('buyer', 'quotations:delete'),
    ('buyer', 'quotations:select'),
    ('buyer', 'quotations:reject'),
    ('buyer', 'orders:view'),
    ('buyer', 'orders:create'),
    ('buyer', 'orders:edit'),
    ('buyer', 'orders:delete'),
    ('buyer', 'orders:confirm'),
    ('buyer', 'inventory:view'),
    ('buyer', 'invoices:view'),
    ('buyer', 'payments:view'),

    -- 仓库管理员：查看订单与物料、办理入库、登记和修改库存流水
    ('warehouse', 'dashboard:view'),
    ('warehouse', 'suppliers:view'),
    ('warehouse', 'materials:view'),
    ('warehouse', 'orders:view'),
    ('warehouse', 'orders:receive'),
    ('warehouse', 'inventory:view'),
    ('warehouse', 'inventory:create'),
    ('warehouse', 'inventory:edit'),

    -- 应付会计：查看订单入库与付款，登记和修改未付款发票
    ('accountant', 'dashboard:view'),
    ('accountant', 'suppliers:view'),
    ('accountant', 'orders:view'),
    ('accountant', 'inventory:view'),
    ('accountant', 'invoices:view'),
    ('accountant', 'invoices:create'),
    ('accountant', 'invoices:edit'),
    ('accountant', 'invoices:delete'),
    ('accountant', 'payments:view'),

    -- 出纳：查看订单和发票，登记、修改和删除付款
    ('cashier', 'dashboard:view'),
    ('cashier', 'orders:view'),
    ('cashier', 'invoices:view'),
    ('cashier', 'payments:view'),
    ('cashier', 'payments:create'),
    ('cashier', 'payments:edit'),
    ('cashier', 'payments:delete'),

    -- 财务主管 / 审计：全流程只读，不能改动业务单据
    ('finance-auditor', 'dashboard:view'),
    ('finance-auditor', 'suppliers:view'),
    ('finance-auditor', 'materials:view'),
    ('finance-auditor', 'purchase-requests:view'),
    ('finance-auditor', 'rfqs:view'),
    ('finance-auditor', 'quotations:view'),
    ('finance-auditor', 'approvals:view'),
    ('finance-auditor', 'orders:view'),
    ('finance-auditor', 'inventory:view'),
    ('finance-auditor', 'invoices:view'),
    ('finance-auditor', 'payments:view'),

    -- 主数据管理员：维护供应商、物料与物料下拉选项，不操作采购单据
    ('master-data', 'dashboard:view'),
    ('master-data', 'suppliers:view'),
    ('master-data', 'suppliers:create'),
    ('master-data', 'suppliers:edit'),
    ('master-data', 'suppliers:delete'),
    ('master-data', 'materials:view'),
    ('master-data', 'materials:create'),
    ('master-data', 'materials:edit'),
    ('master-data', 'materials:delete'),
    ('master-data', 'settings:view'),
    ('master-data', 'settings:edit')
) AS p(role_code, permission)
JOIN "roles" r ON r.code = p.role_code
ON CONFLICT ("role_id", "permission") DO NOTHING;
