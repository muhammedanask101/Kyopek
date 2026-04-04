# SimLab

`simlab/` is a separate end-to-end simulation lab for this project. It does not replace the app test suite. It exists to exercise the real application flows with local substitutes for infrastructure that would normally depend on paid APIs or deployed services.

It now has two modes:

- scenario mode: deterministic offline E2E runs through `python -m simlab.runner`
- live plug mode: the real app plus real database, with only OpenAI and Meta endpoints replaced by local SimLab services

## What It Tests

- real WhatsApp webhook route handling through [app/routes/whatsapp.py](/C:/Users/LENOVO/Desktop/Whappers/app/routes/whatsapp.py)
- real agent/controller/planner/tool execution inside the app
- real provider workspace decision routes through [app/routes/api_dashboard.py](/C:/Users/LENOVO/Desktop/Whappers/app/routes/api_dashboard.py)
- real public contract and change-order signing routes through [app/routes/contracts.py](/C:/Users/LENOVO/Desktop/Whappers/app/routes/contracts.py)
- real automation services through [app/services/intelligence/automation.py](/C:/Users/LENOVO/Desktop/Whappers/app/services/intelligence/automation.py)

## What Is Simulated

- FastAPI and other missing runtime packages are shimmed just enough to import and run the app modules locally.
- MongoDB is replaced with an in-memory emulator.
- Meta WhatsApp is replaced with a fake provider that accepts production-shaped webhook payloads and records outbound messages.
- LLM calls are replaced with a deterministic fake that returns production-shaped planner and analysis outputs.

In live plug mode the boundary is narrower:

- the real FastAPI app runs unchanged
- the real MongoDB can be used directly
- OpenAI-style chat and transcription endpoints are served by SimLab
- Meta-style inbound and outbound WhatsApp endpoints are served by SimLab
- two CLI terminals let you act as client and service provider against the live stack

## What This Gives You

- end-to-end scenario runs without paid APIs
- conversion and dispute-prevention flow visibility
- report artifacts with transcripts, agreement states, readiness blockers, automation outputs, and agent/LLM traces
- a safe place to replay negotiation and signing behavior before deployment
- Codex-operated mock interfaces for OpenAI-style LLM calls and Meta-style customer/provider interactions

## Run

```powershell
python -m simlab.runner
python -m simlab.runner happy_path_close provider_counter_negotiation
python -m simlab.live_session --session-label manual_demo
python -m simlab.live_system start --session-label live_demo
python -m simlab.client_cli --session-label live_demo
python -m simlab.provider_cli --session-label live_demo
```

Reports are written to `simlab/reports/`.
Interactive session logs are written to `simlab/sessions/<session-label>/`.
Live plug artifacts are written to `simlab/live/<session-label>/`.

## Live Plug Mode

Start the live harness first:

```powershell
python -m simlab.live_system start --session-label live_demo
```

That launches:

- the real app on a local port
- the SimLab mock API on a local port
- local OpenAI-compatible endpoints for chat and audio
- local Meta-compatible endpoints for outbound WhatsApp sends

Then open two terminals:

```powershell
python -m simlab.client_cli --session-label live_demo
python -m simlab.provider_cli --session-label live_demo
```

Use the client terminal to behave like the WhatsApp user:

- `send <message>`
- `tail`
- `llm`
- `links`

Use the provider terminal to behave like the service operator:

- `reviews`
- `clients`
- `conversation <phone>`
- `decision <agreement_id> <approve|counter|reject> [message] [terms_json]`
- `change-order-decision <change_order_id> <approve|counter|reject> [message] [terms_json]`
- `send <message>`
- `tail`

Check or stop the live harness:

```powershell
python -m simlab.live_system status --session-label live_demo
python -m simlab.live_system stop --session-label live_demo
```

## Codex Mock Interfaces

- `simlab/sessions/<session-label>/openai_chat.jsonl`
  - OpenAI-style chat requests and responses emitted by the app.
- `simlab/sessions/<session-label>/openai_planner.jsonl`
  - Planner/tool-calling requests and responses emitted by the app.
- `simlab/sessions/<session-label>/openai_response_plan.json`
  - Optional operator-authored responses. Use keys `chat` and `planner` with arrays of responses.
- `simlab/sessions/<session-label>/customer_whatsapp.jsonl`
  - Customer-side mock WhatsApp feed.
- `simlab/sessions/<session-label>/provider_whatsapp.jsonl`
  - Provider-side WhatsApp notifications.
- `simlab/sessions/<session-label>/provider_workspace.jsonl`
  - Provider workspace decisions and queue-style events.

Live plug mode writes the same style of artifacts under `simlab/live/<session-label>/interfaces/`, plus:

- `runtime.json`
  - app URL, mock URL, credentials, phones, and process IDs for the session
- `app.out` and `app.err`
  - real app logs
- `mock.out` and `mock.err`
  - mock endpoint logs

## Current Scenarios

- `happy_path_close`
- `clarity_block_before_signature`
- `provider_counter_negotiation`
- `automation_followup_for_delayed_client`
- `post_sign_change_order`

## Limits

- The fake LLM is useful for flow testing, not for validating true model quality.
- The fake Meta provider validates message flow, not real delivery constraints, templates, or webhook retries from Meta.
- This lab is production-shaped, not production-identical. Use it to find flow breaks, integration gaps, clarity failures, and operational blind spots before spending on live APIs.
- Live plug mode proves the real app path against mocked external endpoints, but it still cannot prove real OpenAI model behavior or real Meta delivery semantics.
