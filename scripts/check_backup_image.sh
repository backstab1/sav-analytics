#!/usr/bin/env bash
# Проверяет запуск, существующий том PostgreSQL и восстановление из копии.
set -euo pipefail

backup_image=$1
postgres_image=$2
app_image=$3
previous_postgres_image=$4
work=$(mktemp -d)
postgres="sav-backup-check-$$"
trap 'docker rm -f "$postgres" >/dev/null 2>&1 || true
    docker network rm "$postgres" >/dev/null 2>&1 || true
    docker volume rm "$postgres-fresh" "$postgres-existing" >/dev/null 2>&1 || true
    rm -rf "$work"' EXIT
docker network create --internal "$postgres" >/dev/null

start_database() {
    local attempt
    docker run --detach --name "$postgres" --network "$postgres" \
        --mount "type=volume,source=$2,target=/var/lib/postgresql/data" \
        --env POSTGRES_PASSWORD=ci-only-db-password \
        --env POSTGRES_DB=sav "$1" >/dev/null
    for ((attempt = 0; attempt < 30; attempt++)); do
        if docker exec "$postgres" pg_isready -h 127.0.0.1 -U postgres -d sav; then
            test "$(docker exec "$postgres" awk '$1 == "Uid:" {print $2}' /proc/1/status)" \
                = "$(docker exec "$postgres" id -u postgres)"
            return
        fi
        sleep 2
    done
    docker logs "$postgres" >&2
    return 1
}

stop_database() {
    docker stop "$postgres" >/dev/null
    docker rm "$postgres" >/dev/null
}

start_database "$postgres_image" "$postgres-fresh"
stop_database

source_dir="$work/data/projects/example/sources/abcd"
mkdir -p "$source_dir" "$work/backups"
printf 'ci-only-passphrase\n' > "$work/passphrase"
printf 'synthetic survey\n' > "$source_dir/source.sav"
checksum=$(sha256sum "$source_dir/source.sav")
checksum=${checksum%% *}
start_database "$previous_postgres_image" "$postgres-existing"

docker exec -i "$postgres" psql -v ON_ERROR_STOP=1 -v "checksum=$checksum" -U postgres -d sav <<'SQL'
create role sav_migrate;
create role sav_runtime login password 'ci-only-runtime-password';
alter schema public owner to sav_migrate;
revoke create on schema public from public;
set role sav_migrate;
create table projects (id text primary key, document jsonb);
create table alembic_version (version_num text);
insert into projects values ('example', jsonb_build_object(
    'source', jsonb_build_object('generation', 'abcd', 'dataset_sha256', :'checksum')));
insert into alembic_version values ('ci-fixture');
grant usage on schema public to sav_runtime;
grant select, insert, update, delete on projects to sav_runtime;
grant select on alembic_version to sav_runtime;
SQL
stop_database
start_database "$postgres_image" "$postgres-existing"

client=(--rm --network "$postgres" --env "PGHOST=$postgres" --env PGDATABASE=sav)
docker run "${client[@]}" --env PGUSER=sav_runtime --env PGPASSWORD=ci-only-runtime-password \
    "$app_image" python -c '
import importlib.util
import psycopg

assert importlib.util.find_spec("psycopg_binary") is None
assert psycopg.pq.__impl__ == "python"
with psycopg.connect() as connection:
    assert connection.execute("select id from projects").fetchone() == ("example",)
    assert connection.execute("select version_num from alembic_version").fetchone() == ("ci-fixture",)
    permissions = connection.execute(
        "select has_schema_privilege(%s, %s), has_table_privilege(%s, %s)",
        ("public", "CREATE", "alembic_version", "UPDATE"),
    ).fetchone()
    assert permissions == (False, False)
    assert 160000 <= connection.info.server_version < 170000
'

args=("${client[@]}" --env PGUSER=postgres --env PGPASSWORD=ci-only-db-password
    --env BACKUP_PASSPHRASE_FILE=/check/passphrase
    --mount "type=bind,source=$work/passphrase,target=/check/passphrase,readonly"
    --mount "type=bind,source=$work/data,target=/data,readonly"
    --mount "type=bind,source=$work/backups,target=/backups")
docker run "${args[@]}" "$backup_image"
shopt -s nullglob
archives=("$work"/backups/sav-backup-*.tar.gpg)
test "${#archives[@]}" = 1
docker run "${args[@]}" --entrypoint /usr/local/bin/restore.sh "$backup_image" \
    "/backups/${archives[0]##*/}"
