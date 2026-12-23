-- 第 3 阶段 B：为业务核心单据补充部门归属并回填历史数据。
-- 所有 DDL 均使用 IF NOT EXISTS，回填只处理空值，可在旧库上重复执行。

-- 规范化用户部门：空白归入未分配部门，保证后续回填有确定目标。
UPDATE "users"
SET "department" = NULLIF(BTRIM("department"), '')
WHERE "department" IS NOT NULL
  AND "department" <> BTRIM("department");

UPDATE "users"
SET "department" = '未分配部门'
WHERE "department" IS NULL OR "department" = '';

ALTER TABLE "users" ALTER COLUMN "department" SET DEFAULT '未分配部门';
ALTER TABLE "users" ALTER COLUMN "department" SET NOT NULL;

CREATE INDEX IF NOT EXISTS "users_department_idx" ON "users"("department");

ALTER TABLE "suppliers" ADD COLUMN IF NOT EXISTS "department" TEXT;
ALTER TABLE "purchase_requests" ADD COLUMN IF NOT EXISTS "department" TEXT;
ALTER TABLE "stock_movements" ADD COLUMN IF NOT EXISTS "department" TEXT;
ALTER TABLE "rfqs" ADD COLUMN IF NOT EXISTS "department" TEXT;
ALTER TABLE "quotations" ADD COLUMN IF NOT EXISTS "department" TEXT;
ALTER TABLE "purchase_orders" ADD COLUMN IF NOT EXISTS "department" TEXT;
ALTER TABLE "purchase_invoices" ADD COLUMN IF NOT EXISTS "department" TEXT;
ALTER TABLE "payments" ADD COLUMN IF NOT EXISTS "department" TEXT;

-- 历史供应商没有创建人字段，按采购主数据归口规则归入采购部。
UPDATE "suppliers"
SET "department" = '采购部'
WHERE NULLIF(BTRIM("department"), '') IS NULL;

-- 采购申请优先继承申请人部门；申请人部门已在上方规范化。
UPDATE "purchase_requests" AS pr
SET "department" = COALESCE(
    NULLIF(BTRIM(u."department"), ''),
    '未分配部门'
)
FROM "users" AS u
WHERE u."id" = pr."applicant_id"
  AND NULLIF(BTRIM(pr."department"), '') IS NULL;

-- 库存流水优先继承操作人部门；采购入库历史流水没有操作人时归入默认部门。
UPDATE "stock_movements" AS sm
SET "department" = COALESCE(
    NULLIF(BTRIM(u."department"), ''),
    '未分配部门'
)
FROM "users" AS u
WHERE u."id" = sm."operator_id"
  AND NULLIF(BTRIM(sm."department"), '') IS NULL;

UPDATE "stock_movements"
SET "department" = '未分配部门'
WHERE NULLIF(BTRIM("department"), '') IS NULL;

-- 询价单继承采购申请部门；无法关联申请时归入默认部门。
UPDATE "rfqs" AS r
SET "department" = COALESCE(
    NULLIF(BTRIM(pr."department"), ''),
    '未分配部门'
)
FROM "purchase_requests" AS pr
WHERE pr."id" = r."request_id"
  AND NULLIF(BTRIM(r."department"), '') IS NULL;

UPDATE "rfqs"
SET "department" = '未分配部门'
WHERE NULLIF(BTRIM("department"), '') IS NULL;

-- 报价继承询价部门；历史孤立数据回退到供应商部门。
UPDATE "quotations" AS q
SET "department" = COALESCE(
    NULLIF(BTRIM(r."department"), ''),
    NULLIF(BTRIM(s."department"), ''),
    '未分配部门'
)
FROM "rfqs" AS r, "suppliers" AS s
WHERE r."id" = q."rfq_id"
  AND s."id" = q."supplier_id"
  AND NULLIF(BTRIM(q."department"), '') IS NULL;

UPDATE "quotations"
SET "department" = '未分配部门'
WHERE NULLIF(BTRIM("department"), '') IS NULL;

-- 订单按申请→询价→供应商优先级继承部门，确保与上游单据保持一致。
UPDATE "purchase_orders" AS o
SET "department" = COALESCE(
    NULLIF(BTRIM((
        SELECT pr."department" FROM "purchase_requests" AS pr
        WHERE pr."id" = o."request_id"
    )), ''),
    NULLIF(BTRIM((
        SELECT r."department" FROM "rfqs" AS r
        WHERE r."id" = o."rfq_id"
    )), ''),
    NULLIF(BTRIM((
        SELECT s."department" FROM "suppliers" AS s
        WHERE s."id" = o."supplier_id"
    )), ''),
    '未分配部门'
)
WHERE NULLIF(BTRIM(o."department"), '') IS NULL;

UPDATE "purchase_orders"
SET "department" = '未分配部门'
WHERE NULLIF(BTRIM("department"), '') IS NULL;

-- 发票与付款沿订单链路继承部门，财务数据不出现无归属行。
UPDATE "purchase_invoices" AS i
SET "department" = COALESCE(
    NULLIF(BTRIM(o."department"), ''),
    '未分配部门'
)
FROM "purchase_orders" AS o
WHERE o."id" = i."order_id"
  AND NULLIF(BTRIM(i."department"), '') IS NULL;

UPDATE "purchase_invoices"
SET "department" = '未分配部门'
WHERE NULLIF(BTRIM("department"), '') IS NULL;

UPDATE "payments" AS p
SET "department" = COALESCE(
    NULLIF(BTRIM(i."department"), ''),
    '未分配部门'
)
FROM "purchase_invoices" AS i
WHERE i."id" = p."invoice_id"
  AND NULLIF(BTRIM(p."department"), '') IS NULL;

UPDATE "payments"
SET "department" = '未分配部门'
WHERE NULLIF(BTRIM("department"), '') IS NULL;

-- 回填完成后收紧非空约束，空值不再成为跨部门可见性漏洞。
ALTER TABLE "suppliers" ALTER COLUMN "department" SET NOT NULL;
ALTER TABLE "stock_movements" ALTER COLUMN "department" SET NOT NULL;
ALTER TABLE "rfqs" ALTER COLUMN "department" SET NOT NULL;
ALTER TABLE "quotations" ALTER COLUMN "department" SET NOT NULL;
ALTER TABLE "purchase_orders" ALTER COLUMN "department" SET NOT NULL;
ALTER TABLE "purchase_invoices" ALTER COLUMN "department" SET NOT NULL;
ALTER TABLE "payments" ALTER COLUMN "department" SET NOT NULL;
ALTER TABLE "purchase_requests" ALTER COLUMN "department" SET NOT NULL;

CREATE INDEX IF NOT EXISTS "suppliers_department_idx" ON "suppliers"("department");
CREATE INDEX IF NOT EXISTS "purchase_requests_department_idx" ON "purchase_requests"("department");
CREATE INDEX IF NOT EXISTS "stock_movements_department_idx" ON "stock_movements"("department");
CREATE INDEX IF NOT EXISTS "rfqs_department_idx" ON "rfqs"("department");
CREATE INDEX IF NOT EXISTS "quotations_department_idx" ON "quotations"("department");
CREATE INDEX IF NOT EXISTS "purchase_orders_department_idx" ON "purchase_orders"("department");
CREATE INDEX IF NOT EXISTS "purchase_invoices_department_idx" ON "purchase_invoices"("department");
CREATE INDEX IF NOT EXISTS "payments_department_idx" ON "payments"("department");

-- 跨部门授权显式授予采购主管、采购审批人、财务审计与采购专员；管理员运行时自动全量放行。
INSERT INTO "role_permissions" ("role_id", "permission")
SELECT r."id", 'data:all-departments'
FROM "roles" AS r
WHERE r."code" IN ('approver', 'purchase-approver', 'finance-auditor', 'buyer')
ON CONFLICT ("role_id", "permission") DO NOTHING;

UPDATE "roles"
SET "description" = '审批本部门采购申请并查看本部门业务数据；跨部门访问需额外授权'
WHERE "code" = 'department-head';
