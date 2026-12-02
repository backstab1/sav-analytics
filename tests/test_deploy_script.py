import os
import shutil
import subprocess
from pathlib import Path

import pytest

NEW = "example.test/sav:new"
OLD = "example.test/sav:old"
DEPLOY_SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "deploy.sh"
SHELL = shutil.which("sh")

pytestmark = pytest.mark.skipif(SHELL is None, reason="deploy.sh requires a POSIX shell")


@pytest.mark.parametrize(
    ("failure", "exit_code"),
    [("", 0), ("switch", 1), ("worker", 1), ("rollback", 1), ("migration", 1)],
)
def test_deploy_commits_only_ready_image(tmp_path: Path, failure: str, exit_code: int) -> None:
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
        "FAILURE": failure,
    }
    shell_script = """date() {
    counter=$(cat clock 2>/dev/null || echo 0)
    printf '%s\\n' "$((counter + 120))" > clock
    echo "$counter"
}
. "$0"
"""
    result = subprocess.run(
        [SHELL or "sh", "-c", shell_script, script.as_posix(), NEW],
        capture_output=True, encoding="utf-8", env=env, check=False, timeout=15,
    )
    assert result.returncode == exit_code, result.stdout + result.stderr
    calls = (tmp_path / "calls").read_text(encoding="utf-8")
    assert f"{NEW}|compose run --rm migrate" in calls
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
