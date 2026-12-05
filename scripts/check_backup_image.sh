#!/usr/bin/env bash
# Резервирует и восстанавливает тестовую базу и файл внутри собранного образа.
set -euo pipefail

backup_image=$1
postgres_image=$2
app_image=$3
work=$(mktemp -d)
postgres="sav-backup-check-$$"
trap 'docker rm -f "$postgres" >/dev/null 2>&1 || true
    docker network rm "$postgres" >/dev/null 2>&1 || true
    rm -rf "$work"' EXIT
docker network create --internal "$postgres" >/dev/null

source_dir="$work/data/projects/example/sources/abcd"
mkdir -p "$source_dir" "$work/backups"
printf 'ci-only-passphrase\n' > "$work/passphrase"
printf 'synthetic survey\n' > "$source_dir/source.sav"
checksum=$(sha256sum "$source_dir/source.sav")
checksum=${checksum%% *}
docker run --detach --name "$postgres" --network "$postgres" \
    --env POSTGRES_PASSWORD=ci-only-db-password \
    --env POSTGRES_DB=sav "$postgres_image" >/dev/null

for attempt in $(seq 1 30); do
    if docker exec "$postgres" pg_isready -h 127.0.0.1 -U postgres -d sav; then
        break
    fi
    if [[ "$attempt" -eq 30 ]]; then
        docker logs "$postgres" >&2
        exit 1
    fi
    sleep 2
done
docker exec "$postgres" psql -v ON_ERROR_STOP=1 -U postgres -d sav -c \
    "create table projects (id text primary key, document jsonb);
    insert into projects values ('example',
        jsonb_build_object('source', jsonb_build_object(
            'generation', 'abcd', 'dataset_sha256', '$checksum')));"

client=(--rm --network "$postgres"
    --env "PGHOST=$postgres" --env PGUSER=postgres --env PGDATABASE=sav
    --env PGPASSWORD=ci-only-db-password)
docker run "${client[@]}" "$app_image" python -c '
import importlib.util
import psycopg

assert importlib.util.find_spec("psycopg_binary") is None
assert psycopg.pq.__impl__ == "python"
with psycopg.connect() as connection:
    assert connection.execute("select id from projects").fetchone() == ("example",)
'

args=("${client[@]}" --env BACKUP_PASSPHRASE_FILE=/check/passphrase
    --mount "type=bind,source=$work/passphrase,target=/check/passphrase,readonly"
    --mount "type=bind,source=$work/data,target=/data,readonly"
    --mount "type=bind,source=$work/backups,target=/backups")
docker run "${args[@]}" "$backup_image"
shopt -s nullglob
archives=("$work"/backups/sav-backup-*.tar.gpg)
test "${#archives[@]}" = 1
docker run "${args[@]}" --entrypoint /usr/local/bin/restore.sh "$backup_image" \
    "/backups/${archives[0]##*/}"
