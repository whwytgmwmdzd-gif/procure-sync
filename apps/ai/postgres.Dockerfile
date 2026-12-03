# 保留原有 Alpine/PostgreSQL 16 基础，避免已有数据卷跨 libc 改变排序规则。
FROM postgres:16-alpine AS vector-build
ARG PGVECTOR_VERSION=0.8.1
# 网络受限时可在构建命令传入镜像根地址，默认沿用官方软件源。
ARG ALPINE_MIRROR=https://dl-cdn.alpinelinux.org/alpine
RUN sed -i "s|https://dl-cdn.alpinelinux.org/alpine|${ALPINE_MIRROR}|g" /etc/apk/repositories \
    && apk add --no-cache build-base
RUN wget -q -T 60 -O /tmp/vector.tar.gz \
       "https://codeload.github.com/pgvector/pgvector/tar.gz/refs/tags/v${PGVECTOR_VERSION}" \
    && tar xzf /tmp/vector.tar.gz -C /tmp \
    && cd "/tmp/pgvector-${PGVECTOR_VERSION}" \
    && make OPTFLAGS="" with_llvm=no \
    && make install with_llvm=no

FROM postgres:16-alpine
COPY --from=vector-build /usr/local/lib/postgresql/vector.so /usr/local/lib/postgresql/vector.so
COPY --from=vector-build /usr/local/share/postgresql/extension/vector* /usr/local/share/postgresql/extension/
