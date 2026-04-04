from __future__ import annotations

import argparse
import json
import shlex
from pathlib import Path
from typing import Any

from simlab.harness import SimulationEnvironment


HELP_TEXT = """Commands
  help
  exit
  status
  show customer
  show provider
  show agreements
  show llm
  customer <message>
  provider-message <message>
  provider-decision <agreement_id> <approve|counter|reject> [--message "text"] [--terms-json '{"price": 16500}']

Notes
  - customer simulates inbound WhatsApp from the client.
  - provider-message simulates inbound WhatsApp from the service provider.
  - provider-decision simulates the provider acting from the workspace side.
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Interactive SimLab live session for Codex-operated mocks.")
    parser.add_argument("--session-label", default="live_session", help="Directory name under simlab/sessions/")
    parser.add_argument("--strict-llm-mock", action="store_true", help="Require operator-authored LLM responses in openai_response_plan.json.")
    args = parser.parse_args(argv)

    env = SimulationEnvironment(session_label=args.session_label, strict_llm_mock=args.strict_llm_mock)
    print(f"SimLab live session started: {env.session_label}")
    print(f"Session files: {env.interface_store.session_dir}")
    print(HELP_TEXT)

    while True:
        try:
            raw = input("simlab> ").strip()
        except EOFError:
            break
        if not raw:
            continue
        if raw in {"exit", "quit"}:
            break
        if raw == "help":
            print(HELP_TEXT)
            continue
        try:
            _handle_command(env, raw)
        except Exception as exc:
            print(f"ERROR: {exc}")
    return 0


def _handle_command(env: SimulationEnvironment, raw: str) -> None:
    if raw == "status":
        latest = env.latest_agreement_for() or {}
        summary = {
            "latest_agreement_id": latest.get("agreement_id"),
            "latest_state": latest.get("state"),
            "workspace_summary": env.workspace_summary(),
            "session_dir": str(env.interface_store.session_dir),
        }
        print(json.dumps(summary, indent=2, default=str))
        return
    if raw == "show customer":
        _tail_jsonl(env.interface_store.customer_log_path, title="Customer WhatsApp")
        return
    if raw == "show provider":
        _tail_jsonl(env.interface_store.provider_whatsapp_log_path, title="Provider WhatsApp")
        _tail_jsonl(env.interface_store.provider_workspace_log_path, title="Provider Workspace")
        return
    if raw == "show agreements":
        report = env.collect_report("live_session_snapshot", "Interactive snapshot")
        print(json.dumps(report.get("agreements") or [], indent=2, default=str))
        return
    if raw == "show llm":
        _tail_jsonl(env.interface_store.openai_chat_log_path, title="OpenAI Chat Log")
        _tail_jsonl(env.interface_store.openai_planner_log_path, title="OpenAI Planner Log")
        return
    if raw.startswith("customer "):
        env.send_customer_message(raw[len("customer ") :].strip())
        print("customer message delivered into simlab")
        return
    if raw.startswith("provider-message "):
        env.send_provider_message(raw[len("provider-message ") :].strip())
        print("provider whatsapp message delivered into simlab")
        return
    if raw.startswith("provider-decision "):
        _provider_decision(env, raw)
        return
    raise ValueError("Unknown command. Use `help`.")


def _provider_decision(env: SimulationEnvironment, raw: str) -> None:
    parts = shlex.split(raw)
    if len(parts) < 4:
        raise ValueError("provider-decision requires agreement_id and decision.")
    agreement_id = parts[1]
    decision = parts[2]
    message = ""
    terms: dict[str, Any] | None = None
    index = 3
    while index < len(parts):
        token = parts[index]
        if token == "--message" and index + 1 < len(parts):
            message = parts[index + 1]
            index += 2
            continue
        if token == "--terms-json" and index + 1 < len(parts):
            terms = dict(json.loads(parts[index + 1]))
            index += 2
            continue
        index += 1
    result = env.provider_decision(agreement_id, decision=decision, message=message, terms=terms)
    print(json.dumps(result, indent=2, default=str))


def _tail_jsonl(path: Path, *, title: str, limit: int = 12) -> None:
    print(f"== {title} ==")
    if not path.exists():
        print("(empty)")
        return
    rows = path.read_text(encoding="utf-8").splitlines()[-limit:]
    if not rows:
        print("(empty)")
        return
    for row in rows:
        try:
            payload = json.loads(row)
        except Exception:
            print(row)
            continue
        print(json.dumps(payload, ensure_ascii=True))


if __name__ == "__main__":
    raise SystemExit(main())
