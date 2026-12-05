# Сохраняет PostgreSQL 16.16, entrypoint и формат тома официального образа.
FROM postgres:16.16-alpine3.24@sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d

# Меняем только команду понижения привилегий в штатном entrypoint.
RUN apk upgrade --no-cache \
    && apk add --no-cache su-exec \
    && rm -f /usr/local/bin/gosu /usr/local/bin/su-exec \
    && sed -i 's|exec gosu postgres|exec /sbin/su-exec postgres|' /usr/local/bin/docker-entrypoint.sh \
    && grep -Fq 'exec /sbin/su-exec postgres ' /usr/local/bin/docker-entrypoint.sh \
    && test "$(/sbin/su-exec postgres id -u)" = "$(id -u postgres)"
