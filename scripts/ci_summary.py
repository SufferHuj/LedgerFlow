import argparse
import csv
import json
import os
import pathlib
import xml.etree.ElementTree as ET

ENV_PROPERTIES = """\
Service=LedgerFlow FastAPI (Async)
Database=PostgreSQL 16 (Alembic + asyncpg + SQLAlchemy 2.0)
Python=3.13
HTTP_Client=httpx.AsyncClient + respx
Contract_And_Load=Schemathesis (OpenAPI 3.1) + Locust
"""


def _read_coverage(path: pathlib.Path) -> str:
    if not path.exists():
        return "n/a"
    rate = float(ET.parse(path).getroot().attrib.get("line-rate", "0.0")) * 100.0
    return f"{rate:.1f}%"


def _read_locust(path: pathlib.Path) -> str:
    if not path.exists():
        return "n/a"
    with path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row.get("Name") == "Aggregated":
                reqs = row.get("Request Count", "0")
                fails = row.get("Failure Count", "0")
                rps = float(row.get("Requests/s", "0") or 0.0)
                p95 = row.get("95%", "n/a")
                return f"{reqs} reqs · {fails} fails · {rps:.1f} RPS · p95={p95} ms"
    return "n/a"


def write_step_summary(
    seed: str,
    junit_path: pathlib.Path,
    coverage_path: pathlib.Path,
    locust_path: pathlib.Path,
) -> None:
    lines = [
        "## LedgerFlow Async QA & Load Summary",
        "",
        f"- **Seed:** `{seed}` (reproduce locally: `pytest --seed={seed}`)",
        "- **Stack:** Python 3.13 · FastAPI · PostgreSQL 16 · Alembic · httpx"
        " · Schemathesis · Locust",
        "",
    ]
    if junit_path.exists():
        root = ET.parse(junit_path).getroot()
        suites = list(root.findall("testsuite")) if root.tag == "testsuites" else [root]
        total = sum(int(s.attrib.get("tests", "0")) for s in suites)
        failures = sum(int(s.attrib.get("failures", "0")) for s in suites)
        errors = sum(int(s.attrib.get("errors", "0")) for s in suites)
        skipped = sum(int(s.attrib.get("skipped", "0")) for s in suites)
        duration = sum(float(s.attrib.get("time", "0")) for s in suites)
        passed = total - failures - errors - skipped
        lines.extend(
            [
                "| Metric | Value |",
                "| :--- | :--- |",
                f"| Total Test Cases | `{total}` |",
                f"| Passed | `{passed}` |",
                f"| Failures / Errors | `{failures + errors}` |",
                f"| Framework Coverage | `{_read_coverage(coverage_path)}` |",
                f"| Locust Load Smoke | `{_read_locust(locust_path)}` |",
                f"| Suite Duration | `{duration:.2f}s` |",
            ]
        )
    else:
        lines.append("_JUnit XML report was not generated._")

    report = "\n".join(lines) + "\n"
    summary_env = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_env:
        with pathlib.Path(summary_env).open("a", encoding="utf-8") as fh:
            fh.write(report)
    else:
        print(report)


def write_allure_metadata(results_dir: pathlib.Path) -> None:
    results_dir.mkdir(parents=True, exist_ok=True)
    (results_dir / "environment.properties").write_text(ENV_PROPERTIES, encoding="utf-8")
    executor = {
        "name": "GitHub Actions",
        "type": "github",
        "buildOrder": int(os.environ["RUN_NUM"]),
        "buildName": f"CI #{os.environ['RUN_NUM']}",
        "buildUrl": os.environ["RUN_URL"],
        "reportUrl": f"{os.environ['PAGES_BASE_URL']}/",
    }
    (results_dir / "executor.json").write_text(json.dumps(executor, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="CI summary and Allure metadata helper.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sum = sub.add_parser("summary")
    p_sum.add_argument("--seed", default=os.environ.get("RUN_SEED", "unknown"))
    p_sum.add_argument("--junit", type=pathlib.Path, default=pathlib.Path("junit-integration.xml"))
    p_sum.add_argument("--coverage", type=pathlib.Path, default=pathlib.Path("coverage.xml"))
    p_sum.add_argument("--locust", type=pathlib.Path, default=pathlib.Path("locust-ci_stats.csv"))

    p_meta = sub.add_parser("allure-meta")
    p_meta.add_argument("results_dir", type=pathlib.Path)

    args = parser.parse_args()
    if args.cmd == "summary":
        write_step_summary(args.seed, args.junit, args.coverage, args.locust)
    else:
        write_allure_metadata(args.results_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
