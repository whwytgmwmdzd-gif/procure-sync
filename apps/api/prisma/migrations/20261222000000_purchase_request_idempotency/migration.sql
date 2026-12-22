-- 采购申请幂等键：同一次建单意图在重试时复用同一值，业务侧据此返回原单据
ALTER TABLE "purchase_requests" ADD COLUMN IF NOT EXISTS "idempotency_key" TEXT;

-- CreateIndex
CREATE UNIQUE INDEX IF NOT EXISTS "purchase_requests_idempotency_key_key"
    ON "purchase_requests"("idempotency_key");
