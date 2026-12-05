# Сохраняет PostgreSQL 16.16, entrypoint и формат тома официального образа.
FROM postgres:16.16-alpine3.24@sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d

# su-exec передаёт управление процессу postgres в штатном entrypoint.
RUN apk upgrade --no-cache \
    && apk add --no-cache su-exec \
    && ln -sf /sbin/su-exec /usr/local/bin/gosu \
    && test "$(gosu postgres id -u)" = "$(id -u postgres)"
