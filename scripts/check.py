"""Run reproducible local checks; keep commands, logs and exit codes per run."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import subprocess
import sys
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {
    "lint": ["lint"],
    "types": ["types"],
    "tests": ["tests"],
    "browser": ["browser"],
    "full": ["lint", "types", "tests"],
    "all": ["lint", "types", "tests", "browser"],
}


def git_output(*args: str) -> str:
    result = subprocess.run(
        ["git", "-c", f"safe.directory={ROOT.as_posix()}", *args],
        cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace", check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    return result.stdout.rstrip("\n")


def source_manifest() -> dict[str, str]:
    """Fingerprint tracked and new files, respecting Git's ignored data/secrets."""
    names = git_output("ls-files", "--cached", "--others", "--exclude-standard", "-z")
    return {
        name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
        for name in sorted(set(names.split("\0")))
        if name and (ROOT / name).is_file()
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=PROFILES, default="full")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--browser-channel", help="For example: msedge")
    args = parser.parse_args()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    output = (args.output_dir or ROOT / "tmp" / "checks" / f"{stamp}-{uuid4().hex[:8]}")
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    summary_path = output / "summary.json"
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    targets = config["tool"]["sav-analytics"]["checks"]["mypy-targets"]
    commands = {
        "lint": ["ruff", "check", "."],
        "types": ["mypy", "--follow-imports=skip", *targets],
        "tests": [
            "pytest", "--cov=sav_analytics", "--cov-report=term-missing",
            f"--cov-report=xml:{output / 'coverage.xml'}",
            f"--junitxml={output / 'junit.xml'}",
            "--basetemp", str(output / "pytest"),
        ],
        "browser": [
            "pytest", "-m", "browser", "--tracing=retain-on-failure",
            "--screenshot=only-on-failure", "--output", str(output / "browser-artifacts"),
            f"--junitxml={output / 'browser-junit.xml'}",
            "--basetemp", str(output / "browser-pytest"),
        ],
    }
    if args.browser_channel:
        commands["browser"] += ["--browser-channel", args.browser_channel]
    report = {
        "started_at": datetime.now(UTC).isoformat(),
        "profile": args.profile,
        "python": sys.version,
        "executable": sys.executable,
        "root": str(ROOT),
        "steps": [],
        "passed": False,
    }

    def save() -> None:
        summary_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    try:
        report["head"] = git_output("rev-parse", "HEAD")
        report["branch"] = git_output("branch", "--show-current")
        report["status_before"] = git_output("status", "--short")
        before = source_manifest()
        (output / "source-manifest.json").write_text(
            json.dumps(before, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        report["dependencies"] = {
            item.metadata["Name"]: item.version
            for item in importlib.metadata.distributions() if item.metadata["Name"]
        }
        print(f"Reports: {output}", flush=True)
        save()
        environment = os.environ.copy()
        environment["PYTHONUTF8"] = "1"
        for name in PROFILES[args.profile]:
            command = [sys.executable, "-m", *commands[name]]
            log_path = output / f"{name}.log"
            start = time.monotonic()
            print(f"[{name}] starting", flush=True)
            with log_path.open("w", encoding="utf-8") as log:
                log.write(json.dumps(command, ensure_ascii=False) + "\n\n")
                log.flush()
                result = subprocess.run(
                    command, cwd=ROOT, env=environment, stdout=log,
                    stderr=subprocess.STDOUT, check=False,
                )
            report["steps"].append({
                "name": name, "command": command, "exit_code": result.returncode,
                "seconds": round(time.monotonic() - start, 2), "log": str(log_path),
            })
            save()
            print(f"[{name}] exit={result.returncode}; {log_path}", flush=True)
        report["status_after"] = git_output("status", "--short")
        report["source_unchanged"] = before == source_manifest()
        report["passed"] = report["source_unchanged"] and all(
            step["exit_code"] == 0 for step in report["steps"]
        )
        report["finished_at"] = datetime.now(UTC).isoformat()
        save()
        print(f"{'PASS' if report['passed'] else 'FAIL'}: {summary_path}", flush=True)
        return 0 if report["passed"] else 1
    except (OSError, RuntimeError, KeyboardInterrupt) as error:
        report["error"] = str(error) or type(error).__name__
        save()
        print(f"FAIL: {report['error']}; {summary_path}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
