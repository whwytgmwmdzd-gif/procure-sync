CREATE TABLE "login_sessions" (
    "token_hash" TEXT PRIMARY KEY,
    "user_id" UUID NOT NULL REFERENCES "users"("id") ON DELETE CASCADE,
    "expires_at" TIMESTAMP(3) NOT NULL
);
CREATE INDEX "login_sessions_expires_at_idx" ON "login_sessions"("expires_at");
