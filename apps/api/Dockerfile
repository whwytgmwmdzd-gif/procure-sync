# 构建阶段：安装依赖并编译 NestJS
FROM node:22-alpine AS build

RUN corepack enable
RUN corepack prepare pnpm@11.27.1 --activate
WORKDIR /app

COPY package.json pnpm-workspace.yaml .npmrc ./
COPY pnpm-lock.yaml ./
COPY apps/api/package.json apps/api/package.json
COPY packages/shared/package.json packages/shared/package.json

RUN pnpm install --frozen-lockfile --filter api...

COPY . .
RUN pnpm --filter api build

# 运行阶段：执行数据库迁移后启动 API
FROM node:22-alpine AS runner

WORKDIR /app
ENV NODE_ENV=production

COPY --from=build /app /app

WORKDIR /app/apps/api
EXPOSE 3000

CMD ["sh", "-c", "node_modules/.bin/prisma migrate deploy && node_modules/.bin/prisma db seed && node dist/main.js"]
