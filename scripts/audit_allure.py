import argparse
import os
import pathlib
import re
import sys

JWT_RE = re.compile(
    r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}(?![A-Za-z0-9_-])"
)
DEFAULT_PATTERNS = ("QaPass!",)


def audit_directory(results_dir: pathlib.Path, extra_literals: list[str]) -> int:
    if not results_dir.exists():
        print(f"Allure directory not found: {results_dir}", file=sys.stderr)
        return 1

    files = [p for p in results_dir.rglob("*") if p.is_file()]
    if not files:
        print(f"No Allure files produced in {results_dir}", file=sys.stderr)
        return 1

    patterns = (*DEFAULT_PATTERNS, *(lit for lit in extra_literals if lit))
    leaks: list[str] = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        if JWT_RE.search(text) or any(pat in text for pat in patterns):
            leaks.append(path.relative_to(results_dir).as_posix())

    if leaks:
        print(f"Detected unmasked secrets in {results_dir}: {leaks}", file=sys.stderr)
        return 1

    print(f"Audited {len(files)} file(s) in {results_dir}: 0 secret leaks.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fail if Allure artifacts contain unmasked secrets."
    )
    parser.add_argument("results_dir", type=pathlib.Path)
    parser.add_argument("--secret-env", action="append", default=[], dest="secret_envs")
    args = parser.parse_args()

    extra_literals: list[str] = []
    for env_name in args.secret_envs:
        value = os.environ.get(env_name)
        if not value:
            print(f"Required secret env var is missing or empty: {env_name}", file=sys.stderr)
            return 1
        extra_literals.append(value)

    return audit_directory(args.results_dir, extra_literals)


if __name__ == "__main__":
    raise SystemExit(main())
