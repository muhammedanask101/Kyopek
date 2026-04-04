from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class LiveScenario:
    name: str
    description: str
    run: Callable[[Any], None]


def multilingual_media_change_order(env: Any) -> None:
    env.send_client_text("Chetta, randu room paint cheyyanam. Budget Rs 18000 aanu. 3 divasam timeline venam.")
    env.send_client_media("image", "room_damp.svg", caption="Wallil damp undu. Corner crack undu.")
    env.send_client_voice("Paintum labourum include cheyyanam. 50% advance, baki completionil. Ceiling repair venda. 7 day touch-up warranty venam.")
    env.send_client_media("document", "site_scope_note.txt", caption="Previous estimate note.")
    env.send_client_location(10.0159, 76.3419, "Flat location", "Edappally, Kochi")
    env.wait_for(lambda: env.latest_agreement() is not None, "agreement creation after multilingual media intake")
    agreement = env.latest_agreement()
    env.expect("media_assets_captured", env.media_asset_count() >= 4, f"Expected at least 4 media assets, got {env.media_asset_count()}.")
    brief = env.provider_brief()
    env.expect(
        "provider_workspace_visible",
        str(((brief.get("data") or {}).get("agreement") or {}).get("agreement_id") or "") == str(agreement.get("agreement_id") or ""),
        "Agreement did not appear in the provider workspace brief.",
    )
    env.provider_decision(
        str(agreement.get("agreement_id") or ""),
        "counter",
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
    env.send_client_text("YES, damp treatment കൂടി include cheythal Rs 20500 ok aanu. 4 day timeline ok. Contract ayakku.")
    env.wait_for(lambda: str((env.latest_agreement() or {}).get("state") or "") == "confirmation_pending", "agreement reaches confirmation pending")
    contract = env.fetch_contract()
    env.expect("contract_fetch_success", bool(contract.get("success")), f"Contract fetch failed: {contract}")
    signed = env.sign_contract()
    env.expect("contract_signed", bool(signed.get("success")), f"Contract signing failed: {signed}")
    env.wait_for(lambda: str((env.latest_agreement() or {}).get("state") or "") == "signed", "agreement reaches signed state")
    env.send_client_voice("After signing, grill painting koodi add cheyyanam. Extra Rs 2500 ok.")
    env.wait_for(lambda: env.latest_change_order() is not None, "change order creation after post-sign request")
    change_order = env.latest_change_order()
    env.provider_change_order_decision(
        str(change_order.get("change_order_id") or ""),
        "approve",
        message="Approved as formal change order for grill painting.",
        terms={"scope_of_work": "Add grill painting to the signed job", "price": 2500.0},
    )
    env.wait_for(lambda: str((env.latest_change_order() or {}).get("status") or "") == "pending_client_signature", "change order moves to client signature")
    fetched = env.fetch_change_order()
    env.expect("change_order_fetch_success", bool(fetched.get("success")), f"Change-order fetch failed: {fetched}")
    signed_change = env.sign_change_order()
    env.expect("change_order_signed", bool(signed_change.get("success")), f"Change-order signing failed: {signed_change}")
    env.wait_for(lambda: str((env.latest_change_order() or {}).get("status") or "") == "signed", "change order reaches signed state")


def messy_plumbing_automation(env: Any) -> None:
    env.send_provider_text("approved, send contract fast")
    env.send_client_text("Bro, kitchen sink leak aanu, urgent. Quote parayamo?")
    env.send_client_media("image", "plumbing_leak.svg", caption="Leak ivide aanu.")
    env.send_client_voice("Pipe joint change cheyyanam. Innu thanne cheythal nannayirikkum. Rs 4500 ok if parts simple aanu. Tile work venda.")
    env.send_client_media("document", "service_history_note.txt", caption="Old service note.")
    env.wait_for(lambda: env.latest_agreement() is not None, "agreement creation for plumbing case")
    agreement = env.latest_agreement()
    env.provider_decision(
        str(agreement.get("agreement_id") or ""),
        "approve",
        message="Approved. Standard leak repair visit for Rs 4500 in 1 day. Tile work excluded.",
    )
    env.send_client_text("YES, 4500 ok. Contract ayakku. Njan officeil aanu, kurachu kazhinju nokkam.")
    env.wait_for(lambda: str((env.latest_agreement() or {}).get("state") or "") == "confirmation_pending", "plumbing case reaches confirmation pending")
    env.age_latest_agreement(minutes=40)
    env.run_automation_cycle()
    env.expect("automation_sent", env.automation_count() > 0, "Expected at least one automation follow-up after client delay.")
    signed = env.sign_contract()
    env.expect("contract_signed_after_automation", bool(signed.get("success")), f"Contract signing failed after automation follow-up: {signed}")
    env.wait_for(lambda: str((env.latest_agreement() or {}).get("state") or "") == "signed", "plumbing case reaches signed state")


def malayalam_workspace_media_mix(env: Any) -> None:
    env.send_client_text("Terrace waterproofing വേണം. Leakage undu. Budget Rs 24000 aanu. 4 divasam mathi.")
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
    agreement = env.latest_agreement()
    env.provider_decision(
        str(agreement.get("agreement_id") or ""),
        "counter",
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
    media_summaries = list((((brief.get("data") or {}).get("evidence") or {}).get("media_summaries") or []))
    env.expect("provider_brief_has_media", bool(media_summaries), "Provider brief did not expose media summaries.")
    signed = env.sign_contract()
    env.expect("waterproofing_contract_signed", bool(signed.get("success")), f"Waterproofing contract signing failed: {signed}")
    env.wait_for(lambda: str((env.latest_agreement() or {}).get("state") or "") == "signed", "waterproofing case reaches signed state")


SCENARIOS: list[LiveScenario] = [
    LiveScenario(
        name="multilingual_media_change_order",
        description="Messy multilingual painting lead with image, voice, document, location, provider counteroffer, signature, and post-sign change order.",
        run=multilingual_media_change_order,
    ),
    LiveScenario(
        name="messy_plumbing_automation",
        description="Urgent plumbing job with provider noise, image and voice clarification, delayed client, automation follow-up, and final signature.",
        run=messy_plumbing_automation,
    ),
    LiveScenario(
        name="malayalam_workspace_media_mix",
        description="Malayalam-heavy waterproofing flow with contact share, reaction, document, voice note, provider counter, workspace brief inspection, and final signature.",
        run=malayalam_workspace_media_mix,
    ),
]


def get_live_scenarios(names: list[str] | None = None) -> list[LiveScenario]:
    if not names:
        return list(SCENARIOS)
    wanted = {str(name or "").strip() for name in names if str(name or "").strip()}
    return [scenario for scenario in SCENARIOS if scenario.name in wanted]
