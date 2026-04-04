from __future__ import annotations

import asyncio
import json
import sys
import types
import unittest
import unittest.mock
from datetime import timedelta

if "fastapi" not in sys.modules:
    fastapi = types.ModuleType("fastapi")

    class _HTTPException(Exception):
        def __init__(self, status_code=500, detail=""):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    class _Response:
        def __init__(self, content="", media_type=None, status_code=200):
            self.headers = {}
            self.status_code = status_code
            self.content = content
            self.media_type = media_type

        def set_cookie(self, key, value, **kwargs):
            self.headers["set-cookie"] = f"{key}={value}; Path=/"

        def delete_cookie(self, key, **kwargs):
            self.headers["set-cookie"] = f"{key}=; Path=/"

    class _APIRouter:
        def __init__(self, *args, **kwargs):
            return None

        def get(self, *args, **kwargs):
            return lambda fn: fn

        post = put = delete = get

    fastapi.APIRouter = _APIRouter
    fastapi.HTTPException = _HTTPException
    fastapi.Request = object
    fastapi.Response = _Response
    fastapi.Cookie = lambda *args, **kwargs: None
    fastapi.Depends = lambda dependency=None: dependency
    fastapi.Form = lambda default="": default
    fastapi.Header = lambda default=None, **kwargs: default
    fastapi.Query = lambda default=None, **kwargs: default
    fastapi.status = types.SimpleNamespace(HTTP_400_BAD_REQUEST=400, HTTP_404_NOT_FOUND=404)
    sys.modules["fastapi"] = fastapi

if "pymongo" not in sys.modules:
    pymongo = types.ModuleType("pymongo")
    pymongo.MongoClient = object
    pymongo.ReturnDocument = types.SimpleNamespace(AFTER="after")
    sys.modules["pymongo"] = pymongo
    pymongo_collection = types.ModuleType("pymongo.collection")
    pymongo_collection.Collection = object
    sys.modules["pymongo.collection"] = pymongo_collection
    pymongo_database = types.ModuleType("pymongo.database")
    pymongo_database.Database = object
    sys.modules["pymongo.database"] = pymongo_database

if "pydantic" not in sys.modules:
    pydantic = types.ModuleType("pydantic")

    class _BaseModel:
        def __init__(self, **kwargs):
            for key, value in kwargs.items():
                setattr(self, key, value)

        def model_dump(self):
            return dict(self.__dict__)

    pydantic.BaseModel = _BaseModel
    pydantic.Field = lambda default=None, **kwargs: default
    sys.modules["pydantic"] = pydantic

from app.db.mongo import utc_now
from app.services.agent.main_agent import run_agent
from app.services.agent.memory import DEFAULT_STATE, update_goal_tracking
from app.services.agent.planner import decide_action_without_llm, deterministic_phase_action, route_by_phase
from app.services.agent.policy import analyze_message
from app.services.agent.tools import execute_tool


class _FakeCursor(list):
    def sort(self, field, direction=1):
        reverse = direction < 0
        return _FakeCursor(sorted(self, key=lambda row: row.get(field), reverse=reverse))

    def limit(self, count):
        return _FakeCursor(self[:count])


class _FakeCollection:
    def __init__(self) -> None:
        self.docs: list[dict] = []

    def insert_one(self, document: dict) -> None:
        self.docs.append(dict(document))

    def find(self, query: dict | None = None):
        query = query or {}
        return _FakeCursor([dict(row) for row in self.docs if _matches(row, query)])

    def find_one(self, query: dict, sort=None):
        rows = self.find(query)
        if sort:
            field, direction = sort[0]
            rows = rows.sort(field, direction)
        return rows[0] if rows else None

    def find_one_and_update(self, query: dict, update: dict, return_document=None):
        row = self.find_one(query)
        if not row:
            return None
        for stored in self.docs:
            if _matches(stored, query):
                _apply_update(stored, update)
                return dict(stored)
        return None

    def update_one(self, query: dict, update: dict, upsert: bool = False):
        for stored in self.docs:
            if _matches(stored, query):
                _apply_update(stored, update)
                return types.SimpleNamespace(upserted_id=None)
        if upsert:
            doc = {}
            for key, value in query.items():
                if not isinstance(value, dict):
                    doc[key] = value
            doc.update(update.get("$setOnInsert", {}))
            doc.update(update.get("$set", {}))
            self.docs.append(doc)
            return types.SimpleNamespace(upserted_id="upserted")
        return types.SimpleNamespace(upserted_id=None)

    def count_documents(self, query: dict, limit: int | None = None) -> int:
        count = len(self.find(query))
        return min(count, limit) if limit else count


def _matches(row: dict, query: dict) -> bool:
    for key, expected in query.items():
        actual = row.get(key)
        if isinstance(expected, dict):
            if "$in" in expected and actual not in expected["$in"]:
                return False
            if "$ne" in expected and actual == expected["$ne"]:
                return False
            if "$lte" in expected and not (actual <= expected["$lte"]):
                return False
            if "$gte" in expected and not (actual >= expected["$gte"]):
                return False
        elif actual != expected:
            return False
    return True


def _apply_update(stored: dict, update: dict) -> None:
    stored.update(update.get("$set", {}))
    for key, value in update.get("$inc", {}).items():
        stored[key] = int(stored.get(key) or 0) + int(value)


class WorkflowAgreementTests(unittest.TestCase):
    def setUp(self) -> None:
        import app.services.agreement as agreement_mod
        import app.services.change_orders as change_order_mod
        import app.services.contract_runtime as contract_mod
        import app.services.dispute_prevention as dispute_mod
        import app.services.agent.commercial_intelligence as commercial_mod
        import app.services.evidence_graph as evidence_mod
        import app.services.agent.responder as responder_mod
        import app.services.agent.tools as tools_mod
        import app.services.agent.memory as memory_mod
        import app.services.intelligence.analytics as analytics_mod
        import app.services.intelligence.automation as automation_mod

        self.collections = {
            "agreements": _FakeCollection(),
            "agreement_versions": _FakeCollection(),
            "negotiation_events": _FakeCollection(),
            "contractor_queue": _FakeCollection(),
            "change_orders": _FakeCollection(),
            "automation_events": _FakeCollection(),
            "automation_runs": _FakeCollection(),
            "automation_log": _FakeCollection(),
            "businesses": _FakeCollection(),
            "semantic_memory": _FakeCollection(),
            "conversation_summaries": _FakeCollection(),
            "chat_history": _FakeCollection(),
            "conversation_state": _FakeCollection(),
            "sales_sessions": _FakeCollection(),
            "customer_profiles": _FakeCollection(),
            "performance_metrics": _FakeCollection(),
            "agent_traces": _FakeCollection(),
            "interaction_events": _FakeCollection(),
            "tool_policy_stats": _FakeCollection(),
            "evidence_entries": _FakeCollection(),
            "media_assets": _FakeCollection(),
        }
        self.collections["businesses"].docs.append({"business_id": "biz_default", "whatsapp_number": "whatsapp:+919999999999", "name": "Contracts Co"})
        self._patches = [
            unittest.mock.patch.object(agreement_mod, "get_collection", side_effect=lambda name: self.collections[name]),
            unittest.mock.patch.object(change_order_mod, "get_collection", side_effect=lambda name: self.collections[name]),
            unittest.mock.patch.object(contract_mod, "get_collection", side_effect=lambda name: self.collections[name]),
            unittest.mock.patch.object(evidence_mod, "get_collection", side_effect=lambda name: self.collections[name]),
            unittest.mock.patch.object(tools_mod, "get_collection", side_effect=lambda name: self.collections[name]),
            unittest.mock.patch.object(memory_mod, "get_collection", side_effect=lambda name: self.collections[name]),
            unittest.mock.patch.object(analytics_mod, "get_collection", side_effect=lambda name: self.collections[name]),
            unittest.mock.patch.object(automation_mod, "get_collection", side_effect=lambda name: self.collections[name]),
            unittest.mock.patch.object(commercial_mod, "call_llm", side_effect=RuntimeError("llm unavailable in unit test")),
            unittest.mock.patch.object(dispute_mod, "call_llm", side_effect=RuntimeError("llm unavailable in unit test")),
            unittest.mock.patch.object(evidence_mod, "call_llm", side_effect=RuntimeError("llm unavailable in unit test")),
            unittest.mock.patch.object(responder_mod, "call_llm", side_effect=RuntimeError("llm unavailable in unit test")),
            unittest.mock.patch.object(automation_mod, "call_llm", side_effect=RuntimeError("llm unavailable in unit test")),
            unittest.mock.patch.object(tools_mod, "send_whatsapp_message", return_value={"success": True, "message_id": "wamid.1"}),
            unittest.mock.patch.object(tools_mod, "get_business_profile", return_value={"business_id": "biz_default", "name": "Contracts Co", "business_type": "services", "whatsapp_number": "whatsapp:+919999999999", "vendor_phone": "whatsapp:+922222222222", "default_offers": []}),
            unittest.mock.patch.object(contract_mod, "get_business_profile", return_value={"business_id": "biz_default", "name": "Contracts Co", "business_type": "services", "whatsapp_number": "whatsapp:+919999999999", "vendor_phone": "whatsapp:+922222222222", "default_offers": []}),
            unittest.mock.patch.object(tools_mod, "record_event", lambda *args, **kwargs: None),
            unittest.mock.patch.object(tools_mod, "record_tool_outcome", lambda *args, **kwargs: None),
            unittest.mock.patch.object(tools_mod, "update_learning_profile", lambda *args, **kwargs: None),
            unittest.mock.patch.object(memory_mod, "get_customer_profile", return_value={"segment": "new"}),
            unittest.mock.patch.object(memory_mod, "get_learning_profile", return_value={}),
            unittest.mock.patch.object(memory_mod, "recent_events", return_value=[]),
            unittest.mock.patch.object(memory_mod, "generate_insights", return_value=[]),
            unittest.mock.patch.object(memory_mod, "retrieve", return_value=[]),
            unittest.mock.patch.object(memory_mod, "get_business_profile", return_value={"name": "Contracts Co", "business_type": "services"}),
        ]
        for patcher in self._patches:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in reversed(self._patches):
            patcher.stop()

    def _create_draft(self) -> str:
        observation = execute_tool(
            "create_agreement_draft",
            {
                "client_phone": "whatsapp:+911111111111",
                "contractor_phone": "whatsapp:+922222222222",
                "terms": {"scope_of_work": "Paint two rooms", "price": 12000, "timeline": "3 days", "conditions": ["Paint included"]},
            },
            state={"workflow": {}, "agreement_context": {}, "last_agreement_id": ""},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertTrue(observation.ok)
        self.assertEqual(observation.data["state"], "draft_created")
        return observation.data["agreement_id"]

    def test_invalid_transition_blocked(self) -> None:
        agreement_id = self._create_draft()
        observation = execute_tool(
            "confirm_agreement",
            {"agreement_id": agreement_id, "confirmation_text": "YES"},
            state={"last_agreement_id": agreement_id, "workflow": {"stage": "draft_created"}, "agreement_context": {"state": "draft_created"}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertFalse(observation.ok)
        self.assertIn("not allowed", observation.error.lower())

    def test_contractor_timeout_expires_agreement(self) -> None:
        import app.services.intelligence.automation as automation_mod

        agreement_id = self._create_draft()
        execute_tool(
            "send_to_contractor_for_approval",
            {"agreement_id": agreement_id},
            state={"last_agreement_id": agreement_id, "workflow": {"stage": "draft_created"}, "agreement_context": {"state": "draft_created"}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.collections["contractor_queue"].docs[0]["created_at"] = utc_now() - timedelta(minutes=30)
        self.collections["contractor_queue"].docs[0]["expires_at"] = utc_now() - timedelta(minutes=1)
        automation_mod._detect_contractor_waiting("biz_default")
        self.assertEqual(self.collections["agreements"].docs[0]["state"], "expired")
        self.assertEqual(self.collections["contractor_queue"].docs[0]["status"], "expired")

    def test_negotiation_diff_stored_on_version(self) -> None:
        agreement_id = self._create_draft()
        execute_tool(
            "send_to_contractor_for_approval",
            {"agreement_id": agreement_id},
            state={"last_agreement_id": agreement_id, "workflow": {"stage": "draft_created"}, "agreement_context": {"state": "draft_created"}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        execute_tool(
            "contractor_approve",
            {"agreement_id": agreement_id},
            state={"last_agreement_id": agreement_id, "workflow": {"stage": "pending_contractor"}, "agreement_context": {"state": "pending_contractor"}},
            user={"phone": "whatsapp:+922222222222", "role": "vendor", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        update = execute_tool(
            "update_agreement_terms",
            {"agreement_id": agreement_id, "terms": {"scope_of_work": "Paint three rooms", "price": 15000, "timeline": "4 days", "conditions": ["Paint included"]}},
            state={"last_agreement_id": agreement_id, "workflow": {"stage": "contractor_approved"}, "agreement_context": {"state": "contractor_approved"}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertTrue(update.ok)
        latest_version = self.collections["agreement_versions"].docs[-1]
        self.assertEqual(latest_version["metadata"]["diff"]["price"]["to"], 15000)
        self.assertEqual(self.collections["agreements"].docs[0]["state"], "negotiation")

    def test_workflow_consistency_through_signing(self) -> None:
        agreement_id = self._create_draft()
        execute_tool("send_to_contractor_for_approval", {"agreement_id": agreement_id}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "draft_created"}, "agreement_context": {"state": "draft_created"}}, user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"}, style="english", memory={})
        execute_tool("contractor_approve", {"agreement_id": agreement_id}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "pending_contractor"}, "agreement_context": {"state": "pending_contractor"}}, user={"phone": "whatsapp:+922222222222", "role": "vendor", "business_id": "biz_default"}, style="english", memory={})
        execute_tool("record_negotiation_event", {"agreement_id": agreement_id, "message": "All good, keep the same terms.", "structured_changes": {"conditions": ["All good"]}, "sender": "client"}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "contractor_approved"}, "agreement_context": {"state": "contractor_approved"}}, user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"}, style="english", memory={})
        self.collections["agreements"].docs[0]["state"] = "agreed"
        confirm = execute_tool("confirm_agreement", {"agreement_id": agreement_id, "confirmation_text": "YES"}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "agreed"}, "agreement_context": {"state": "agreed"}}, user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"}, style="english", memory={})
        finalize = execute_tool("finalize_contract", {"agreement_id": agreement_id, "otp_verified": True}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "confirmation_pending"}, "agreement_context": {"state": "confirmation_pending"}}, user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"}, style="english", memory={})
        self.assertTrue(confirm.ok)
        self.assertTrue(finalize.ok)
        self.assertEqual(self.collections["agreements"].docs[0]["state"], "signed")

    def test_confirmation_waits_for_contract_readiness(self) -> None:
        draft = execute_tool(
            "create_agreement_draft",
            {
                "client_phone": "whatsapp:+911111111111",
                "contractor_phone": "whatsapp:+922222222222",
                "terms": {"scope_of_work": "Repair the leaking sink", "price": 4500, "timeline": "soon"},
            },
            state={"workflow": {}, "agreement_context": {}, "last_agreement_id": ""},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        agreement_id = draft.data["agreement_id"]
        execute_tool("send_to_contractor_for_approval", {"agreement_id": agreement_id}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "draft_created"}, "agreement_context": {"state": "draft_created"}}, user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"}, style="english", memory={})
        execute_tool("contractor_approve", {"agreement_id": agreement_id}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "pending_contractor"}, "agreement_context": {"state": "pending_contractor"}}, user={"phone": "whatsapp:+922222222222", "role": "vendor", "business_id": "biz_default"}, style="english", memory={})
        confirm = execute_tool("confirm_agreement", {"agreement_id": agreement_id, "confirmation_text": "YES"}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "contractor_approved"}, "agreement_context": {"state": "contractor_approved"}}, user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"}, style="english", memory={})
        self.assertTrue(confirm.ok)
        self.assertFalse(confirm.data["ready_for_signing"])
        self.assertEqual(self.collections["agreements"].docs[0]["state"], "contractor_approved")

    def test_contract_context_flags_ambiguity_and_assumptions(self) -> None:
        draft = execute_tool(
            "create_agreement_draft",
            {
                "client_phone": "whatsapp:+911111111111",
                "contractor_phone": "whatsapp:+922222222222",
                "terms": {"scope_of_work": "Repair", "price": 4500, "timeline": "soon"},
            },
            state={"workflow": {}, "agreement_context": {}, "last_agreement_id": ""},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertTrue(draft.ok)
        self.assertTrue(draft.data["contract_context"]["ambiguity_prevention"]["flags"])
        self.assertTrue(draft.data["contract_context"]["assumption_detection"]["flags"])

    def test_confirmation_message_mentions_ambiguity_and_assumptions(self) -> None:
        draft = execute_tool(
            "create_agreement_draft",
            {
                "client_phone": "whatsapp:+911111111111",
                "contractor_phone": "whatsapp:+922222222222",
                "terms": {"scope_of_work": "Repair", "price": 4500, "timeline": "soon"},
            },
            state={"workflow": {}, "agreement_context": {}, "last_agreement_id": ""},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        agreement_id = draft.data["agreement_id"]
        execute_tool("send_to_contractor_for_approval", {"agreement_id": agreement_id}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "draft_created"}, "agreement_context": {"state": "draft_created"}}, user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"}, style="english", memory={})
        execute_tool("contractor_approve", {"agreement_id": agreement_id}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "pending_contractor"}, "agreement_context": {"state": "pending_contractor"}}, user={"phone": "whatsapp:+922222222222", "role": "vendor", "business_id": "biz_default"}, style="english", memory={})
        confirm = execute_tool("confirm_agreement", {"agreement_id": agreement_id, "confirmation_text": "YES"}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "contractor_approved"}, "agreement_context": {"state": "contractor_approved"}}, user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"}, style="english", memory={})
        self.assertTrue(confirm.ok)
        self.assertIn("ambiguity", confirm.message.lower())
        self.assertIn("assumptions", confirm.message.lower())

    def test_confirmation_creates_contract_window_link(self) -> None:
        draft = execute_tool(
            "create_agreement_draft",
            {
                "client_phone": "whatsapp:+911111111111",
                "contractor_phone": "whatsapp:+922222222222",
                "terms": {
                    "scope_of_work": "Paint the living room and one bedroom walls with two coats of emulsion paint.",
                    "price": 12000,
                    "timeline": "3 days",
                    "conditions": ["Paint and labour included", "Client provides site access between 9am and 6pm"],
                    "materials": ["Provider supplies paint and tools"],
                    "payment_terms": ["50% advance and 50% on completion"],
                    "exclusions": ["Ceiling repair"],
                    "client_responsibilities": ["Client provides site access between 9am and 6pm"],
                },
            },
            state={"workflow": {}, "agreement_context": {}, "last_agreement_id": ""},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        agreement_id = draft.data["agreement_id"]
        execute_tool("send_to_contractor_for_approval", {"agreement_id": agreement_id}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "draft_created"}, "agreement_context": {"state": "draft_created"}}, user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"}, style="english", memory={})
        execute_tool("contractor_approve", {"agreement_id": agreement_id}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "pending_contractor"}, "agreement_context": {"state": "pending_contractor"}}, user={"phone": "whatsapp:+922222222222", "role": "vendor", "business_id": "biz_default"}, style="english", memory={})
        self.collections["agreements"].docs[0]["state"] = "agreed"
        confirm = execute_tool("confirm_agreement", {"agreement_id": agreement_id, "confirmation_text": "YES"}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "agreed"}, "agreement_context": {"state": "agreed"}}, user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"}, style="english", memory={})
        self.assertTrue(confirm.ok)
        self.assertIn("/contract/", confirm.data["contract_link"])
        self.assertTrue(self.collections["agreements"].docs[0]["signing"]["token"])

    def test_finalize_requires_signature_without_otp_override(self) -> None:
        agreement_id = self._create_draft()
        execute_tool("send_to_contractor_for_approval", {"agreement_id": agreement_id}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "draft_created"}, "agreement_context": {"state": "draft_created"}}, user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"}, style="english", memory={})
        execute_tool("contractor_approve", {"agreement_id": agreement_id}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "pending_contractor"}, "agreement_context": {"state": "pending_contractor"}}, user={"phone": "whatsapp:+922222222222", "role": "vendor", "business_id": "biz_default"}, style="english", memory={})
        self.collections["agreements"].docs[0]["state"] = "confirmation_pending"
        self.collections["agreements"].docs[0]["signing"] = {"contract_link": "http://localhost:3000/contract/demo?token=abc"}
        finalize = execute_tool("finalize_contract", {"agreement_id": agreement_id}, state={"last_agreement_id": agreement_id, "workflow": {"stage": "confirmation_pending"}, "agreement_context": {"state": "confirmation_pending"}}, user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"}, style="english", memory={})
        self.assertFalse(finalize.ok)
        self.assertIn("digital signature", finalize.error.lower())

    def test_post_sign_change_order_is_created(self) -> None:
        agreement_id = self._create_draft()
        self.collections["agreements"].docs[0]["state"] = "signed"
        self.collections["agreements"].docs[0]["signing"] = {"signed_at": utc_now()}
        observation = execute_tool(
            "create_change_order",
            {
                "agreement_id": agreement_id,
                "message": "Please add terrace waterproofing for Rs 8000 extra.",
                "structured_changes": {"scope_of_work": "Add terrace waterproofing", "price": 8000},
                "sender": "client",
            },
            state={"last_agreement_id": agreement_id, "workflow": {"stage": "signed"}, "agreement_context": {"state": "signed"}, "sales_session": {}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertTrue(observation.ok)
        self.assertEqual(self.collections["change_orders"].docs[0]["status"], "pending_provider")

    def test_policy_detects_negotiation(self) -> None:
        analysis = analyze_message("Can you change the price and timeline?", user={"role": "customer"}, state={"workflow": {}, "agreement_context": {"state": "contractor_approved"}}, learning_profile={})
        self.assertEqual(analysis["intent"], "negotiation")

    def test_route_by_phase_uses_workflow_state(self) -> None:
        decision = route_by_phase("confirmation_pending", "signed", {"last_agreement_id": "agr_1"}, {"probable_yes": False})
        self.assertEqual(decision.action, "finalize_contract")

    def test_route_by_phase_allows_question_without_breaking_flow(self) -> None:
        decision = route_by_phase(
            "negotiation",
            "How does the warranty work on this service?",
            {"last_agreement_id": "agr_1", "sales_session": {"active_offer": {"provider_approved": True, "presented_to_client": True}}},
            {"asks_question": True, "transactional_intent": False, "provider_message": False, "wants_signature": False},
        )
        self.assertIsNone(decision)

    def test_deterministic_phase_action_allows_question_without_breaking_flow(self) -> None:
        decision = deterministic_phase_action(
            "negotiation",
            "How does the warranty work on this service?",
            {
                "last_agreement_id": "agr_1",
                "sales_session": {
                    "active_offer": {"provider_approved": True, "presented_to_client": True},
                    "contract_review": {"pending_items": ["Clarify warranty scope"], "ready_for_signing": False},
                },
            },
            {"asks_question": True, "transactional_intent": False, "provider_message": False, "wants_signature": False},
            user={"phone": "whatsapp:+911111111111", "role": "customer"},
        )
        self.assertIsNone(decision)

    def test_goal_tracking_completes_on_finalize(self) -> None:
        state = dict(DEFAULT_STATE)
        tracking = update_goal_tracking(state, intent="confirmation_pending", user_message="otp")
        updated = update_goal_tracking({"goal_tracking": tracking}, intent="confirmation_pending", user_message="otp", observation={"tool": "finalize_contract", "ok": True})
        self.assertEqual(updated["status"], "completed")

    def test_deterministic_fallback_uses_followup_tool(self) -> None:
        decision = decide_action_without_llm("followup", {"stage": "confirmation_pending"}, "later", state={"last_agreement_id": "agr_1"}, analysis={"phase": "followup"})
        self.assertEqual(decision.action, "schedule_followup")

    def test_deterministic_draft_extracts_extended_contract_terms(self) -> None:
        decision = deterministic_phase_action(
            "discovery",
            "Need wall painting for Rs 12000 in 3 days. 50% advance. Client provides site access. Exclude ceiling work. 7 day warranty.",
            {"workflow": {}, "agreement_context": {}, "sales_session": {}, "phone": "whatsapp:+911111111111"},
            {
                "asks_pricing": True,
                "counter_offer": False,
                "buying_signal": True,
                "probable_followup": False,
                "probable_yes": False,
                "provider_message": False,
                "transactional_intent": True,
                "phase": "discovery",
            },
            user={"phone": "whatsapp:+911111111111", "role": "customer"},
        )
        self.assertEqual(decision.action, "create_agreement_draft")
        terms = decision.arguments["terms"]
        self.assertEqual(terms["price"], 12000.0)
        self.assertEqual(terms["timeline"], "3 days")
        self.assertTrue(terms["payment_terms"])
        self.assertTrue(terms["client_responsibilities"])
        self.assertTrue(terms["exclusions"])
        self.assertTrue(terms["warranty"])

    def test_default_offer_matching_prefers_relevant_offer(self) -> None:
        import app.services.agent.tools as tools_mod

        tools_mod.get_business_profile.return_value = {
            "business_id": "biz_default",
            "name": "Contracts Co",
            "business_type": "services",
            "whatsapp_number": "whatsapp:+919999999999",
            "vendor_phone": "whatsapp:+922222222222",
            "default_offers": [
                {"offer_id": "paint", "title": "Painting package", "summary": "Wall painting", "scope_of_work": "Paint two rooms", "price": 18000, "timeline": "4 days", "conditions": [], "active": True},
                {"offer_id": "clean", "title": "Deep cleaning package", "summary": "Apartment deep cleaning", "scope_of_work": "Deep clean a 2 bedroom apartment", "price": 6500, "timeline": "1 day", "conditions": [], "active": True},
            ],
        }
        observation = execute_tool(
            "create_agreement_draft",
            {
                "client_phone": "whatsapp:+911111111111",
                "contractor_phone": "whatsapp:+922222222222",
                "terms": {"scope_of_work": "Need deep cleaning for a 2 bedroom apartment", "timeline": "1 day", "price": 6000},
                "raw_message": "Need deep cleaning for a 2 bedroom apartment around 6000 in 1 day",
            },
            state={"workflow": {}, "agreement_context": {}, "last_agreement_id": ""},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertTrue(observation.ok)
        self.assertEqual(observation.data["default_offer"]["offer_id"], "clean")

    def test_vendor_counteroffer_updates_terms_from_freeform_message(self) -> None:
        agreement_id = self._create_draft()
        execute_tool(
            "record_negotiation_event",
            {
                "agreement_id": agreement_id,
                "message": "We can do this for Rs 15000 in 4 days with 50% advance. Exclude ceiling repairs. Client provides site access. 7 day warranty.",
                "structured_changes": {},
                "sender": "vendor",
            },
            state={"last_agreement_id": agreement_id, "workflow": {"stage": "pending_contractor"}, "agreement_context": {"state": "pending_contractor"}},
            user={"phone": "whatsapp:+922222222222", "role": "vendor", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        latest_version = self.collections["agreement_versions"].docs[-1]
        self.assertEqual(float(latest_version["terms"]["price"]), 15000.0)
        self.assertEqual(latest_version["terms"]["timeline"], "4 days")
        self.assertTrue(latest_version["terms"]["payment_terms"])
        self.assertTrue(latest_version["terms"]["exclusions"])
        self.assertTrue(latest_version["terms"]["client_responsibilities"])
        self.assertTrue(latest_version["terms"]["warranty"])

    def test_llm_offer_selection_is_used_when_available(self) -> None:
        import app.services.agent.commercial_intelligence as commercial_mod
        import app.services.agent.tools as tools_mod

        tools_mod.get_business_profile.return_value = {
            "business_id": "biz_default",
            "name": "Contracts Co",
            "business_type": "services",
            "whatsapp_number": "whatsapp:+919999999999",
            "vendor_phone": "whatsapp:+922222222222",
            "default_offers": [
                {"offer_id": "paint", "title": "Painting package", "summary": "Wall painting", "scope_of_work": "Paint two rooms", "price": 18000, "timeline": "4 days", "conditions": [], "active": True},
                {"offer_id": "clean", "title": "Deep cleaning package", "summary": "Apartment deep cleaning", "scope_of_work": "Deep clean a 2 bedroom apartment", "price": 6500, "timeline": "1 day", "conditions": [], "active": True},
            ],
        }
        with unittest.mock.patch.object(commercial_mod, "call_llm", return_value='{"offer_id":"paint","reason":"Best fit for the request","confidence":0.92}'):
            observation = execute_tool(
                "create_agreement_draft",
                {
                    "client_phone": "whatsapp:+911111111111",
                    "contractor_phone": "whatsapp:+922222222222",
                    "terms": {"scope_of_work": "Need apartment work", "timeline": "soon", "price": 12000},
                    "raw_message": "Need apartment work",
                },
                state={"workflow": {}, "agreement_context": {}, "last_agreement_id": "", "sales_session": {}},
                user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
                style="english",
                memory={},
            )
        self.assertEqual(observation.data["default_offer"]["offer_id"], "paint")
        self.assertEqual(observation.data["default_offer"]["selection_mode"], "llm")

    def test_llm_provider_decision_is_used_when_available(self) -> None:
        import app.services.agent.commercial_intelligence as commercial_mod

        agreement_id = self._create_draft()
        with unittest.mock.patch.object(
            commercial_mod,
            "call_llm",
            return_value='{"decision":"counter","price":17500,"timeline":"5 days","scope_of_work":"","conditions":["50% advance"],"notes":"Counter with revised timing","confidence":0.95}',
        ):
            execute_tool(
                "record_negotiation_event",
                {
                    "agreement_id": agreement_id,
                    "message": "We can do 17500 in 5 days with 50% advance.",
                    "structured_changes": {},
                    "sender": "vendor",
                },
                state={"last_agreement_id": agreement_id, "workflow": {"stage": "pending_contractor"}, "agreement_context": {"state": "pending_contractor"}, "sales_session": {}},
                user={"phone": "whatsapp:+922222222222", "role": "vendor", "business_id": "biz_default"},
                style="english",
                memory={"history": []},
            )
        latest_version = self.collections["agreement_versions"].docs[-1]
        self.assertEqual(float(latest_version["terms"]["price"]), 17500.0)
        self.assertEqual(latest_version["terms"]["timeline"], "5 days")

    def test_default_offer_fills_blank_price_and_timeline_placeholders(self) -> None:
        import app.services.agent.tools as tools_mod

        tools_mod.get_business_profile.return_value = {
            "business_id": "biz_default",
            "name": "Contracts Co",
            "business_type": "services",
            "whatsapp_number": "whatsapp:+919999999999",
            "vendor_phone": "whatsapp:+922222222222",
            "default_offers": [
                {
                    "offer_id": "plumbing",
                    "title": "Plumbing repair visit",
                    "summary": "Leak inspection and repair",
                    "scope_of_work": "Inspect plumbing issue, replace damaged joint or fitting, and test for leaks.",
                    "price": 4500,
                    "timeline": "1 day",
                    "conditions": ["Parts outside normal fittings are extra"],
                    "client_responsibilities": ["Client provides water shutoff access"],
                    "active": True,
                }
            ],
        }
        observation = execute_tool(
            "create_agreement_draft",
            {
                "client_phone": "whatsapp:+911111111111",
                "contractor_phone": "whatsapp:+922222222222",
                "terms": {"scope_of_work": "Kitchen sink leak", "price": 0.0, "timeline": "urgent"},
                "raw_message": "Kitchen sink leak urgent. Quote parayamo?",
            },
            state={"workflow": {}, "agreement_context": {}, "last_agreement_id": "", "sales_session": {}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertTrue(observation.ok)
        self.assertEqual(float(observation.data["terms"]["price"]), 4500.0)
        self.assertEqual(observation.data["terms"]["timeline"], "urgent")
        self.assertEqual(observation.data["terms"]["client_responsibilities"], ["Client provides water shutoff access"])

    def test_contractor_approve_merges_terms_from_provider_message(self) -> None:
        draft = execute_tool(
            "create_agreement_draft",
            {
                "client_phone": "whatsapp:+911111111111",
                "contractor_phone": "whatsapp:+922222222222",
                "terms": {"scope_of_work": "Kitchen sink leak", "price": 0.0, "timeline": "urgent"},
            },
            state={"workflow": {}, "agreement_context": {}, "last_agreement_id": "", "sales_session": {}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        agreement_id = draft.data["agreement_id"]
        observation = execute_tool(
            "contractor_approve",
            {
                "agreement_id": agreement_id,
                "raw_message": "Approved. Standard leak repair visit for Rs 4500 in 1 day. Tile work excluded. 50% advance on arrival.",
            },
            state={"last_agreement_id": agreement_id, "workflow": {"stage": "pending_contractor"}, "agreement_context": {"state": "pending_contractor"}, "sales_session": {}},
            user={"phone": "whatsapp:+922222222222", "role": "vendor", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertTrue(observation.ok)
        latest_version = self.collections["agreement_versions"].docs[-1]
        self.assertEqual(latest_version["terms"]["scope_of_work"], "Standard leak repair visit for Rs 4500 in 1 day")
        self.assertEqual(float(latest_version["terms"]["price"]), 4500.0)
        self.assertEqual(latest_version["terms"]["timeline"], "1 day")
        self.assertTrue(latest_version["terms"]["exclusions"])
        self.assertTrue(latest_version["terms"]["conditions"])

    def test_contractor_approve_does_not_replace_scope_with_included(self) -> None:
        draft = execute_tool(
            "create_agreement_draft",
            {
                "client_phone": "whatsapp:+911111111111",
                "contractor_phone": "whatsapp:+922222222222",
                "terms": {
                    "scope_of_work": "Paint two rooms with standard wall preparation and two coats of paint.",
                    "price": 18000,
                    "timeline": "3 days",
                    "payment_terms": ["50% advance and 50% on completion"],
                    "exclusions": ["Ceiling repair"],
                    "client_responsibilities": ["Provide site access during the day"],
                },
            },
            state={"workflow": {}, "agreement_context": {}, "last_agreement_id": "", "sales_session": {}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        agreement_id = draft.data["agreement_id"]
        observation = execute_tool(
            "contractor_approve",
            {
                "agreement_id": agreement_id,
                "raw_message": "Approved as proposed. Paint and labour included.",
            },
            state={"last_agreement_id": agreement_id, "workflow": {"stage": "pending_contractor"}, "agreement_context": {"state": "pending_contractor"}, "sales_session": {}},
            user={"phone": "whatsapp:+922222222222", "role": "vendor", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertTrue(observation.ok)
        latest_version = self.collections["agreement_versions"].docs[-1]
        self.assertEqual(
            latest_version["terms"]["scope_of_work"],
            "Paint two rooms with standard wall preparation and two coats of paint.",
        )

    def test_confirm_agreement_enriches_missing_autonomous_terms_without_llm(self) -> None:
        draft = execute_tool(
            "create_agreement_draft",
            {
                "client_phone": "whatsapp:+911111111111",
                "contractor_phone": "whatsapp:+922222222222",
                "terms": {
                    "scope_of_work": "Repair the kitchen sink leak and replace the damaged pipe joint.",
                    "price": 4500,
                    "timeline": "1 day",
                },
            },
            state={"workflow": {}, "agreement_context": {}, "last_agreement_id": "", "sales_session": {}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        agreement_id = draft.data["agreement_id"]
        execute_tool(
            "contractor_approve",
            {"agreement_id": agreement_id, "raw_message": "Approved. Standard leak repair visit for Rs 4500 in 1 day. Tile work excluded."},
            state={"last_agreement_id": agreement_id, "workflow": {"stage": "pending_contractor"}, "agreement_context": {"state": "pending_contractor"}, "sales_session": {}},
            user={"phone": "whatsapp:+922222222222", "role": "vendor", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.collections["agreements"].docs[0]["state"] = "agreed"
        confirm = execute_tool(
            "confirm_agreement",
            {"agreement_id": agreement_id, "confirmation_text": "YES", "raw_message": "Yes, send the contract."},
            state={"last_agreement_id": agreement_id, "workflow": {"stage": "agreed"}, "agreement_context": {"state": "agreed"}, "sales_session": {}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertTrue(confirm.ok)
        self.assertTrue(confirm.data["contract_context"]["readiness"]["ready"])
        latest_version = self.collections["agreement_versions"].docs[-1]
        self.assertTrue(latest_version["terms"]["payment_terms"])
        self.assertTrue(latest_version["terms"]["client_responsibilities"])
        self.assertTrue(latest_version["terms"]["exclusions"])

    def test_agent_run_returns_signed_reply(self) -> None:
        import app.services.agent.main_agent as main_mod

        with unittest.mock.patch.object(main_mod, "execute_tool", return_value=main_mod.ToolObservation(tool="finalize_contract", ok=True, message="Contract finalized and signed.", data={"agreement_id": "agr_1"}, state_patch={"workflow": {"stage": "signed"}})):
            with unittest.mock.patch.object(main_mod, "choose_next_action", return_value=main_mod.PlannerDecision(action="finalize_contract", arguments={"agreement_id": "agr_1"}, confidence=0.9)):
                result = asyncio.run(
                    run_agent(
                        user_message="signed",
                        user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
                        state={"workflow": {"name": "agreement_lifecycle", "stage": "confirmation_pending"}, "agreement_context": {"agreement_id": "agr_1", "state": "confirmation_pending"}, "goal_tracking": {}},
                        memory_payload={"style": "english"},
                        profile={},
                        learning_profile={},
                        style="english",
                    )
                )
        self.assertEqual(result.reply, "Contract finalized and signed.")

    def test_planner_prompt_compacts_memory_and_filters_low_signal_media(self) -> None:
        import app.services.agent.prompts as prompts_mod

        messages = prompts_mod.build_planner_messages(
            user_message="Need a quote for kitchen repair. Need a quote for kitchen repair.",
            user={"role": "customer", "phone": "whatsapp:+911111111111", "business_id": "biz_default"},
            memory={
                "summary": {"summary": "Kitchen leak issue", "preferences": ["urgent"], "top_intents": ["quote"]},
                "profile": {"segment": "new"},
                "learning": {"last_intent": "discovery"},
                "state": {"workflow": {"stage": "discovery"}},
                "history": [
                    {"role": "user", "content": "Need kitchen repair urgently. Need kitchen repair urgently."},
                    {"role": "assistant", "content": "Sure, sharing options now."},
                ],
                "business": {
                    "name": "Contracts Co",
                    "type": "services",
                    "description": "General home services",
                    "business_logic": "Quote carefully and avoid ambiguous scope.",
                    "sales_persona": "Direct and practical",
                    "default_offers": [
                        {"offer_id": "paint", "title": "Painting", "summary": "Wall paint", "price": 12000, "timeline": "3 days"},
                        {"offer_id": "repair", "title": "Repair", "summary": "Kitchen repair", "price": 4500, "timeline": "1 day"},
                        {"offer_id": "clean", "title": "Cleaning", "summary": "Deep cleaning", "price": 3000, "timeline": "1 day"},
                        {"offer_id": "extra", "title": "Extra", "summary": "Should be trimmed", "price": 9999, "timeline": "2 days"},
                    ],
                },
                "client_intelligence": {"requirements": {"service_needed": "Kitchen repair", "media_context": ["Cabinet hinge damaged"]}},
                "semantic_context": [{"kind": "goal", "text": "Customer wants a quick repair visit", "score": 0.8}],
                "recent_events": [{"kind": "incoming_message", "payload": {"message": "hello"}}],
                "media_assets": [
                    {"kind": "reaction", "analysis_summary": "Thumbs up"},
                    {"kind": "image", "analysis_summary": "Cabinet hinge is damaged and needs repair", "requirements": {"service_needed": "Kitchen repair"}},
                ],
                "goal_tracking": {"goal_text": "Close the deal"},
                "feedback": {"sentiment": "neutral"},
                "style": "english",
            },
            tools=[
                {"name": "respond", "description": "Reply directly", "internal": False, "score": 0.5},
                {"name": "create_agreement_draft", "description": "Create a draft", "internal": False, "score": 0.9},
            ],
            scratchpad=[{"tool": "inspect_business_context", "ok": True, "message": "Loaded business context"}],
            strategy={},
            analysis={},
        )

        context = json.loads(messages[1]["content"])
        compact_memory = context["memory"]
        self.assertEqual(len(compact_memory["media_assets"]), 1)
        self.assertEqual(compact_memory["media_assets"][0]["kind"], "image")
        self.assertLessEqual(len(compact_memory["business"]["default_offers"]), 3)
        self.assertEqual(compact_memory["history"][0]["content"], "Need kitchen repair urgently.")
        self.assertEqual(context["latest_user_message"], "Need a quote for kitchen repair.")

    def test_provider_review_summary_is_short_and_structured(self) -> None:
        import app.services.agent.tools as tools_mod

        with unittest.mock.patch.object(tools_mod, "compose_contextual_message", side_effect=lambda **kwargs: kwargs["fallback"]):
            message = tools_mod._provider_review_summary(
                {"name": "Contracts Co"},
                "agr_1",
                {"client_phone": "whatsapp:+911111111111"},
                {
                    "terms": {
                        "scope_of_work": "Repair the leaking kitchen sink and test all connected fittings.",
                        "price": 4500,
                        "timeline": "1 day",
                        "conditions": ["50% advance on arrival", "Parking extra if applicable"],
                        "exclusions": ["Tile replacement"],
                    }
                },
                contract_context={
                    "readiness": {"pending_items": ["Confirm access timing"]},
                    "ambiguity_prevention": {"flags": ["Clarify whether fittings are included"]},
                    "assumption_detection": {"flags": ["Assumes shutoff valve is working"]},
                },
            )

        self.assertIn("Top risk flags:", message)
        self.assertIn("Exclusions:", message)
        self.assertNotIn("Ambiguity flags:", message)
        self.assertNotIn("Assumption flags:", message)


if __name__ == "__main__":
    unittest.main()
