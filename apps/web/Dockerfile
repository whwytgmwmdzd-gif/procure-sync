# 构建阶段：安装依赖并打包前端静态产物
FROM node:22-alpine AS build

RUN corepack enable
RUN corepack prepare pnpm@11.27.1 --activate
WORKDIR /app

COPY package.json pnpm-workspace.yaml .npmrc ./
COPY pnpm-lock.yaml ./
COPY apps/web/package.json apps/web/package.json
COPY packages/shared/package.json packages/shared/package.json

RUN pnpm install --frozen-lockfile --filter web...

COPY . .
ARG VITE_AI_BASE_URL=/
ENV VITE_AI_BASE_URL=$VITE_AI_BASE_URL
RUN pnpm --filter web build

# 运行阶段：Nginx 托管静态产物并反向代理 /api
FROM nginx:1.27-alpine

COPY apps/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/apps/web/dist /usr/share/nginx/html

EXPOSE 80
