from __future__ import annotations

import asyncio
import importlib
import json
import os
import sys
import types
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from simlab.codex_mocks import CodexLLMService, CodexMetaProvider, SessionInterfaceStore
from simlab.in_memory_mongo import InMemoryCollection, InMemoryMongoDatabase
from simlab.shims import install_runtime_shims


DEFAULT_SIGNATURE_DATA_URL = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ycukAAAAASUVORK5CYII="


@dataclass
class AssertionResult:
    name: str
    passed: bool
    detail: str = ""


@dataclass
class StepResult:
    action: str
    success: bool
    kind: str = "system_action"
    detail: str = ""
    payload: dict[str, Any] = field(default_factory=dict)


class SimulatedRequest:
    def __init__(
        self,
        *,
        method: str,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        query_params: dict[str, str] | None = None,
    ) -> None:
        self.method = method.upper()
        self._payload = payload or {}
        self.headers = dict(headers or {})
        self.query_params = dict(query_params or {})

    async def json(self) -> dict[str, Any]:
        return dict(self._payload)

    async def body(self) -> bytes:
        return json.dumps(self._payload, default=_json_default).encode("utf-8")


class SimulationEnvironment:
    def __init__(
        self,
        *,
        business_id: str = "biz_default",
        customer_phone: str = "whatsapp:+919100000001",
        provider_phone: str = "whatsapp:+919200000001",
        business_phone: str = "whatsapp:+919300000001",
        business_name: str = "SimLab Services",
        session_label: str = "default",
        strict_llm_mock: bool = False,
    ) -> None:
        self.business_id = business_id
        self.customer_phone = customer_phone
        self.provider_phone = provider_phone
        self.business_phone = business_phone
        self.business_name = business_name
        self.session_label = session_label
        self.session_dir = Path("simlab") / "sessions" / self.session_label
        self.assertions: list[AssertionResult] = []
        self.steps: list[StepResult] = []
        self.database = InMemoryMongoDatabase()
        self.interface_store = SessionInterfaceStore(
            session_dir=self.session_dir,
            customer_phone=self.customer_phone,
            provider_phone=self.provider_phone,
            business_phone=self.business_phone,
        )
        self.fake_llm = CodexLLMService(interface_store=self.interface_store, strict=strict_llm_mock)
        self.fake_meta: CodexMetaProvider | None = None
        self.modules: dict[str, Any] = {}
        self._bootstrap()

    def _bootstrap(self) -> None:
        install_runtime_shims()
        os.environ["ENV"] = "test"
        os.environ["DEBUG_MODE"] = "0"
        os.environ["MONGODB_URI"] = "mongodb://simlab"
        os.environ["MONGODB_DB_NAME"] = "simlab"
        os.environ["PUBLIC_CONTRACT_BASE_URL"] = "http://simlab.local"
        os.environ["META_WHATSAPP_VERIFY_TOKEN"] = "simlab-verify"
        os.environ["META_APP_SECRET"] = ""
        settings_mod = importlib.import_module("app.core.settings")
        settings_mod.get_settings.cache_clear()

        importlib.import_module("app.db.mongo")
        meta_mod = importlib.import_module("app.services.messaging.meta_provider")
        self.fake_meta = CodexMetaProvider(
            parser=meta_mod.MetaProvider(),
            interface_store=self.interface_store,
            customer_phone=self.customer_phone,
            provider_phone=self.provider_phone,
        )

        module_names = [
            "app.api.contracts",
            "app.routes.whatsapp",
            "app.routes.api_dashboard",
            "app.routes.contracts",
            "app.services.agent.controller",
            "app.services.agent.main_agent",
            "app.services.agent.planner",
            "app.services.agent.policy",
            "app.services.agent.tools",
            "app.services.agent.responder",
            "app.services.agent.commercial_intelligence",
            "app.services.agreement",
            "app.services.auth",
            "app.services.change_orders",
            "app.services.contract_runtime",
            "app.services.dashboard",
            "app.services.dispute_prevention",
            "app.services.evidence_graph",
            "app.services.intelligence.analytics",
            "app.services.intelligence.automation",
            "app.services.intelligence.customer_profile",
            "app.services.llm",
            "app.services.llm.llm_router",
            "app.services.messaging.provider",
            "app.services.messaging.service",
            "app.services.multimodal",
            "app.services.requirements_intelligence",
            "app.services.risk_engine",
            "app.services.state",
            "app.services.vendor",
            "app.services.workspace",
        ]
        for name in module_names:
            self.modules[name] = importlib.import_module(name)
        self._patch_loaded_modules()
        self._seed_runtime_data()

    def _patch_loaded_modules(self) -> None:
        patch_targets = {
            "get_collection": self.get_collection,
            "get_mongo_database": lambda: self.database,
            "get_mongo_client": lambda: types.SimpleNamespace(),
            "ensure_seed_data": lambda database=None: None,
            "init_db": lambda: None,
            "get_messaging_provider": lambda: self.fake_meta,
            "call_llm": self.fake_llm.call_llm,
            "call_agent_llm": self.fake_llm.call_agent_llm,
        }
        db_mod = importlib.import_module("app.db.mongo")
        db_mod._MONGO_CLIENT = None
        db_mod._SEEDED = True
        for module in list(sys.modules.values()):
            module_name = str(getattr(module, "__name__", "") or "")
            if not module_name.startswith("app."):
                continue
            for attr, replacement in patch_targets.items():
                if hasattr(module, attr):
                    setattr(module, attr, replacement)

    def _seed_runtime_data(self) -> None:
        now = self.utcnow()
        business = {
            "business_id": self.business_id,
            "slug": "simlab-services",
            "name": self.business_name,
            "business_type": "service",
            "description": "Simulation business for end-to-end testing.",
            "address": "Test Lane",
            "hours": "9am-6pm",
            "contact_phone": self.provider_phone,
            "service_provider_phone": self.provider_phone,
            "vendor_phone": self.provider_phone,
            "whatsapp_number": self.business_phone,
            "support_details": "Reply here for support.",
            "policies": "Changes after signature require a formal change order.",
            "delivery_info": "",
            "business_logic": "Sell consultatively, document clearly, prevent disputes.",
            "sales_persona": "Clear, consultative, proactive closer.",
            "contract_terms_url": "",
            "default_offers": [
                {
                    "offer_id": "painting-standard",
                    "title": "Room Painting",
                    "summary": "Interior wall painting for small residential jobs.",
                    "scope_of_work": "Paint two medium-sized rooms with two coats of emulsion paint.",
                    "price": 18000.0,
                    "timeline": "3 days",
                    "conditions": ["Paint and labour included"],
                    "deliverables": ["Finished painted walls with surface prep"],
                    "client_responsibilities": ["Provide site access between 9am and 6pm"],
                    "provider_responsibilities": ["Bring paint and tools", "Protect nearby fixtures before work"],
                    "payment_terms": ["50% advance and 50% on completion"],
                    "exclusions": ["Ceiling repair", "Electrical work"],
                    "warranty": "7 day touch-up warranty for workmanship issues",
                    "active": True,
                },
                {
                    "offer_id": "deep-cleaning",
                    "title": "Deep Cleaning",
                    "summary": "Apartment deep cleaning service.",
                    "scope_of_work": "Deep clean a 2 bedroom apartment including kitchen and bathrooms.",
                    "price": 6500.0,
                    "timeline": "1 day",
                    "conditions": ["Cleaning materials included"],
                    "payment_terms": ["Pay on completion"],
                    "active": True,
                },
                {
                    "offer_id": "plumbing-standard",
                    "title": "Plumbing Repair Visit",
                    "summary": "Leak inspection, fitting replacement, and functional testing.",
                    "scope_of_work": "Inspect the plumbing issue, replace the damaged joint or fitting, and test for leaks.",
                    "price": 4500.0,
                    "timeline": "1 day",
                    "conditions": ["Standard visit and normal fittings included"],
                    "deliverables": ["Leak source repaired and tested for basic flow"],
                    "client_responsibilities": ["Provide site access during the agreed service window"],
                    "provider_responsibilities": ["Carry standard plumbing tools and complete leak testing before handover"],
                    "payment_terms": ["Pay on completion"],
                    "exclusions": ["Tile work", "Major civil work"],
                    "warranty": "3 day revisit support for the repaired point",
                    "active": True,
                },
                {
                    "offer_id": "waterproofing-standard",
                    "title": "Terrace Waterproofing",
                    "summary": "Surface preparation, crack filling, and waterproof coating for terrace leakage issues.",
                    "scope_of_work": "Prepare the terrace surface, fill visible cracks, and apply waterproof coating to the agreed area.",
                    "price": 25500.0,
                    "timeline": "5 days",
                    "conditions": ["Weather-dependent execution", "50% advance and balance on completion"],
                    "deliverables": ["Prepared terrace surface with crack filling and waterproof coating"],
                    "client_responsibilities": ["Provide terrace access and clear movable items before work starts"],
                    "provider_responsibilities": ["Perform surface prep, crack filling, coating, and final walkthrough"],
                    "payment_terms": ["50% advance and balance on completion"],
                    "exclusions": ["Structural reconstruction", "Electrical work", "Civil works outside the agreed terrace area"],
                    "warranty": "10 day revisit support for workmanship concerns",
                    "active": True,
                },
            ],
            "broadcast_groups": [],
            "messaging_rate_limit_per_minute": 100,
            "automation_cooldown_minutes": 5,
            "automation_max_messages_per_day": 4,
            "active": True,
            "created_at": now,
            "updated_at": now,
        }
        self.get_collection("businesses").insert_one(business)
        self.get_collection("subscriptions").insert_one(
            {
                "business_id": self.business_id,
                "plan": "enterprise",
                "status": "active",
                "current_period_end": now + timedelta(days=30),
                "created_at": now,
                "updated_at": now,
            }
        )
        self.get_collection("onboarding_states").insert_one(
            {
                "business_id": self.business_id,
                "step": "live",
                "completed_steps": ["signup", "business_info", "whatsapp_number"],
                "is_complete": True,
                "created_at": now,
                "updated_at": now,
            }
        )

    def get_collection(self, name: str) -> InMemoryCollection:
        return self.database.get_collection(name)

    def utcnow(self) -> datetime:
        return datetime.now(timezone.utc)

    def record_step(
        self,
        action: str,
        success: bool,
        detail: str = "",
        payload: dict[str, Any] | None = None,
        *,
        kind: str = "system_action",
    ) -> None:
        self.steps.append(StepResult(action=action, success=success, kind=kind, detail=detail, payload=dict(payload or {})))

    def expect(self, name: str, condition: bool, detail: str = "") -> None:
        self.assertions.append(AssertionResult(name=name, passed=bool(condition), detail=detail if not condition else ""))
        if not condition:
            raise AssertionError(detail or name)

    def wait_for(self, predicate: Any, description: str, *, timeout_seconds: int = 20, interval_seconds: float = 0.25) -> None:
        import time

        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if predicate():
                self.record_step("wait_for", True, description, kind="system_action")
                return
            time.sleep(interval_seconds)
        self.expect(f"wait_for:{description}", False, f"Timed out waiting for {description}.")

    def business_user(self) -> dict[str, Any]:
        return {
            "role": "business_admin",
            "business_id": self.business_id,
            "email": "simlab@example.com",
            "user_id": "simlab-admin",
        }

    def _message_payload(self, *, from_phone: str, to_phone: str, text: str, message_id: str = "", message_type: str = "text") -> dict[str, Any]:
        normalized_from = self._meta_wa_id(from_phone)
        normalized_to = self._meta_wa_id(to_phone)
        return {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "simlab-entry",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {
                                    "display_phone_number": normalized_to,
                                    "phone_number_id": "simlab-phone-id",
                                },
                                "contacts": [{"wa_id": normalized_from, "profile": {"name": "Simulated User"}}],
                                "messages": [
                                    {
                                        "from": normalized_from,
                                        "id": message_id or f"wamid.sim.{uuid.uuid4().hex[:10]}",
                                        "timestamp": str(int(self.utcnow().timestamp())),
                                        "type": message_type,
                                        "text": {"body": text},
                                    }
                                ],
                            },
                        }
                    ],
                }
            ],
        }

    def _meta_wa_id(self, phone: str) -> str:
        normalized = str(phone or "").strip()
        if normalized.startswith("whatsapp:"):
            normalized = normalized.split(":", 1)[1]
        return normalized.lstrip("+")

    def send_customer_message(self, text: str, *, customer_phone: str | None = None, message_id: str = "") -> Any:
        phone = customer_phone or self.customer_phone
        self.interface_store.log_customer_event(direction="inbound", phone=phone, text=text, metadata={"message_id": message_id or ""})
        request = SimulatedRequest(
            method="POST",
            payload=self._message_payload(from_phone=phone, to_phone=self.business_phone, text=text, message_id=message_id),
            headers={"content-type": "application/json"},
        )
        response = asyncio.run(self.modules["app.routes.whatsapp"].whatsapp_webhook(request))
        self.record_step(
            "customer_message",
            getattr(response, "status_code", 200) == 200,
            text,
            {"phone": phone},
            kind="external_customer",
        )
        return response

    def send_client_text(self, text: str, *, customer_phone: str | None = None, message_id_value: str = "") -> Any:
        return self.send_customer_message(text, customer_phone=customer_phone, message_id=message_id_value)

    def send_provider_message(self, text: str, *, provider_phone: str | None = None, message_id: str = "") -> Any:
        phone = provider_phone or self.provider_phone
        self.interface_store.log_provider_whatsapp_event(direction="inbound", phone=phone, text=text, metadata={"message_id": message_id or ""})
        request = SimulatedRequest(
            method="POST",
            payload=self._message_payload(from_phone=phone, to_phone=self.business_phone, text=text, message_id=message_id),
            headers={"content-type": "application/json"},
        )
        response = asyncio.run(self.modules["app.routes.whatsapp"].whatsapp_webhook(request))
        self.record_step(
            "provider_whatsapp_message",
            getattr(response, "status_code", 200) == 200,
            text,
            {"phone": phone},
            kind="external_provider_whatsapp",
        )
        return response

    def send_provider_text(self, text: str, *, provider_phone: str | None = None, message_id_value: str = "") -> Any:
        return self.send_provider_message(text, provider_phone=provider_phone, message_id=message_id_value)

    def send_client_voice(self, transcript: str, *, filename: str = "voice-note.ogg") -> Any:
        attachment = self._register_media_attachment(
            message_type="audio",
            filename=filename,
            content=f"SIMLAB_TRANSCRIPT::{transcript}".encode("utf-8"),
            caption="",
            transcript=transcript,
            source_phone=self.customer_phone,
        )
        response = self._dispatch_inbound_message(
            from_phone=self.customer_phone,
            text="",
            message_type="audio",
            attachment=attachment,
        )
        self.record_step("client_voice", getattr(response, "status_code", 200) == 200, transcript, kind="external_customer")
        return response

    def send_client_media(self, message_type: str, asset_name: str, *, caption: str = "") -> Any:
        asset_path = Path("simlab") / "assets" / asset_name
        attachment = self._register_media_attachment(
            message_type=message_type,
            filename=asset_path.name,
            content=asset_path.read_bytes(),
            caption=caption,
            transcript="",
            source_phone=self.customer_phone,
        )
        response = self._dispatch_inbound_message(
            from_phone=self.customer_phone,
            text="",
            message_type=message_type,
            attachment=attachment,
        )
        self.record_step("client_media", getattr(response, "status_code", 200) == 200, f"{message_type}:{asset_name}", kind="external_customer")
        return response

    def send_client_location(self, latitude: float, longitude: float, name: str, address: str) -> Any:
        attachment = {"latitude": latitude, "longitude": longitude, "name": name, "address": address}
        response = self._dispatch_inbound_message(
            from_phone=self.customer_phone,
            text="",
            message_type="location",
            attachment=attachment,
        )
        self.record_step("client_location", getattr(response, "status_code", 200) == 200, f"{name} {address}", kind="external_customer")
        return response

    def send_client_contacts(self, contacts: list[dict[str, Any]]) -> Any:
        response = self._dispatch_inbound_message(
            from_phone=self.customer_phone,
            text="",
            message_type="contacts",
            attachment={"contacts": contacts},
        )
        self.record_step("client_contacts", getattr(response, "status_code", 200) == 200, "contacts shared", kind="external_customer")
        return response

    def send_client_reaction(self, emoji: str, reference_message_id: str) -> Any:
        response = self._dispatch_inbound_message(
            from_phone=self.customer_phone,
            text="",
            message_type="reaction",
            attachment={"emoji": emoji, "message_id": reference_message_id},
        )
        self.record_step("client_reaction", getattr(response, "status_code", 200) == 200, emoji, kind="external_customer")
        return response

    def provider_decision(
        self,
        agreement_id: str,
        *,
        decision: str,
        message: str = "",
        terms: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload_cls = self.modules["app.routes.api_dashboard"].ProviderDecisionPayload
        payload = payload_cls(decision=decision, message=message, terms=terms or None)
        result = self.modules["app.routes.api_dashboard"].business_provider_decision(
            agreement_id,
            payload,
            self.business_user(),
        )
        if result.get("success"):
            self._sync_customer_state_from_agreement(agreement_id)
        self.interface_store.log_provider_workspace_event(
            action="provider_decision",
            detail=decision,
            payload={"agreement_id": agreement_id, "message": message, "terms": dict(terms or {})},
        )
        self.record_step(
            "provider_decision",
            bool(result.get("success")),
            decision,
            {"agreement_id": agreement_id},
            kind="external_provider_workspace",
        )
        return result

    def run_tool(
        self,
        action: str,
        args: dict[str, Any],
        *,
        role: str = "customer",
        phone: str | None = None,
        style: str = "english",
    ) -> Any:
        actor_phone = phone or (self.customer_phone if role == "customer" else self.provider_phone)
        memory_mod = importlib.import_module("app.services.agent.memory")
        tools_mod = self.modules["app.services.agent.tools"]
        state = memory_mod.get_state(actor_phone, self.business_id)
        observation = tools_mod.execute_tool(
            action,
            args,
            state=state,
            user={"phone": actor_phone, "role": role, "business_id": self.business_id},
            style=style,
            memory={},
        )
        if observation.state_patch:
            updated_state = dict(state)
            updated_state.update(observation.state_patch)
            updated_state["lastLanguage"] = style
            updated_state["lastMessage"] = str(args.get("raw_message") or args.get("message") or "")
            memory_mod.persist_state(actor_phone, self.business_id, updated_state, role)
        self.record_step(
            f"tool:{action}",
            observation.ok,
            observation.message or observation.error or "",
            {"args": args, "role": role},
            kind="manual_intervention",
        )
        return observation

    def latest_agreement_for(self, phone: str | None = None) -> dict[str, Any] | None:
        target = phone or self.customer_phone
        return self.get_collection("agreements").find_one(
            {"business_id": self.business_id, "client_phone": target},
            sort=[("updated_at", -1)],
        )

    def latest_agreement(self) -> dict[str, Any] | None:
        return self.latest_agreement_for()

    def latest_change_order(self, agreement_id: str = "") -> dict[str, Any] | None:
        query: dict[str, Any] = {"business_id": self.business_id}
        if agreement_id:
            query["agreement_id"] = agreement_id
        return self.get_collection("change_orders").find_one(query, sort=[("updated_at", -1)])

    def provider_brief(self, phone: str | None = None) -> dict[str, Any]:
        result = self.modules["app.routes.api_dashboard"].business_client_brief(phone or self.customer_phone, self.business_user())
        self.record_step("provider_brief", bool(result.get("success")), "workspace brief fetched", kind="external_provider_workspace")
        return result

    def provider_reviews(self) -> dict[str, Any]:
        result = self.modules["app.routes.api_dashboard"].business_provider_reviews(self.business_user())
        self.record_step("provider_reviews", bool(result.get("success")), "provider review list fetched", kind="external_provider_workspace")
        return result

    def provider_change_order_decision(
        self,
        change_order_id: str,
        *,
        decision: str,
        message: str = "",
        terms: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload_cls = self.modules["app.routes.api_dashboard"].ProviderDecisionPayload
        payload = payload_cls(decision=decision, message=message, terms=terms or None)
        result = self.modules["app.routes.api_dashboard"].business_change_order_decision(
            change_order_id,
            payload,
            self.business_user(),
        )
        self.record_step(
            "provider_change_order_decision",
            bool(result.get("success")),
            decision,
            {"change_order_id": change_order_id},
            kind="external_provider_workspace",
        )
        return result

    def fetch_contract(self, agreement_id: str, token: str | None = None) -> dict[str, Any]:
        agreement = self.get_collection("agreements").find_one({"business_id": self.business_id, "agreement_id": agreement_id}) or {}
        resolved_token = token or str(((agreement.get("signing") or {}).get("token")) or "")
        result = self.modules["app.routes.contracts"].contract_detail(agreement_id, resolved_token)
        self.record_step("fetch_contract", bool(result.get("success")), agreement_id, kind="public_contract_route")
        return result

    def sign_contract(
        self,
        agreement_id: str,
        *,
        signer_name: str = "Sim Customer",
        token: str | None = None,
        signature_data_url: str = DEFAULT_SIGNATURE_DATA_URL,
    ) -> dict[str, Any]:
        agreement = self.get_collection("agreements").find_one({"business_id": self.business_id, "agreement_id": agreement_id}) or {}
        payload_cls = self.modules["app.routes.contracts"].ContractSignaturePayload
        payload = payload_cls(
            token=token or str(((agreement.get("signing") or {}).get("token")) or ""),
            signer_name=signer_name,
            signature_data_url=signature_data_url,
        )
        result = self.modules["app.routes.contracts"].sign_contract(agreement_id, payload)
        self.record_step("sign_contract", bool(result.get("success")), agreement_id, kind="public_contract_signature")
        return result

    def fetch_change_order(self, change_order_id: str, token: str | None = None) -> dict[str, Any]:
        row = self.get_collection("change_orders").find_one({"business_id": self.business_id, "change_order_id": change_order_id}) or {}
        resolved_token = token or str(row.get("token") or "")
        result = self.modules["app.routes.contracts"].change_order_detail(change_order_id, resolved_token)
        self.record_step("fetch_change_order", bool(result.get("success")), change_order_id, kind="public_change_order_route")
        return result

    def sign_change_order(
        self,
        change_order_id: str,
        *,
        signer_name: str = "Sim Customer",
        token: str | None = None,
        signature_data_url: str = DEFAULT_SIGNATURE_DATA_URL,
    ) -> dict[str, Any]:
        row = self.get_collection("change_orders").find_one({"business_id": self.business_id, "change_order_id": change_order_id}) or {}
        payload_cls = self.modules["app.routes.contracts"].ChangeOrderSignaturePayload
        payload = payload_cls(
            token=token or str(row.get("token") or ""),
            signer_name=signer_name,
            signature_data_url=signature_data_url,
        )
        result = self.modules["app.routes.contracts"].sign_public_change_order(change_order_id, payload)
        self.record_step(
            "sign_change_order",
            bool(result.get("success")),
            change_order_id,
            kind="public_change_order_signature",
        )
        return result

    def run_automation_cycle(self) -> None:
        automation = self.modules["app.services.intelligence.automation"]
        automation.detect_automation_events()
        automation.process_automation_events()
        automation.process_automation_feedback()
        automation.process_notification_retries()
        self.record_step("automation_cycle", True, "automation services executed", kind="scheduled_automation")

    def media_asset_count(self) -> int:
        return int(self.get_collection("media_assets").count_documents({"business_id": self.business_id, "phone": self.customer_phone}))

    def automation_count(self) -> int:
        return int(self.get_collection("automation_log").count_documents({"business_id": self.business_id, "phone": self.customer_phone}))

    def age_latest_agreement(self, *, minutes: int) -> None:
        agreement = self.latest_agreement()
        if not agreement:
            self.record_step("age_latest_agreement", False, "No agreement available to age.", kind="test_time_control")
            return
        self.age_documents(
            "agreements",
            {"business_id": self.business_id, "agreement_id": str(agreement.get("agreement_id") or "")},
            minutes=minutes,
            fields=("updated_at",),
        )

    def age_documents(self, collection_name: str, query: dict[str, Any], *, minutes: int = 0, hours: int = 0, days: int = 0, fields: Iterable[str] = ("updated_at",)) -> int:
        delta = timedelta(minutes=minutes, hours=hours, days=days)
        updated = 0
        collection = self.get_collection(collection_name)
        for stored in collection.docs:
            if not _matches_query(stored, query):
                continue
            for field in fields:
                value = _read_nested(stored, field)
                if isinstance(value, datetime):
                    _write_nested(stored, field, value - delta)
            updated += 1
        self.record_step(
            "age_documents",
            True,
            f"Aged {updated} document(s) in {collection_name} by {delta}.",
            {"collection": collection_name, "query": dict(query), "fields": list(fields)},
            kind="test_time_control",
        )
        return updated

    def conversation_state(self, phone: str | None = None) -> dict[str, Any]:
        return self.get_collection("conversation_state").find_one({"business_id": self.business_id, "phone": phone or self.customer_phone}) or {}

    def sales_session(self, phone: str | None = None) -> dict[str, Any]:
        return self.get_collection("sales_sessions").find_one({"business_id": self.business_id, "client_phone": phone or self.customer_phone}) or {}

    def outbound_messages_for(self, phone: str | None = None) -> list[dict[str, Any]]:
        target = phone or self.customer_phone
        return [row for row in list(self.fake_meta.outbound_messages if self.fake_meta else []) if not target or str(row.get("to") or "") == target]

    def agent_traces(self, phone: str | None = None) -> list[dict[str, Any]]:
        query: dict[str, Any] = {"business_id": self.business_id}
        if phone:
            query["phone"] = phone
        return list(self.get_collection("agent_traces").find(query).sort("created_at", -1).limit(50))

    def workspace_summary(self) -> dict[str, Any]:
        return self.modules["app.services.workspace"].get_workspace_summary(self.business_id)

    def workspace_conversation(self, phone: str | None = None) -> dict[str, Any]:
        return self.modules["app.services.workspace"].get_workspace_conversation(self.business_id, phone or self.customer_phone)

    def _transcript(self, phone: str | None = None) -> list[dict[str, Any]]:
        target = phone or self.customer_phone
        transcript: list[dict[str, Any]] = []
        for row in list(self.get_collection("chat_history").find({"business_id": self.business_id, "phone": target}).sort("created_at", 1)):
            transcript.append(
                {
                    "role": str(row.get("role") or ""),
                    "content": str(row.get("content") or ""),
                    "created_at": _iso(row.get("created_at")),
                    "source": "chat_history",
                }
            )
        for row in self.outbound_messages_for(target):
            transcript.append(
                {
                    "role": "assistant",
                    "content": str(row.get("text") or ""),
                    "created_at": str(row.get("created_at") or ""),
                    "source": "provider_outbound",
                }
            )
        transcript.sort(key=lambda item: str(item.get("created_at") or ""))
        return transcript

    def _agreement_snapshots(self) -> list[dict[str, Any]]:
        rows = list(self.get_collection("agreements").find({"business_id": self.business_id}).sort("updated_at", 1))
        snapshots: list[dict[str, Any]] = []
        for row in rows:
            contract_context = dict(row.get("contract_context") or {})
            readiness = dict(contract_context.get("readiness") or {})
            snapshots.append(
                {
                    "agreement_id": str(row.get("agreement_id") or ""),
                    "client_phone": str(row.get("client_phone") or ""),
                    "state": str(row.get("state") or ""),
                    "current_version": int(row.get("current_version") or 0),
                    "negotiation_rounds": int(row.get("negotiation_rounds") or 0),
                    "updated_at": _iso(row.get("updated_at")),
                    "signing": {
                        "contract_link": str((row.get("signing") or {}).get("contract_link") or ""),
                        "signed_at": _iso((row.get("signing") or {}).get("signed_at")),
                    },
                    "contract_readiness": {
                        "ready": bool(readiness.get("ready")),
                        "score": float(readiness.get("score") or 0.0),
                        "pending_items": list(readiness.get("pending_items") or []),
                        "risk_flags": list(readiness.get("risk_flags") or []),
                    },
                    "ambiguity_flags": list((contract_context.get("ambiguity_prevention") or {}).get("flags") or []),
                    "assumption_flags": list((contract_context.get("assumption_detection") or {}).get("flags") or []),
                    "evidence_summary": dict(row.get("evidence_summary") or {}),
                }
            )
        return snapshots

    def _insights(self) -> list[str]:
        insights: list[str] = []
        agreements = self._agreement_snapshots()
        if any(row.get("state") == "signed" for row in agreements):
            insights.append("At least one agreement progressed fully to signature inside the simulated environment.")
        if any(row.get("contract_readiness", {}).get("pending_items") for row in agreements):
            insights.append("The dispute-prevention layer blocked or delayed signature until open items were made explicit.")
        if self.get_collection("automation_log").count_documents({"business_id": self.business_id}):
            insights.append("Automation follow-up logic triggered outbound messages from the real automation service path.")
        if self.get_collection("change_orders").count_documents({"business_id": self.business_id, "status": "signed"}):
            insights.append("Post-sign change control worked through provider approval and digital signature rather than mutating the base agreement silently.")
        if not insights:
            insights.append("The simulation ran, but the selected scenarios did not produce strong conversion or dispute-prevention signals.")
        return insights

    def _step_kind_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for step in self.steps:
            counts[step.kind] = counts.get(step.kind, 0) + 1
        return counts

    def _agentic_assessment(self) -> dict[str, Any]:
        step_kind_counts = self._step_kind_counts()
        total_steps = len(self.steps)
        manual_interventions = step_kind_counts.get("manual_intervention", 0) + step_kind_counts.get("test_time_control", 0)
        production_like_actions = sum(
            step_kind_counts.get(kind, 0)
            for kind in (
                "external_customer",
                "external_provider_whatsapp",
                "external_provider_workspace",
                "public_contract_route",
                "public_contract_signature",
                "public_change_order_route",
                "public_change_order_signature",
                "scheduled_automation",
            )
        )
        production_like_ratio = round((production_like_actions / total_steps), 3) if total_steps else 0.0
        manual_ratio = round((manual_interventions / total_steps), 3) if total_steps else 0.0
        if manual_interventions == 0 and production_like_ratio >= 0.75:
            level = "high"
            summary = "The flow ran without operator tool injection and stayed close to a production interaction pattern."
        elif manual_interventions <= 2 and production_like_ratio >= 0.55:
            level = "medium"
            summary = "The flow is partially agentic, but still needed some operator-style help or test-time control."
        else:
            level = "low"
            summary = "The flow reached its outcome mainly because the harness injected manual tool steps or other non-production control."
        return {
            "level": level,
            "summary": summary,
            "total_steps": total_steps,
            "manual_interventions": manual_interventions,
            "manual_ratio": manual_ratio,
            "production_like_actions": production_like_actions,
            "production_like_ratio": production_like_ratio,
            "step_kind_counts": step_kind_counts,
            "agent_trace_count": len(self.agent_traces(self.customer_phone)),
            "planner_call_count": len(self.fake_llm.planner_calls),
            "llm_call_count": len(self.fake_llm.llm_calls),
            "outbound_message_count": len(list(self.fake_meta.outbound_messages if self.fake_meta else [])),
        }

    def collect_report(self, scenario_name: str, description: str = "") -> dict[str, Any]:
        agreements = self._agreement_snapshots()
        passed_assertions = sum(1 for row in self.assertions if row.passed)
        failed_assertions = len(self.assertions) - passed_assertions
        return {
            "scenario": scenario_name,
            "description": description,
            "generated_at": self.utcnow().isoformat(),
            "business": {
                "business_id": self.business_id,
                "name": self.business_name,
                "whatsapp_number": self.business_phone,
                "provider_phone": self.provider_phone,
            },
            "interfaces": {
                "session_label": self.session_label,
                **self.interface_store.paths_manifest(),
            },
            "assertions": [row.__dict__ for row in self.assertions],
            "assertion_summary": {
                "total": len(self.assertions),
                "passed": passed_assertions,
                "failed": failed_assertions,
            },
            "steps": [row.__dict__ for row in self.steps],
            "agreements": agreements,
            "change_orders": [
                {
                    "change_order_id": str(row.get("change_order_id") or ""),
                    "agreement_id": str(row.get("agreement_id") or ""),
                    "status": str(row.get("status") or ""),
                    "updated_at": _iso(row.get("updated_at")),
                    "contract_link": str(row.get("contract_link") or ""),
                }
                for row in list(self.get_collection("change_orders").find({"business_id": self.business_id}).sort("updated_at", 1))
            ],
            "workspace": {
                "summary": self.workspace_summary(),
                "conversation": self.workspace_conversation(),
            },
            "transcript": self._transcript(),
            "outbound_messages": list(self.fake_meta.outbound_messages if self.fake_meta else []),
            "automation": {
                "events": list(self.get_collection("automation_events").find({"business_id": self.business_id}).sort("created_at", 1)),
                "log": list(self.get_collection("automation_log").find({"business_id": self.business_id}).sort("created_at", 1)),
                "runs": list(self.get_collection("automation_runs").find({"business_id": self.business_id}).sort("created_at", 1)),
            },
            "llm": {
                "raw_calls": list(self.fake_llm.llm_calls),
                "planner_calls": list(self.fake_llm.planner_calls),
            },
            "activity": {
                "events": list(self.get_collection("interaction_events").find({"business_id": self.business_id}).sort("created_at", 1)),
                "agent_traces": self.agent_traces(self.customer_phone),
            },
            "agentic_assessment": self._agentic_assessment(),
            "collection_counts": {
                name: len(collection.docs)
                for name, collection in sorted(self.database.collections.items())
            },
            "insights": self._insights(),
        }

    def _sync_customer_state_from_agreement(self, agreement_id: str) -> None:
        agreement = self.get_collection("agreements").find_one({"business_id": self.business_id, "agreement_id": agreement_id}) or {}
        if not agreement:
            return
        memory_mod = importlib.import_module("app.services.agent.memory")
        agreement_mod = importlib.import_module("app.services.agreement")
        phone = str(agreement.get("client_phone") or self.customer_phone)
        state = memory_mod.get_state(phone, self.business_id)
        current_version = dict(agreement_mod.get_current_version(agreement_id) or {})
        terms = dict(current_version.get("terms") or {})
        contract_context = dict(agreement.get("contract_context") or {})
        agreement_state = str(agreement.get("state") or "")
        state["workflow"] = {
            **dict(state.get("workflow") or {}),
            "name": "agreement_lifecycle",
            "stage": agreement_state,
        }
        state["agreement_context"] = {
            **dict(state.get("agreement_context") or {}),
            "agreement_id": agreement_id,
            "client_phone": phone,
            "contractor_phone": str(agreement.get("contractor_phone") or ""),
            "phase": agreement_state,
            "state": agreement_state,
            "terms": terms,
            "contract_context": contract_context,
        }
        sales_session = dict(state.get("sales_session") or {})
        active_offer = dict(sales_session.get("active_offer") or {})
        state["sales_session"] = {
            **sales_session,
            "active_agreement_id": agreement_id,
            "provider_phone": str(agreement.get("contractor_phone") or ""),
            "current_focus": agreement_state or sales_session.get("current_focus") or "",
            "active_offer": {
                **active_offer,
                "terms": terms,
                "provider_approved": agreement_state in {"contractor_approved", "negotiation", "agreed", "confirmation_pending", "signed"},
                "presented_to_client": agreement_state in {"contractor_approved", "negotiation", "agreed", "confirmation_pending", "signed"},
                "client_status": agreement_state,
            },
            "contract_review": {
                "ready_for_signing": bool(((contract_context.get("readiness") or {}).get("ready"))),
                "pending_items": list(((contract_context.get("readiness") or {}).get("pending_items") or [])),
                "summary": str(contract_context.get("summary") or ""),
                "headline": str(((contract_context.get("client_brief") or {}).get("headline") or "")).strip(),
            },
        }
        state["last_agreement_id"] = agreement_id
        state["last_contractor_phone"] = str(agreement.get("contractor_phone") or "")
        memory_mod.persist_state(phone, self.business_id, state, "customer")

    def _dispatch_inbound_message(
        self,
        *,
        from_phone: str,
        text: str,
        message_type: str,
        attachment: dict[str, Any] | None = None,
    ) -> Any:
        request = SimulatedRequest(
            method="POST",
            payload=_make_meta_webhook_payload(
                from_phone=from_phone,
                to_phone=self.business_phone,
                text=text,
                message_id=_message_id("wamid.sim"),
                message_type=message_type,
                attachment=attachment,
            ),
            headers={"content-type": "application/json"},
        )
        return asyncio.run(self.modules["app.routes.whatsapp"].whatsapp_webhook(request))

    def _register_media_attachment(
        self,
        *,
        message_type: str,
        filename: str,
        content: bytes,
        caption: str,
        transcript: str,
        source_phone: str,
    ) -> dict[str, Any]:
        media_id = f"mid_{uuid.uuid4().hex[:12]}"
        mime_type = _guess_media_type(message_type, Path(filename))
        self.interface_store.register_media(
            media_id=media_id,
            mime_type=mime_type,
            filename=filename,
            content=content,
            caption=caption,
            transcript=transcript,
            label=f"{message_type.title()} received",
            source_phone=source_phone,
        )
        return {
            "media_id": media_id,
            "mime_type": mime_type,
            "caption": caption,
            "filename": filename,
            "voice": bool(message_type == "audio"),
        }


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "__dict__"):
        return dict(value.__dict__)
    return str(value)


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    if value in (None, ""):
        return None
    return str(value)


def _guess_media_type(message_type: str, path: Path) -> str:
    suffix = path.suffix.lower()
    if message_type == "image":
        return "image/svg+xml" if suffix == ".svg" else "image/png"
    if message_type == "audio":
        return "audio/ogg"
    if message_type == "document":
        return "text/plain" if suffix in {".txt", ".md"} else "application/pdf"
    return "application/octet-stream"


def _message_id(prefix: str = "wamid.sim") -> str:
    return f"{prefix}.{uuid.uuid4().hex[:12]}"


def _make_meta_webhook_payload(
    *,
    from_phone: str,
    to_phone: str,
    text: str,
    message_id: str,
    message_type: str = "text",
    profile_name: str = "SimLab User",
    attachment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_from = _meta_recipient(from_phone)
    normalized_to = _meta_recipient(to_phone)
    message_payload = {"from": normalized_from, "id": message_id, "type": message_type}
    attachment_payload = dict(attachment or {})
    if message_type == "text":
        message_payload["text"] = {"body": text}
    elif message_type in {"image", "audio", "video", "document", "sticker"}:
        message_payload[message_type] = {
            "id": str(attachment_payload.get("media_id") or ""),
            "mime_type": str(attachment_payload.get("mime_type") or ""),
            "caption": str(attachment_payload.get("caption") or text or ""),
            "filename": str(attachment_payload.get("filename") or ""),
            "voice": bool(attachment_payload.get("voice", False)),
        }
    elif message_type == "location":
        message_payload["location"] = {
            "latitude": attachment_payload.get("latitude"),
            "longitude": attachment_payload.get("longitude"),
            "name": str(attachment_payload.get("name") or ""),
            "address": str(attachment_payload.get("address") or ""),
        }
    elif message_type == "contacts":
        message_payload["contacts"] = list(attachment_payload.get("contacts") or [])
    elif message_type == "reaction":
        message_payload["reaction"] = {
            "message_id": str(attachment_payload.get("message_id") or ""),
            "emoji": str(attachment_payload.get("emoji") or ""),
        }
    else:
        message_payload[message_type] = attachment_payload
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "simlab-entry",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": normalized_to,
                                "phone_number_id": "simlab-phone-id",
                            },
                            "contacts": [{"wa_id": normalized_from, "profile": {"name": profile_name}}],
                            "messages": [message_payload],
                        },
                    }
                ],
            }
        ],
    }


def _meta_recipient(phone: str) -> str:
    normalized = str(phone or "").strip()
    if normalized.startswith("whatsapp:"):
        normalized = normalized.split(":", 1)[1]
    return normalized.lstrip("+")


def _read_nested(document: dict[str, Any], dotted_key: str) -> Any:
    current: Any = document
    for part in str(dotted_key).split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _write_nested(document: dict[str, Any], dotted_key: str, value: Any) -> None:
    parts = str(dotted_key).split(".")
    current = document
    for part in parts[:-1]:
        node = current.get(part)
        if not isinstance(node, dict):
            node = {}
            current[part] = node
        current = node
    current[parts[-1]] = value


def _matches_query(document: dict[str, Any], query: dict[str, Any]) -> bool:
    for key, expected in query.items():
        actual = _read_nested(document, key)
        if isinstance(expected, dict):
            if "$in" in expected and actual not in list(expected.get("$in") or []):
                return False
            if "$lte" in expected and (actual is None or actual > expected["$lte"]):
                return False
            if "$gte" in expected and (actual is None or actual < expected["$gte"]):
                return False
            if "$ne" in expected and actual == expected["$ne"]:
                return False
            continue
        if actual != expected:
            return False
    return True
