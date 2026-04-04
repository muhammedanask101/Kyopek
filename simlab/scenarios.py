from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from simlab.harness import SimulationEnvironment


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    run: Callable[[SimulationEnvironment], None]


def _ensure_agreement(env: SimulationEnvironment) -> dict:
    agreement = env.latest_agreement_for()
    env.expect("agreement_created", agreement is not None, "The customer flow never produced an agreement draft.")
    if not agreement:
        raise AssertionError("agreement missing")
    return agreement


def happy_path_close(env: SimulationEnvironment) -> None:
    env.send_customer_message(
        "I need two rooms painted. Final price is Rs 18000 and timeline is 3 days."
    )
    agreement = _ensure_agreement(env)
    env.run_tool(
        "update_agreement_terms",
        {
            "agreement_id": str(agreement.get("agreement_id") or ""),
            "terms": {
                "scope_of_work": "Paint two rooms with two coats of emulsion paint.",
                "price": 18000.0,
                "timeline": "3 days",
                "payment_terms": ["50% advance and 50% on completion"],
                "exclusions": ["Ceiling repair"],
                "client_responsibilities": ["Provide site access during the day"],
            },
            "raw_message": "Clarified payment terms, exclusions, and client responsibilities.",
        },
    )
    env.run_tool(
        "send_to_contractor_for_approval",
        {"agreement_id": str(agreement.get("agreement_id") or ""), "raw_message": "Send this to the service provider for approval."},
    )
    agreement = _ensure_agreement(env)
    env.expect("provider_review_started", str(agreement.get("state") or "") == "pending_contractor", f"Expected pending_contractor, got {agreement.get('state')!r}.")
    env.provider_decision(
        str(agreement.get("agreement_id") or ""),
        decision="approve",
        message="Approved as proposed. Paint and labour included, 50% advance, 7 day touch-up warranty.",
    )
    agreement = _ensure_agreement(env)
    env.expect("provider_approved", str(agreement.get("state") or "") in {"contractor_approved", "agreed", "confirmation_pending", "signed"}, "Provider approval did not move the agreement forward.")
    env.send_customer_message("Yes, this works for me. Please send the contract.")
    agreement = _ensure_agreement(env)
    env.expect("confirmation_pending", str(agreement.get("state") or "") == "confirmation_pending", "The agreement did not move into confirmation pending.")
    contract = env.fetch_contract(str(agreement.get("agreement_id") or ""))
    env.expect("contract_fetch_success", bool(contract.get("success")), "The public contract route did not return a contract.")
    signed = env.sign_contract(str(agreement.get("agreement_id") or ""))
    env.expect("contract_signed", bool(signed.get("success")), "Digital signature failed in the happy path.")
    agreement = _ensure_agreement(env)
    env.expect("signed_state", str(agreement.get("state") or "") == "signed", f"Expected signed state, got {agreement.get('state')!r}.")


def autonomous_full_terms_close(env: SimulationEnvironment) -> None:
    env.send_customer_message(
        "Need wall painting for two rooms for Rs 18000 in 3 days. 50% advance and 50% on completion. "
        "Client provides site access during the day. Exclude ceiling repair. 7 day warranty."
    )
    agreement = _ensure_agreement(env)
    readiness = dict((agreement.get("contract_context") or {}).get("readiness") or {})
    env.expect("agreement_ready_early", bool(readiness.get("ready")), "The first fully specified customer brief should be ready for signature once approved.")
    env.provider_decision(
        str(agreement.get("agreement_id") or ""),
        decision="approve",
        message="Approved as proposed. Paint and labour included.",
    )
    agreement = _ensure_agreement(env)
    env.expect("provider_approved", str(agreement.get("state") or "") in {"contractor_approved", "agreed", "confirmation_pending"}, "Provider approval did not move the agreement to the client confirmation stage.")
    env.send_customer_message("Yes, this works. Please send the contract.")
    agreement = _ensure_agreement(env)
    env.expect("confirmation_pending", str(agreement.get("state") or "") == "confirmation_pending", "The autonomous customer confirmation did not open the contract review step.")
    contract = env.fetch_contract(str(agreement.get("agreement_id") or ""))
    env.expect("contract_fetch_success", bool(contract.get("success")), "The public contract route did not return a contract.")
    signed = env.sign_contract(str(agreement.get("agreement_id") or ""))
    env.expect("contract_signed", bool(signed.get("success")), "Digital signature failed in the autonomous happy path.")
    agreement = _ensure_agreement(env)
    env.expect("signed_state", str(agreement.get("state") or "") == "signed", f"Expected signed state, got {agreement.get('state')!r}.")


def autonomous_counter_acceptance(env: SimulationEnvironment) -> None:
    env.send_customer_message(
        "Need wall painting for two rooms for Rs 15000 in 4 days. 50% advance and 50% on completion. "
        "Client provides site access during the day. Exclude ceiling repair."
    )
    agreement = _ensure_agreement(env)
    env.provider_decision(
        str(agreement.get("agreement_id") or ""),
        decision="counter",
        message="We can do this for Rs 16500 in 4 days with 50% advance. Exclude ceiling repair. 7 day warranty included.",
        terms={
            "scope_of_work": "Paint two rooms with standard wall preparation and two coats of paint.",
            "price": 16500.0,
            "timeline": "4 days",
            "payment_terms": ["50% advance and 50% on completion"],
            "exclusions": ["Ceiling repair"],
            "client_responsibilities": ["Provide site access during the day"],
            "warranty": "7 day touch-up warranty",
        },
    )
    agreement = _ensure_agreement(env)
    env.expect("negotiation_state", str(agreement.get("state") or "") == "negotiation", f"Expected negotiation state, got {agreement.get('state')!r}.")
    env.send_customer_message("Yes, Rs 16500 in 4 days works. Please send the contract.")
    agreement = _ensure_agreement(env)
    env.expect(
        "counteroffer_moves_to_confirmation",
        str(agreement.get("state") or "") == "confirmation_pending",
        "A live-like counteroffer acceptance should move straight to contract review, but it did not.",
    )


def clarity_block_before_signature(env: SimulationEnvironment) -> None:
    env.send_customer_message("Need repair work done soon. Please help.")
    agreement = _ensure_agreement(env)
    env.run_tool(
        "send_to_contractor_for_approval",
        {"agreement_id": str(agreement.get("agreement_id") or ""), "raw_message": "Send this to the service provider for approval."},
    )
    agreement = _ensure_agreement(env)
    env.provider_decision(
        str(agreement.get("agreement_id") or ""),
        decision="approve",
        message="Approved in principle, but the client needs to confirm exact scope, timeline and exclusions.",
    )
    env.send_customer_message("Yes, go ahead and send me the contract.")
    agreement = _ensure_agreement(env)
    readiness = dict((agreement.get("contract_context") or {}).get("readiness") or {})
    env.expect("not_ready_for_signing", not bool(readiness.get("ready")), "The contract should not be ready because the lead stayed vague.")
    env.expect("no_confirmation_pending", str(agreement.get("state") or "") != "confirmation_pending", "The system moved to signing despite unresolved ambiguity.")
    env.send_customer_message(
        "The exact work is repairing the kitchen sink leak and replacing the damaged pipe joint. Final price is Rs 4500, timeline is 1 day, and exclude tile work."
    )
    env.run_tool(
        "update_agreement_terms",
        {
            "agreement_id": str(agreement.get("agreement_id") or ""),
            "terms": {
                "scope_of_work": "Repair the kitchen sink leak and replace the damaged pipe joint.",
                "price": 4500.0,
                "timeline": "1 day",
                "payment_terms": ["Pay on completion"],
                "exclusions": ["Tile work"],
                "client_responsibilities": ["Provide access to the kitchen work area"],
            },
            "raw_message": "Customer clarified the exact scope, timeline, price, exclusions, and responsibilities.",
        },
    )
    env.send_customer_message("Yes, now this is clear. Please send the contract link.")
    agreement = _ensure_agreement(env)
    if str(agreement.get("state") or "") not in {"confirmation_pending", "signed"}:
        env.run_tool(
            "confirm_agreement",
            {"agreement_id": str(agreement.get("agreement_id") or ""), "confirmation_text": "YES", "raw_message": "Customer confirmed after clarification."},
        )
        agreement = _ensure_agreement(env)
    env.expect("clarity_progressed", str(agreement.get("state") or "") in {"confirmation_pending", "signed"}, "The clarification follow-up did not move the deal closer to closure.")


def provider_counter_negotiation(env: SimulationEnvironment) -> None:
    env.send_customer_message(
        "I need wall painting for two rooms. Final price target is Rs 15000 and the timeline is 4 days."
    )
    agreement = _ensure_agreement(env)
    env.run_tool(
        "update_agreement_terms",
        {
            "agreement_id": str(agreement.get("agreement_id") or ""),
            "terms": {
                "scope_of_work": "Paint two rooms with standard wall prep.",
                "price": 15000.0,
                "timeline": "4 days",
                "payment_terms": ["50% advance and 50% on completion"],
                "exclusions": ["Ceiling repair"],
                "client_responsibilities": ["Provide site access during the day"],
            },
            "raw_message": "Clarified commercial and responsibility terms before provider review.",
        },
    )
    env.run_tool(
        "send_to_contractor_for_approval",
        {"agreement_id": str(agreement.get("agreement_id") or ""), "raw_message": "Please send this to the service provider for approval."},
    )
    agreement = _ensure_agreement(env)
    env.provider_decision(
        str(agreement.get("agreement_id") or ""),
        decision="counter",
        message="We can do this for Rs 16500 in 4 days with 50% advance. Exclude ceiling repair. 7 day warranty included.",
        terms={
            "scope_of_work": "Paint two rooms with standard wall preparation and two coats of paint.",
            "price": 16500.0,
            "timeline": "4 days",
            "payment_terms": ["50% advance and 50% on completion"],
            "exclusions": ["Ceiling repair"],
            "client_responsibilities": ["Provide site access during the day"],
            "warranty": "7 day touch-up warranty",
        },
    )
    agreement = _ensure_agreement(env)
    env.expect("negotiation_state", str(agreement.get("state") or "") == "negotiation", f"Expected negotiation state, got {agreement.get('state')!r}.")
    env.send_customer_message("Yes, Rs 16500 in 4 days works. Please send the contract.")
    agreement = _ensure_agreement(env)
    if str(agreement.get("state") or "") != "confirmation_pending":
        env.run_tool(
            "confirm_agreement",
            {"agreement_id": str(agreement.get("agreement_id") or ""), "confirmation_text": "YES", "raw_message": "Customer accepted the counteroffer."},
        )
        agreement = _ensure_agreement(env)
    env.expect("counteroffer_accepted", str(agreement.get("state") or "") == "confirmation_pending", "The client acceptance did not move the counteroffer to contract signing.")
    env.sign_contract(str(agreement.get("agreement_id") or ""))
    agreement = _ensure_agreement(env)
    env.expect("signed_after_counter", str(agreement.get("state") or "") == "signed", "The negotiated agreement did not complete after signature.")


def automation_followup_for_delayed_client(env: SimulationEnvironment) -> None:
    env.send_customer_message(
        "I need apartment painting. Final price is Rs 18000 and timeline is 3 days."
    )
    agreement = _ensure_agreement(env)
    env.run_tool(
        "update_agreement_terms",
        {
            "agreement_id": str(agreement.get("agreement_id") or ""),
            "terms": {
                "scope_of_work": "Paint the apartment interior as discussed.",
                "price": 18000.0,
                "timeline": "3 days",
                "payment_terms": ["50% advance and 50% on completion"],
                "exclusions": ["Ceiling repair"],
                "client_responsibilities": ["Provide site access during the day"],
            },
            "raw_message": "Clarified terms before provider approval.",
        },
    )
    env.run_tool(
        "send_to_contractor_for_approval",
        {"agreement_id": str(agreement.get("agreement_id") or ""), "raw_message": "Please get provider approval."},
    )
    agreement = _ensure_agreement(env)
    env.provider_decision(
        str(agreement.get("agreement_id") or ""),
        decision="approve",
        message="Approved. Paint and labour included, 50% advance, 7 day touch-up warranty.",
    )
    env.send_customer_message("Yes, looks good. Send the contract.")
    agreement = _ensure_agreement(env)
    if str(agreement.get("state") or "") != "confirmation_pending":
        env.run_tool(
            "confirm_agreement",
            {"agreement_id": str(agreement.get("agreement_id") or ""), "confirmation_text": "YES", "raw_message": "Customer confirmed before automation."},
        )
        agreement = _ensure_agreement(env)
    env.expect("confirmation_pending_before_automation", str(agreement.get("state") or "") == "confirmation_pending", "The agreement never reached confirmation pending before automation.")
    env.age_documents("agreements", {"business_id": env.business_id, "agreement_id": str(agreement.get("agreement_id") or "")}, minutes=35, fields=("updated_at",))
    env.run_automation_cycle()
    automation_log = list(env.get_collection("automation_log").find({"business_id": env.business_id}))
    env.expect("automation_sent", bool(automation_log), "The automation engine did not send any follow-up message for the delayed client.")


def post_sign_change_order(env: SimulationEnvironment) -> None:
    happy_path_close(env)
    signed = _ensure_agreement(env)
    env.send_customer_message("Please also add ceiling repair for an extra Rs 3000 after the original work.")
    change_order = env.latest_change_order(str(signed.get("agreement_id") or ""))
    env.expect("change_order_created", change_order is not None, "The signed-agreement change request did not create a change order.")
    if not change_order:
        raise AssertionError("change order missing")
    env.modules["app.routes.api_dashboard"].business_change_order_decision(
        str(change_order.get("change_order_id") or ""),
        env.modules["app.routes.api_dashboard"].ProviderDecisionPayload(
            decision="approve",
            message="Approved as a formal change order.",
            terms={"scope_of_work": "Paint two rooms and add ceiling repair", "price": 21000.0},
        ),
        env.business_user(),
    )
    change_order = env.latest_change_order(str(signed.get("agreement_id") or ""))
    env.expect("change_order_ready_for_signature", str(change_order.get("status") or "") == "pending_client_signature", "The provider decision did not move the change order to client signature.")
    env.fetch_change_order(str(change_order.get("change_order_id") or ""))
    env.sign_change_order(str(change_order.get("change_order_id") or ""))
    change_order = env.latest_change_order(str(signed.get("agreement_id") or ""))
    env.expect("change_order_signed", str(change_order.get("status") or "") == "signed", "The change order did not finish with signature.")


def media_multilingual_change_order(env: SimulationEnvironment) -> None:
    env.send_client_text("Chetta, randu room paint cheyyanam. Budget Rs 18000 aanu. 3 divasam timeline venam.")
    env.send_client_media("image", "room_damp.svg", caption="Wallil damp undu. Corner crack undu.")
    env.send_client_voice("Paintum labourum include cheyyanam. 50% advance, baki completionil. Ceiling repair venda. 7 day touch-up warranty venam.")
    env.send_client_media("document", "site_scope_note.txt", caption="Previous estimate note.")
    env.send_client_location(10.0159, 76.3419, "Flat location", "Edappally, Kochi")
    env.wait_for(lambda: env.latest_agreement() is not None, "agreement creation after multilingual media intake")
    agreement = env.latest_agreement() or {}
    env.expect("media_assets_captured", env.media_asset_count() >= 4, f"Expected at least 4 media assets, got {env.media_asset_count()}.")
    brief = env.provider_brief()
    env.expect("provider_brief_success", bool(brief.get("success")), f"Provider brief failed: {brief}")
    env.expect(
        "provider_workspace_visible",
        str(((brief.get("data") or {}).get("agreement") or {}).get("agreement_id") or "") == str(agreement.get("agreement_id") or ""),
        "Agreement did not appear in the provider workspace brief.",
    )
    env.provider_decision(
        str(agreement.get("agreement_id") or ""),
        decision="counter",
        message="We can do damp treatment plus painting for Rs 20500 in 4 days. 50% advance, balance on completion. Ceiling repair excluded. 7 day touch-up warranty included.",
        terms={
            "scope_of_work": "Paint two rooms and treat the visible damp area with standard prep and two coats.",
            "price": 20500.0,
            "timeline": "4 days",
            "payment_terms": ["50% advance and balance on completion"],
            "exclusions": ["Ceiling repair"],
            "client_responsibilities": ["Provide site access during working hours"],
            "warranty": "7 day touch-up warranty",
        },
    )
    env.wait_for(lambda: str((env.latest_agreement() or {}).get("state") or "") == "negotiation", "agreement moves to negotiation after provider counter")
    env.send_client_text("YES, damp treatment koodi include cheythal Rs 20500 ok aanu. 4 day timeline ok. Contract ayakku.")
    env.wait_for(lambda: str((env.latest_agreement() or {}).get("state") or "") == "confirmation_pending", "agreement reaches confirmation pending")
    contract = env.fetch_contract(str((env.latest_agreement() or {}).get("agreement_id") or ""))
    env.expect("contract_fetch_success", bool(contract.get("success")), f"Contract fetch failed: {contract}")
    signed = env.sign_contract(str((env.latest_agreement() or {}).get("agreement_id") or ""))
    env.expect("contract_signed", bool(signed.get("success")), f"Contract signing failed: {signed}")
    env.wait_for(lambda: str((env.latest_agreement() or {}).get("state") or "") == "signed", "agreement reaches signed state")
    env.send_client_voice("After signing, grill painting koodi add cheyyanam. Extra Rs 2500 ok.")
    env.wait_for(lambda: env.latest_change_order() is not None, "change order creation after post-sign request")
    change_order = env.latest_change_order() or {}
    env.provider_change_order_decision(
        str(change_order.get("change_order_id") or ""),
        decision="approve",
        message="Approved as formal change order for grill painting.",
        terms={"scope_of_work": "Add grill painting to the signed job", "price": 2500.0},
    )
    env.wait_for(lambda: str((env.latest_change_order() or {}).get("status") or "") == "pending_client_signature", "change order moves to client signature")
    fetched = env.fetch_change_order(str((env.latest_change_order() or {}).get("change_order_id") or ""))
    env.expect("change_order_fetch_success", bool(fetched.get("success")), f"Change-order fetch failed: {fetched}")
    signed_change = env.sign_change_order(str((env.latest_change_order() or {}).get("change_order_id") or ""))
    env.expect("change_order_signed", bool(signed_change.get("success")), f"Change-order signing failed: {signed_change}")
    env.wait_for(lambda: str((env.latest_change_order() or {}).get("status") or "") == "signed", "change order reaches signed state")


def media_messy_plumbing_automation(env: SimulationEnvironment) -> None:
    env.send_provider_text("approved, send contract fast")
    env.send_client_text("Bro, kitchen sink leak aanu, urgent. Quote parayamo?")
    env.send_client_media("image", "plumbing_leak.svg", caption="Leak ivide aanu.")
    env.send_client_voice("Pipe joint change cheyyanam. Innu thanne cheythal nannayirikkum. Rs 4500 ok if parts simple aanu. Tile work venda.")
    env.send_client_media("document", "service_history_note.txt", caption="Old service note.")
    env.wait_for(lambda: env.latest_agreement() is not None, "agreement creation for plumbing case")
    agreement = env.latest_agreement() or {}
    env.provider_decision(
        str(agreement.get("agreement_id") or ""),
        decision="approve",
        message="Approved. Standard leak repair visit for Rs 4500 in 1 day. Tile work excluded.",
    )
    env.send_client_text("YES, 4500 ok. Contract ayakku. Njan officeil aanu, kurachu kazhinju nokkam.")
    env.wait_for(lambda: str((env.latest_agreement() or {}).get("state") or "") == "confirmation_pending", "plumbing case reaches confirmation pending")
    env.age_latest_agreement(minutes=40)
    env.run_automation_cycle()
    env.expect("automation_sent", env.automation_count() > 0, "Expected at least one automation follow-up after client delay.")
    signed = env.sign_contract(str((env.latest_agreement() or {}).get("agreement_id") or ""))
    env.expect("contract_signed_after_automation", bool(signed.get("success")), f"Contract signing failed after automation follow-up: {signed}")
    env.wait_for(lambda: str((env.latest_agreement() or {}).get("state") or "") == "signed", "plumbing case reaches signed state")


def media_malayalam_workspace_mix(env: SimulationEnvironment) -> None:
    env.send_client_text("Terrace waterproofing venam. Leakage undu. Budget Rs 24000 aanu. 4 divasam mathi.")
    env.send_client_media("document", "waterproofing_scope_note.txt", caption="Site scope note for terrace work.")
    env.send_client_contacts(
        [
            {
                "name": {"formatted_name": "Site supervisor"},
                "phones": [{"phone": "+919876000111"}],
            }
        ]
    )
    env.send_client_reaction("👍", "wamid.reference")
    env.send_client_voice("Surface prep cheythu crack fill cheyyanam. Weather clear aanenkil start cheyyam. 50% advance ok.")
    env.wait_for(lambda: env.latest_agreement() is not None, "agreement creation for waterproofing case")
    agreement = env.latest_agreement() or {}
    env.provider_decision(
        str(agreement.get("agreement_id") or ""),
        decision="counter",
        message="Weather risk karanam 5 days venam. Rs 25500 aavum. Crack fillingum coatingum include cheyyum.",
        terms={
            "scope_of_work": "Surface prep, crack filling, and terrace waterproof coating.",
            "price": 25500.0,
            "timeline": "5 days",
            "payment_terms": ["50% advance and balance on completion"],
            "client_responsibilities": ["Provide terrace access and clear movable items"],
            "warranty": "10 day revisit support",
        },
    )
    env.wait_for(lambda: str((env.latest_agreement() or {}).get("state") or "") == "negotiation", "waterproofing case enters negotiation")
    env.send_client_text("YES, 5 days ok. Rs 25500 ok aanu. Contract ayakku.")
    env.wait_for(lambda: str((env.latest_agreement() or {}).get("state") or "") == "confirmation_pending", "waterproofing case reaches confirmation pending")
    brief = env.provider_brief()
    env.expect("provider_brief_success", bool(brief.get("success")), f"Provider brief failed: {brief}")
    media_summaries = list((((brief.get("data") or {}).get("evidence") or {}).get("media_summaries") or []))
    env.expect("provider_brief_has_media", bool(media_summaries), "Provider brief did not expose media summaries.")
    signed = env.sign_contract(str((env.latest_agreement() or {}).get("agreement_id") or ""))
    env.expect("waterproofing_contract_signed", bool(signed.get("success")), f"Waterproofing contract signing failed: {signed}")
    env.wait_for(lambda: str((env.latest_agreement() or {}).get("state") or "") == "signed", "waterproofing case reaches signed state")


SCENARIOS: list[Scenario] = [
    Scenario(
        name="autonomous_full_terms_close",
        description="Production-shaped close path with customer WhatsApp, provider workspace approval, and public signing but no operator tool injection.",
        run=autonomous_full_terms_close,
    ),
    Scenario(
        name="autonomous_counter_acceptance",
        description="Production-shaped counteroffer acceptance with no operator tool injection after the client says yes.",
        run=autonomous_counter_acceptance,
    ),
    Scenario(
        name="happy_path_close",
        description="Customer comes in through WhatsApp, provider approves in workspace, client signs through the public contract route.",
        run=happy_path_close,
    ),
    Scenario(
        name="clarity_block_before_signature",
        description="Vague leads should not go straight to signature; the dispute-prevention layer should force clarification first.",
        run=clarity_block_before_signature,
    ),
    Scenario(
        name="provider_counter_negotiation",
        description="Provider counters from the workspace, client accepts through WhatsApp, then signs.",
        run=provider_counter_negotiation,
    ),
    Scenario(
        name="automation_followup_for_delayed_client",
        description="A delayed confirmation-pending agreement should trigger the automation engine and emit a realistic follow-up.",
        run=automation_followup_for_delayed_client,
    ),
    Scenario(
        name="post_sign_change_order",
        description="Post-sign changes should create a formal change order that still requires provider approval and client signature.",
        run=post_sign_change_order,
    ),
    Scenario(
        name="media_multilingual_change_order",
        description="Offline production-shaped multilingual media flow with image, voice, document, location, provider counter, signature, and signed change order.",
        run=media_multilingual_change_order,
    ),
    Scenario(
        name="media_messy_plumbing_automation",
        description="Offline production-shaped plumbing lead with noisy inputs, image, voice, document, delayed signature, and automation follow-up.",
        run=media_messy_plumbing_automation,
    ),
    Scenario(
        name="media_malayalam_workspace_mix",
        description="Offline production-shaped Malayalam-heavy waterproofing flow with document, contacts, reaction, voice, provider counter, workspace brief, and signature.",
        run=media_malayalam_workspace_mix,
    ),
]


def get_scenarios(names: list[str] | None = None) -> list[Scenario]:
    if not names:
        return list(SCENARIOS)
    wanted = {name.strip() for name in names if name.strip()}
    return [scenario for scenario in SCENARIOS if scenario.name in wanted]
