from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from simlab.harness import SimulationEnvironment
from simlab.scenarios import Scenario, get_scenarios


REPORTS_DIR = Path("simlab") / "reports"


def main(argv: list[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    scenarios = get_scenarios(args)
    if not scenarios:
        print("No matching scenarios.")
        return 1

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    run_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    summary: list[dict[str, Any]] = []

    for scenario in scenarios:
        env = SimulationEnvironment(session_label=f"{run_stamp}_{scenario.name}")
        report, ok = _run_scenario(env, scenario)
        report_path = REPORTS_DIR / f"{run_stamp}_{scenario.name}.json"
        report_path.write_text(json.dumps(report, indent=2, default=_json_default), encoding="utf-8")
        summary.append(
            {
                "scenario": scenario.name,
                "passed": ok,
                "assertions": report.get("assertion_summary", {}),
                "report_path": str(report_path),
            }
        )
        _print_scenario_summary(report, ok, report_path)

    latest_summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scenarios": summary,
        "passed": sum(1 for row in summary if row.get("passed")),
        "failed": sum(1 for row in summary if not row.get("passed")),
    }
    latest_path = REPORTS_DIR / "latest_summary.json"
    latest_path.write_text(json.dumps(latest_summary, indent=2, default=_json_default), encoding="utf-8")
    print(f"\nSummary written to {latest_path}")
    return 0 if latest_summary["failed"] == 0 else 2


def _run_scenario(env: SimulationEnvironment, scenario: Scenario) -> tuple[dict[str, Any], bool]:
    ok = True
    try:
        scenario.run(env)
    except Exception as exc:
        ok = False
        env.record_step("scenario_exception", False, str(exc))
    report = env.collect_report(scenario.name, scenario.description)
    report["passed"] = ok and report.get("assertion_summary", {}).get("failed", 0) == 0
    return report, bool(report["passed"])


def _print_scenario_summary(report: dict[str, Any], ok: bool, report_path: Path) -> None:
    assertion_summary = dict(report.get("assertion_summary") or {})
    agreements = list(report.get("agreements") or [])
    agentic = dict(report.get("agentic_assessment") or {})
    state_summary = ", ".join(str(row.get("state") or "") for row in agreements) or "no agreements"
    verdict = "PASS" if ok else "FAIL"
    print(f"\n[{verdict}] {report.get('scenario')}")
    print(f"  Assertions: {assertion_summary.get('passed', 0)}/{assertion_summary.get('total', 0)}")
    print(f"  Agreement states: {state_summary}")
    print(
        "  Agentic: "
        f"{str(agentic.get('level') or '').upper()} "
        f"(manual={agentic.get('manual_interventions', 0)}, "
        f"production_like_ratio={agentic.get('production_like_ratio', 0)})"
    )
    if not ok:
        failures = [row for row in list(report.get("assertions") or []) if not row.get("passed")]
        if failures:
            print(f"  First failure: {failures[0].get('name')}: {failures[0].get('detail')}")
        else:
            steps = list(report.get("steps") or [])
            if steps:
                print(f"  Last step: {steps[-1].get('action')}: {steps[-1].get('detail')}")
    print(f"  Report: {report_path}")


def _json_default(value: Any) -> Any:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "__dict__"):
        return dict(value.__dict__)
    return str(value)


if __name__ == "__main__":
    raise SystemExit(main())
