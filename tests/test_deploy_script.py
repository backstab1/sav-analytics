import os
import shutil
import subprocess
from pathlib import Path

import pytest

NEW = "example.test/sav:new"
OLD = "example.test/sav:old"
POSTGRES_NEW = "example.test/sav:postgres-new"
POSTGRES_OLD = "example.test/sav:postgres-old"
POSTGRES_OLD_DIGEST = "a" * 64
DEPLOY_SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "deploy.sh"
SHELL = shutil.which("sh")

pytestmark = pytest.mark.skipif(SHELL is None, reason="deploy.sh requires a POSIX shell")


@pytest.mark.parametrize(
    ("failure", "postgres", "exit_code"),
    [
        ("", False, 0),
        ("switch", False, 1),
        ("worker", False, 1),
        ("rollback", False, 1),
        ("migration", False, 1),
        ("", True, 0),
        ("old-compose", True, 1),
        ("postgres", True, 1),
        ("postgres-rollback", True, 1),
    ],
)
def test_deploy_commits_only_ready_image(
    tmp_path: Path, failure: str, postgres: bool, exit_code: int
) -> None:
    scripts = tmp_path / "deploy"
    scripts.mkdir()
    script = scripts / "deploy.sh"
    shutil.copyfile(DEPLOY_SCRIPT, script)
    current = tmp_path / ".deployed-image"
    previous = tmp_path / ".deployed-previous"
    current.write_text(f"{OLD}\n", encoding="utf-8")
    previous.write_text("example.test/sav:older\n", encoding="utf-8")

    commands = tmp_path / "bin"
    commands.mkdir()
    docker = commands / "docker"
    docker.write_bytes(b"""#!/bin/sh
printf '%s|%s\\n' "${SAV_IMAGE:-}" "$*" >> calls
printf '%s|%s\\n' "${SAV_POSTGRES_IMAGE:-}" "$*" >> postgres-calls
case "$*" in
    'compose ps -q postgres') echo 'postgres-container' ;;
    'inspect --type container --format {{.Config.Image}} postgres-container')
        echo "$POSTGRES_OLD" ;;
    'inspect --type container --format {{.Image}} postgres-container')
        echo "sha256:$POSTGRES_OLD_DIGEST" ;;
    'compose config --images postgres')
        if [ "$FAILURE" = old-compose ]; then
            echo "$POSTGRES_OLD"
        else
            echo "$SAV_POSTGRES_IMAGE"
        fi ;;
    'compose up -d --no-build --pull never --wait --wait-timeout 120 postgres')
        case "$FAILURE:$SAV_POSTGRES_IMAGE" in
            "postgres:$POSTGRES_NEW"|"postgres-rollback:$POSTGRES_NEW"|postgres-rollback:sav-postgres:rollback-*)
                exit 1 ;;
        esac ;;
esac
case "$2 $3 $4 $5" in
    'run --rm migrate ') [ "$FAILURE" != migration ] || exit 1 ;;
    'up -d --no-build --remove-orphans')
        [ "$FAILURE:$SAV_IMAGE" != "switch:$NEW" ] || exit 1
        [ "$FAILURE:$SAV_IMAGE" != "rollback:$OLD" ] || exit 1 ;;
    'exec -T worker sav-analytics-worker')
        case "$FAILURE:$SAV_IMAGE" in "worker:$NEW"|"rollback:$NEW") exit 1 ;; esac ;;
esac
exit 0
""")
    docker.chmod(0o755)
    env = {
        **os.environ,
        "PATH": os.pathsep.join((str(commands), os.environ["PATH"])),
        "NEW": NEW,
        "OLD": OLD,
        "POSTGRES_NEW": POSTGRES_NEW,
        "POSTGRES_OLD": POSTGRES_OLD,
        "POSTGRES_OLD_DIGEST": POSTGRES_OLD_DIGEST,
        "FAILURE": failure,
    }
    env.pop("SAV_POSTGRES_IMAGE", None)
    shell_script = """date() {
    counter=$(cat clock 2>/dev/null || echo 0)
    printf '%s\\n' "$((counter + 120))" > clock
    echo "$counter"
}
. "$0"
"""
    arguments = [NEW, POSTGRES_NEW] if postgres else [NEW]
    result = subprocess.run(
        [SHELL or "sh", "-c", shell_script, script.as_posix(), *arguments],
        capture_output=True, encoding="utf-8", env=env, check=False, timeout=15,
    )
    assert result.returncode == exit_code, result.stdout + result.stderr
    calls = (tmp_path / "calls").read_text(encoding="utf-8")
    postgres_calls = (tmp_path / "postgres-calls").read_text(encoding="utf-8")
    activate_postgres = "compose up -d --no-build --pull never --wait --wait-timeout 120 postgres"
    if failure in {"old-compose", "postgres", "postgres-rollback"}:
        assert "compose run --rm migrate" not in calls
        assert current.read_text(encoding="utf-8") == f"{OLD}\n"
        assert previous.read_text(encoding="utf-8") == "example.test/sav:older\n"
        if failure == "old-compose":
            assert f"pull {POSTGRES_NEW}" not in calls
        else:
            rollback_call = f"sav-postgres:rollback-{POSTGRES_OLD_DIGEST}|{activate_postgres}"
            assert rollback_call in postgres_calls
            if failure == "postgres":
                assert "Восстановлен предыдущий образ PostgreSQL" in result.stderr
            else:
                assert "Предыдущий образ PostgreSQL не прошёл" in result.stderr
        return
    assert f"{NEW}|compose run --rm migrate" in calls
    if postgres:
        assert postgres_calls.index(f"{POSTGRES_NEW}|{activate_postgres}") < postgres_calls.index(
            f"{POSTGRES_NEW}|compose run --rm migrate"
        )
    else:
        assert activate_postgres not in postgres_calls
        assert f"{POSTGRES_OLD}|compose run --rm migrate" in postgres_calls
    if not failure:
        assert current.read_text(encoding="utf-8") == f"{NEW}\n"
        assert previous.read_text(encoding="utf-8") == f"{OLD}\n"
        assert f"{NEW}|compose exec -T worker sav-analytics-worker --check" in calls
        return

    assert current.read_text(encoding="utf-8") == f"{OLD}\n"
    assert previous.read_text(encoding="utf-8") == "example.test/sav:older\n"
    if failure == "migration":
        assert "|compose up" not in calls
    else:
        assert f"{OLD}|compose up -d" in calls
        if failure != "rollback":
            assert f"{OLD}|compose exec -T worker sav-analytics-worker --check" in calls
            assert "Восстановлен предыдущий образ" in result.stderr
        else:
            assert "не прошёл проверку" in result.stderr
