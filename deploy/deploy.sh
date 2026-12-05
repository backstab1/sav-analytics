#!/bin/sh
# Развёртывание образа на сервере с автоматическим откатом (P6).
#
#   ./deploy/deploy.sh <образ приложения> [образ PostgreSQL]
#
# 1. Тянет образ и запоминает текущий тег в .deployed-previous.
# 2. Миграции базы — отдельным шагом (см. docs/operations.md, «Миграции и откат»).
# 3. Перезапускает api и worker, проверяет /api/ready и пульс worker.
# 4. При сбое запуска или готовности возвращает прежний тег и проверяет его.
set -eu

IMAGE=${1:?укажите образ с тегом}
POSTGRES_IMAGE=${2:-}
cd "$(dirname "$0")/.."
CURRENT=$(cat .deployed-image 2>/dev/null || true)

ready() {
    SAV_IMAGE=$1 docker compose exec -T api python -c \
        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/ready', timeout=4)" \
        >/dev/null 2>&1 &&
        SAV_IMAGE=$1 docker compose exec -T worker sav-analytics-worker --check >/dev/null 2>&1
}

wait_ready() {
    deadline=$(($(date +%s) + 120))
    until ready "$1"; do
        if [ "$(date +%s)" -ge "$deadline" ]; then
            return 1
        fi
        sleep 5
    done
}

switch_to() {
    SAV_IMAGE=$1 docker compose up -d --no-build --remove-orphans migrate api worker proxy
}

rollback() {
    if [ -z "$CURRENT" ] || [ "$CURRENT" = "$IMAGE" ]; then
        echo "Отдельный предыдущий образ для отката не записан." >&2
    elif switch_to "$CURRENT" && wait_ready "$CURRENT"; then
        echo "Восстановлен предыдущий образ: $CURRENT" >&2
    else
        echo "Откат на $CURRENT не прошёл проверку готовности." >&2
    fi
    exit 1
}

prepare_postgres() {
    container=$(docker compose ps -q postgres)
    if [ -z "$POSTGRES_IMAGE" ]; then
        if [ -n "$container" ] && [ -z "${SAV_POSTGRES_IMAGE:-}" ]; then
            SAV_POSTGRES_IMAGE=$(docker inspect --type container --format '{{.Config.Image}}' "$container")
            export SAV_POSTGRES_IMAGE
        fi
        return
    fi

    previous=
    if [ -n "$container" ]; then
        previous=$(docker inspect --type container --format '{{.Image}}' "$container")
    fi
    export SAV_POSTGRES_IMAGE="$POSTGRES_IMAGE"
    if [ "$(docker compose config --images postgres)" != "$SAV_POSTGRES_IMAGE" ]; then
        echo "Обновите compose.yaml на сервере до версии с SAV_POSTGRES_IMAGE." >&2
        exit 1
    fi
    docker pull "$SAV_POSTGRES_IMAGE"
    if docker compose up -d --no-build --pull never --wait --wait-timeout 120 postgres; then
        return
    fi
    echo "PostgreSQL не стал готов. Миграции приложения не запущены." >&2
    if [ -n "$previous" ]; then
        rollback_image="sav-postgres:rollback-${previous#sha256:}"
        if docker tag "$previous" "$rollback_image" &&
            SAV_POSTGRES_IMAGE=$rollback_image docker compose up -d --no-build --pull never \
                --wait --wait-timeout 120 postgres; then
            echo "Восстановлен предыдущий образ PostgreSQL." >&2
        else
            echo "Предыдущий образ PostgreSQL не прошёл проверку готовности." >&2
        fi
    fi
    exit 1
}

echo "Разворачиваем $IMAGE (сейчас: ${CURRENT:-нет})"
docker pull "$IMAGE"
prepare_postgres
SAV_IMAGE=$IMAGE docker compose run --rm migrate
if ! switch_to "$IMAGE"; then
    echo "Не удалось запустить сервисы нового образа." >&2
    rollback
fi
if ! wait_ready "$IMAGE"; then
    echo "API или исполнитель заданий новой версии не готовы." >&2
    rollback
fi

if [ -n "$CURRENT" ]; then
    printf '%s\n' "$CURRENT" > .deployed-previous
fi
printf '%s\n' "$IMAGE" > .deployed-image
echo "Готово: $IMAGE"
