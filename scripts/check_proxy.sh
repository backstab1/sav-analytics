#!/usr/bin/env bash
# Проверяет реальный Caddyfile на синтетических запросах с недоступным API.
set -euo pipefail

container=$(docker run --detach --publish 127.0.0.1::8080 \
    --add-host api:127.0.0.1 \
    --env SAV_DOMAIN=http://:8080 --env SAV_MAX_UPLOAD=264MB \
    --mount "type=bind,source=$PWD/deploy/Caddyfile,target=/etc/caddy/Caddyfile,readonly" \
    "$1")
cleanup() {
    if [[ "$1" != 0 ]]; then
        docker logs "$container" >&2 || true
    fi
    docker rm --force "$container" >/dev/null || true
}
trap 'cleanup "$?"' EXIT
port=$(docker port "$container" 8080/tcp)
origin="http://$port"

curl --silent --show-error --retry 20 --retry-all-errors --retry-delay 1 \
    --max-time 3 --output /dev/null "$origin/api/ready"
for path in /api/ready /metrics /api/auth/setup; do
    status=$(curl --silent --show-error --max-time 3 --output /dev/null \
        --write-out '%{http_code}' "$origin$path")
    test "$status" = 404
done

status=$(curl --silent --show-error --max-time 3 --output /dev/null \
    --write-out '%{http_code}' --header 'X-CI-Test: proxy-header-marker' \
    "$origin/api/projects?example=proxy-query-marker")
# Caddy отвечает 503, когда проверка здоровья уже исключила upstream.
case "$status" in
    502|503) ;;
    *) printf 'Unexpected proxy status: %s\n' "$status" >&2; exit 1 ;;
esac

docker stop "$container" >/dev/null
docker logs "$container" 2>&1 | jq -se --argjson status "$status" '
    any(.[]; .logger == "http.log.error" and .status == $status)
    and any(.[]; .logger == "http.log.access" and .status == $status)
    and all(.[]; .request.uri == null and .request.headers == null
        and .resp_headers == null
        and (tostring | test("proxy-header-marker|proxy-query-marker") | not))
'
