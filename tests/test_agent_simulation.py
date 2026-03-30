from __future__ import annotations

import asyncio
import sys
import types
import unittest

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

from app.services.agent.memory import DEFAULT_STATE, update_goal_tracking
from app.services.agent.policy import analyze_message
from app.services.agent.planner import decide_action_without_llm, fallback_by_intent, route_by_phase
from app.services.agent.tools import execute_tool
from app.services.agent.main_agent import run_agent


class _FakeCursor(list):
    def sort(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self


class _FakeCollection:
    def __init__(self) -> None:
        self.docs: list[dict] = []

    def insert_one(self, document: dict) -> None:
        self.docs.append(dict(document))

    def find(self, query: dict | None = None):
        query = query or {}
        rows = [dict(row) for row in self.docs if all(row.get(key) == value or (isinstance(value, dict) and _match_filter(row.get(key), value)) for key, value in query.items())]
        return _FakeCursor(rows)

    def find_one(self, query: dict, sort=None):
        rows = self.find(query)
        if sort:
            field, direction = sort[0]
            rows = _FakeCursor(sorted(rows, key=lambda row: row.get(field), reverse=direction < 0))
        return rows[0] if rows else None

    def find_one_and_update(self, query: dict, update: dict, return_document=None):
        row = self.find_one(query)
        if not row:
            return None
        for stored in self.docs:
            if stored.get("agreement_id") == row.get("agreement_id") or stored.get("_id") == row.get("_id"):
                stored.update(update.get("$set", {}))
                return dict(stored)
        return None

    def update_one(self, query: dict, update: dict, upsert: bool = False):
        row = self.find_one(query)
        if row:
            for stored in self.docs:
                if all(stored.get(key) == value for key, value in query.items() if not isinstance(value, dict)):
                    stored.update(update.get("$set", {}))
                    for key, value in update.get("$inc", {}).items():
                        stored[key] = int(stored.get(key) or 0) + int(value)
                    return
        if upsert:
            document = dict(query)
            document.update(update.get("$setOnInsert", {}))
            document.update(update.get("$set", {}))
            self.docs.append(document)

    def count_documents(self, query: dict, limit: int | None = None) -> int:
        count = len(self.find(query))
        return min(count, limit) if limit else count


def _match_filter(actual, expected: dict) -> bool:
    if "$in" in expected:
        return actual in expected["$in"]
    if "$ne" in expected:
        return actual != expected["$ne"]
    return False


class AgreementAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        import app.services.agreement as agreement_mod
        import app.services.agent.tools as tools_mod
        import app.services.agent.memory as memory_mod
        import app.services.intelligence.analytics as analytics_mod
        import app.services.intelligence.automation as automation_mod

        self.collections = {
            "agreements": _FakeCollection(),
            "agreement_versions": _FakeCollection(),
            "negotiation_events": _FakeCollection(),
            "automation_events": _FakeCollection(),
            "businesses": _FakeCollection(),
            "support_tickets": _FakeCollection(),
            "semantic_memory": _FakeCollection(),
            "conversation_summaries": _FakeCollection(),
            "chat_history": _FakeCollection(),
            "conversation_state": _FakeCollection(),
            "customer_profiles": _FakeCollection(),
            "automation_log": _FakeCollection(),
            "performance_metrics": _FakeCollection(),
            "agent_traces": _FakeCollection(),
            "interaction_events": _FakeCollection(),
            "tool_policy_stats": _FakeCollection(),
        }
        self.collections["businesses"].docs.append({"business_id": "biz_default", "whatsapp_number": "whatsapp:+919999999999", "name": "Contracts Co"})
        self._patches = [
            unittest.mock.patch.object(agreement_mod, "get_collection", side_effect=lambda name: self.collections[name]),
            unittest.mock.patch.object(tools_mod, "get_collection", side_effect=lambda name: self.collections[name]),
            unittest.mock.patch.object(memory_mod, "get_collection", side_effect=lambda name: self.collections[name]),
            unittest.mock.patch.object(analytics_mod, "get_collection", side_effect=lambda name: self.collections[name]),
            unittest.mock.patch.object(automation_mod, "get_collection", side_effect=lambda name: self.collections[name]),
            unittest.mock.patch.object(tools_mod, "send_whatsapp_message", return_value={"success": True, "message_id": "wamid.1"}),
            unittest.mock.patch.object(tools_mod, "record_event", lambda *args, **kwargs: None),
            unittest.mock.patch.object(tools_mod, "record_tool_outcome", lambda *args, **kwargs: None),
            unittest.mock.patch.object(tools_mod, "update_learning_profile", lambda *args, **kwargs: None),
            unittest.mock.patch.object(memory_mod, "get_customer_profile", return_value={"segment": "new"}),
            unittest.mock.patch.object(memory_mod, "get_learning_profile", return_value={}),
            unittest.mock.patch.object(memory_mod, "recent_events", return_value=[]),
            unittest.mock.patch.object(memory_mod, "generate_insights", return_value=[]),
            unittest.mock.patch.object(memory_mod, "retrieve", return_value=[]),
            unittest.mock.patch.object(memory_mod, "get_business_profile", return_value={"name": "Contracts Co", "business_type": "services"}),
            unittest.mock.patch("app.services.agent.controller.get_customer_profile", return_value={"segment": "new"}),
        ]
        for patcher in self._patches:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in reversed(self._patches):
            patcher.stop()

    def test_create_agreement_draft_writes_agreement_and_version(self) -> None:
        observation = execute_tool(
            "create_agreement_draft",
            {
                "client_phone": "whatsapp:+911111111111",
                "contractor_phone": "whatsapp:+922222222222",
                "terms": {"scope_of_work": "Paint two rooms", "price": 12000, "timeline": "3 days", "conditions": ["Paint included"]},
            },
            state={"workflow": {}, "agreement_context": {}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertTrue(observation.ok)
        self.assertEqual(len(self.collections["agreements"].docs), 1)
        self.assertEqual(len(self.collections["agreement_versions"].docs), 1)
        self.assertEqual(observation.state_patch["workflow"]["stage"], "contractor_approval")

    def test_negotiation_event_is_idempotent(self) -> None:
        self.test_create_agreement_draft_writes_agreement_and_version()
        agreement_id = self.collections["agreements"].docs[0]["agreement_id"]
        first = execute_tool(
            "record_negotiation_event",
            {"agreement_id": agreement_id, "message": "Can we reduce the price to Rs 10000?", "structured_changes": {"price": "10000"}, "sender": "client"},
            state={"last_agreement_id": agreement_id, "workflow": {}, "agreement_context": {}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        second = execute_tool(
            "record_negotiation_event",
            {"agreement_id": agreement_id, "message": "Can we reduce the price to Rs 10000?", "structured_changes": {"price": "10000"}, "sender": "client"},
            state={"last_agreement_id": agreement_id, "workflow": {}, "agreement_context": {}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertTrue(first.ok)
        self.assertTrue(second.ok)
        self.assertEqual(len(self.collections["negotiation_events"].docs), 1)

    def test_confirm_agreement_records_yes_proof(self) -> None:
        self.test_create_agreement_draft_writes_agreement_and_version()
        agreement_id = self.collections["agreements"].docs[0]["agreement_id"]
        self.collections["agreements"].docs[0]["status"] = "agreed"
        observation = execute_tool(
            "confirm_agreement",
            {"agreement_id": agreement_id, "mode": "proof", "confirmation_text": "YES", "message_id": "wamid.123"},
            state={"last_agreement_id": agreement_id, "workflow": {"stage": "agreement_confirmation"}, "agreement_context": {}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertTrue(observation.ok)
        self.assertEqual(observation.data["confirmation"]["text"], "YES")

    def test_followup_tool_queues_automation_event(self) -> None:
        self.test_create_agreement_draft_writes_agreement_and_version()
        agreement_id = self.collections["agreements"].docs[0]["agreement_id"]
        observation = execute_tool(
            "schedule_followup",
            {"agreement_id": agreement_id, "reason": "client_requested_later"},
            state={"last_agreement_id": agreement_id, "workflow": {}, "agreement_context": {}},
            user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
            style="english",
            memory={},
        )
        self.assertTrue(observation.ok)
        self.assertEqual(len(self.collections["automation_events"].docs), 1)

    def test_policy_detects_negotiation(self) -> None:
        analysis = analyze_message("Can you change the price and timeline?", user={"role": "customer"}, state={"workflow": {}}, learning_profile={})
        self.assertEqual(analysis["intent"], "negotiation")

    def test_planner_routes_yes_to_confirmation(self) -> None:
        decision = route_by_phase("agreement_confirmation", "YES", {"last_agreement_id": "agr_1"}, {"probable_yes": True})
        self.assertEqual(decision.action, "confirm_agreement")

    def test_goal_tracking_completes_on_confirmation(self) -> None:
        state = dict(DEFAULT_STATE)
        tracking = update_goal_tracking(state, intent="agreement_confirmation", user_message="yes")
        updated = update_goal_tracking({"goal_tracking": tracking}, intent="agreement_confirmation", user_message="yes", observation={"tool": "confirm_agreement", "ok": True})
        self.assertEqual(updated["status"], "completed")

    def test_deterministic_fallback_uses_followup_tool(self) -> None:
        decision = decide_action_without_llm("followup", {"stage": "followup"}, "later", state={"last_agreement_id": "agr_1"}, analysis={"phase": "followup"})
        self.assertEqual(decision.action, "schedule_followup")

    def test_agent_run_returns_confirmation_reply(self) -> None:
        import app.services.agent.main_agent as main_mod

        with unittest.mock.patch.object(main_mod, "execute_tool", return_value=main_mod.ToolObservation(tool="confirm_agreement", ok=True, message="Agreement confirmation recorded.", data={"agreement_id": "agr_1"}, state_patch={"workflow": {"stage": "post_agreement"}})):
            with unittest.mock.patch.object(main_mod, "choose_next_action", return_value=main_mod.PlannerDecision(action="confirm_agreement", arguments={"agreement_id": "agr_1", "mode": "proof"}, confidence=0.9)):
                result = asyncio.run(
                    run_agent(
                        user_message="YES",
                        user={"phone": "whatsapp:+911111111111", "role": "customer", "business_id": "biz_default"},
                        state={"workflow": {"name": "agreement_lifecycle", "stage": "agreement_confirmation"}, "agreement_context": {"agreement_id": "agr_1"}, "goal_tracking": {}},
                        memory_payload={"style": "english"},
                        profile={},
                        learning_profile={},
                        style="english",
                    )
                )
        self.assertEqual(result.reply, "Agreement confirmation recorded.")


if __name__ == "__main__":
    unittest.main()
