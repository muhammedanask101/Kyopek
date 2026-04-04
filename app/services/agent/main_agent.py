from __future__ import annotations

import asyncio
from typing import Any, Dict, List

from app.services.agent.localization import contact_reply_prompt
from app.services.agent.planner import choose_next_action
from app.services.agent.policy import analyze_message, build_strategy, select_cost_tier
from app.services.agent.responder import compose_agent_reply
from app.services.agent.reflection import reflect_step, summarize_run
from app.services.agent.tools import execute_tool, is_useful_tool_observation
from app.services.agent.types import AgentRunResult, PlannerDecision, ToolObservation
from app.services.agent.validator import validate_action
from app.services.agent.memory import update_goal_tracking


MAX_STEPS = 6
INTERNAL_TOOLS = {"inspect_customer_context", "inspect_business_context", "inspect_memory_context"}


def _safe_log_line(text: str) -> None:
    print(str(text).encode("ascii", errors="backslashreplace").decode("ascii"))


def _log_main_agent(event: str, **details: Any) -> None:
    normalized = " ".join(f"{key}={repr(value)}" for key, value in details.items())
    _safe_log_line(f"[agent.main] {event} {normalized}".rstrip())


async def run_agent(user_message: str, user: Dict[str, Any], state: Dict[str, Any], memory_payload: Dict[str, Any], profile: Dict[str, Any], learning_profile: Dict[str, Any], style: str) -> AgentRunResult:
    return await asyncio.to_thread(_run_agent_sync, user_message, user, state, memory_payload, profile, learning_profile, style)


def _run_agent_sync(user_message: str, user: Dict[str, Any], state: Dict[str, Any], memory_payload: Dict[str, Any], profile: Dict[str, Any], learning_profile: Dict[str, Any], style: str) -> AgentRunResult:
    analysis = analyze_message(user_message, user=user, state=state, learning_profile=learning_profile)
    strategy = build_strategy(user=user, profile=profile, analysis=analysis, state=state)
    strategy["llm_tier"] = select_cost_tier(analysis, state, user)
    scratchpad: List[ToolObservation] = []
    decisions: List[PlannerDecision] = []
    reflections: List[Dict[str, Any]] = []
    working_state = dict(state)
    working_memory = dict(memory_payload)
    final_reply = ""
    working_state["goal_tracking"] = update_goal_tracking(working_state, intent=analysis["intent"], user_message=user_message)
    for step in range(MAX_STEPS):
        decision = choose_next_action(
            user_message=user_message,
            user=user,
            state=working_state,
            memory_payload=working_memory,
            analysis=analysis,
            strategy=strategy,
            learning_profile=learning_profile,
            scratchpad=scratchpad,
            max_steps=MAX_STEPS,
        )
        decisions.append(decision)
        working_state["goal_tracking"] = update_goal_tracking(working_state, intent=analysis["intent"], user_message=user_message, decision={"plan_steps": decision.plan_steps, "goal": decision.goal})
        if decision.action == "respond":
            fallback = decision.message or _fallback_reply(working_state, style)
            final_reply = compose_agent_reply(
                user_message=user_message,
                user=user,
                state=working_state,
                memory_payload=working_memory,
                analysis=analysis,
                strategy=strategy,
                style=style,
                fallback=fallback,
                decision={"action": decision.action, "arguments": decision.arguments, "message": decision.message, "rationale": decision.rationale},
            )
            break
        valid, error = validate_action(decision.action, decision.arguments)
        if not valid:
            scratchpad.append(ToolObservation(tool=decision.action, ok=False, message="", error=error))
            final_reply = error
            break
        before_state = _progress_snapshot(working_state)
        observation = execute_tool(decision.action, decision.arguments | {"memory": working_memory}, working_state, user, style, working_memory)
        scratchpad.append(observation)
        _merge_state_patch(working_state, observation.state_patch)
        working_state["goal_tracking"] = update_goal_tracking(working_state, intent=analysis["intent"], user_message=user_message, observation={"tool": observation.tool, "ok": observation.ok})
        reflections.append(reflect_step(step=step + 1, decision=decision, observation=observation, state=working_state))
        if not observation.ok:
            final_reply = observation.error or "I need one more detail before moving this agreement forward."
            break
        if decision.action in INTERNAL_TOOLS:
            continue
        if not is_useful_tool_observation(observation):
            final_reply = compose_agent_reply(
                user_message=user_message,
                user=user,
                state=working_state,
                memory_payload=working_memory,
                analysis=analysis,
                strategy=strategy,
                style=style,
                fallback="Please share one more detail so I can continue the agreement flow.",
                decision={"action": decision.action, "arguments": decision.arguments, "message": decision.message, "rationale": decision.rationale},
                observation={"tool": observation.tool, "ok": observation.ok, "message": observation.message, "error": observation.error, "data": observation.data},
            )
            break
        if _made_progress(decision.action, before_state, working_state, observation):
            fallback = observation.message or _fallback_reply(working_state, style)
            final_reply = compose_agent_reply(
                user_message=user_message,
                user=user,
                state=working_state,
                memory_payload=working_memory,
                analysis=analysis,
                strategy=strategy,
                style=style,
                fallback=fallback,
                decision={"action": decision.action, "arguments": decision.arguments, "message": decision.message, "rationale": decision.rationale},
                observation={"tool": observation.tool, "ok": observation.ok, "message": observation.message, "error": observation.error, "data": observation.data},
            )
            break
    if not final_reply:
        final_reply = compose_agent_reply(
            user_message=user_message,
            user=user,
            state=working_state,
            memory_payload=working_memory,
            analysis=analysis,
            strategy=strategy,
            style=style,
            fallback=contact_reply_prompt(style),
        )
    working_state["uncertainty"] = {"score": analysis.get("uncertainty", 0.0), "reason": decisions[-1].rationale if decisions else ""}
    run_summary = summarize_run(reflections=reflections, final_reply=final_reply, state=working_state)
    _log_main_agent("run_complete", phone=user.get("phone"), intent=analysis.get("intent"), steps=len(decisions), failures=run_summary.get("failures"))
    return AgentRunResult(
        reply=final_reply,
        intent=analysis["intent"],
        tool_trace=scratchpad,
        decision_trace=decisions,
        updated_state=working_state,
        metrics={
            "llm_tier": strategy.get("llm_tier"),
            "analysis_confidence": analysis.get("confidence"),
            "uncertainty": analysis.get("uncertainty"),
            "steps": len(decisions),
            "complexity": analysis.get("complexity"),
            "goal_progress": (working_state.get("goal_tracking") or {}).get("progress_score", 0.0),
            "reflection_failures": run_summary.get("failures", 0),
            "planner_provider": str(decisions[-1].metadata.get("provider") if decisions else ""),
            "planner_model": str(decisions[-1].metadata.get("model") if decisions else ""),
            "second_pass_used": any(bool(decision.metadata.get("second_pass_used")) for decision in decisions),
        },
        reflections=reflections,
    )


def _merge_state_patch(state: Dict[str, Any], patch: Dict[str, Any]) -> None:
    for key, value in (patch or {}).items():
        if isinstance(value, dict) and isinstance(state.get(key), dict):
            merged = dict(state[key])
            _merge_nested_dict(merged, value)
            state[key] = merged
        else:
            state[key] = value


def _merge_nested_dict(base: Dict[str, Any], patch: Dict[str, Any]) -> None:
    for key, value in (patch or {}).items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            nested = dict(base[key])
            _merge_nested_dict(nested, value)
            base[key] = nested
        else:
            base[key] = value


def _progress_snapshot(state: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "workflow": dict(state.get("workflow") or {}),
        "agreement_context": dict(state.get("agreement_context") or {}),
        "last_agreement_id": state.get("last_agreement_id", ""),
        "last_contractor_phone": state.get("last_contractor_phone", ""),
    }


def _made_progress(action: str, before: Dict[str, Any], after_state: Dict[str, Any], observation: ToolObservation) -> bool:
    if "customer_visible" in observation.data:
        return bool(observation.data.get("customer_visible"))
    if action in {"create_agreement_draft", "send_to_contractor_for_approval", "contractor_approve", "update_agreement_terms", "record_negotiation_event", "confirm_agreement", "finalize_contract", "schedule_followup"}:
        if observation.data:
            return True
    return before != _progress_snapshot(after_state)


def _fallback_reply(state: Dict[str, Any], style: str) -> str:
    focus = str((state.get("sales_session") or {}).get("current_focus") or "")
    if focus == "consult_provider":
        return "I’m checking this with the service provider and I’ll update you as soon as I have the confirmed answer."
    if focus == "signing":
        return "We’re aligned on the offer. Once the contract is signed, I’ll confirm everything here."
    return contact_reply_prompt(style)
