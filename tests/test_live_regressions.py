from __future__ import annotations

import sys
import types
import unittest
from unittest.mock import patch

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

if "fastapi" not in sys.modules:
    fastapi = types.ModuleType("fastapi")

    class _HTTPException(Exception):
        def __init__(self, status_code=500, detail=""):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    fastapi.HTTPException = _HTTPException
    fastapi.Request = object
    fastapi.Response = object
    fastapi.APIRouter = object
    fastapi.Cookie = lambda *args, **kwargs: None
    fastapi.Depends = lambda dependency=None: dependency
    fastapi.Form = lambda default="": default
    fastapi.Header = lambda default=None, **kwargs: default
    fastapi.Query = lambda default=None, **kwargs: default
    fastapi.status = types.SimpleNamespace(HTTP_400_BAD_REQUEST=400, HTTP_404_NOT_FOUND=404)
    sys.modules["fastapi"] = fastapi

from app.services.agent.deal_state import infer_deal_snapshot
from app.services.agent import tools as agent_tools
from app.services.agent.message_intelligence import detect_message_features, extract_contract_terms, extract_money_amount, extract_timeline_phrase, extract_scope_signal, is_weak_scope_signal
from app.services.agent.planner import route_by_phase
from app.services import workspace as workspace_mod


class LiveRegressionTests(unittest.TestCase):
    def test_amount_parser_prefers_currency_amount_over_timeline_number(self) -> None:
        self.assertEqual(extract_money_amount("Weather risk karanam 5 days venam. Rs 25500 aavum."), 25500.0)

    def test_timeline_parser_supports_manglish_day_terms(self) -> None:
        self.assertEqual(extract_timeline_phrase("4 divasam mathi."), "4 divasam")

    def test_yes_and_contract_phrase_are_detected_in_mixed_acceptance(self) -> None:
        features = detect_message_features("YES, Rs 20500 ok aanu. 4 day timeline ok. Contract ayakku.")
        self.assertTrue(features["yes_signal"])
        self.assertTrue(features["signature_signal"])

    def test_start_clarification_does_not_count_as_full_acceptance(self) -> None:
        features = detect_message_features("Surface prep cheythu crack fill cheyyanam. Weather clear aanenkil start cheyyam. 50% advance ok.")
        self.assertFalse(features["yes_signal"])
        self.assertFalse(features["signature_signal"])

    def test_scope_signal_rejects_low_information_included_fragment(self) -> None:
        self.assertEqual(extract_scope_signal("Approved as proposed. Paint and labour included."), "")
        self.assertTrue(is_weak_scope_signal("included"))

    def test_scope_signal_keeps_service_scope_for_repair_message(self) -> None:
        scope = extract_scope_signal("Need kitchen sink leak repair and pipe joint replacement for tomorrow.")
        self.assertIn("kitchen sink leak repair", scope.lower())

    def test_document_note_caption_does_not_replace_existing_scope(self) -> None:
        current = {
            "scope_of_work": "Repair the kitchen sink leak and replace the damaged pipe joint.",
            "price": 4500.0,
            "timeline": "1 day",
            "exclusions": ["Tile work"],
        }

        updated = extract_contract_terms("Old service note.", existing=current)

        self.assertEqual(updated["scope_of_work"], current["scope_of_work"])
        self.assertEqual(updated["price"], current["price"])
        self.assertEqual(updated["timeline"], current["timeline"])

    def test_offer_scope_backfills_weak_client_shorthand(self) -> None:
        merged = agent_tools._merge_terms_with_offer(
            {"scope_of_work": "Bro, kitchen sink leak aanu, urgent", "price": 4500.0},
            {"scope_of_work": "Inspect plumbing issue, replace damaged joint or fitting, and test for leaks."},
        )

        self.assertEqual(
            merged["scope_of_work"],
            "Inspect plumbing issue, replace damaged joint or fitting, and test for leaks.",
        )

    def test_default_offer_selector_overrides_bad_llm_pick_for_plumbing_lead(self) -> None:
        business = {
            "default_offers": [
                {
                    "offer_id": "deep-cleaning",
                    "title": "Deep Cleaning",
                    "summary": "Apartment deep cleaning service.",
                    "scope_of_work": "Deep clean a 2 bedroom apartment including kitchen and bathrooms.",
                    "price": 6500.0,
                    "timeline": "1 day",
                    "active": True,
                },
                {
                    "offer_id": "plumbing-standard",
                    "title": "Plumbing Repair Visit",
                    "summary": "Leak inspection, fitting replacement, and functional testing.",
                    "scope_of_work": "Inspect the plumbing issue, replace the damaged joint or fitting, and test for leaks.",
                    "price": 4500.0,
                    "timeline": "1 day",
                    "active": True,
                },
            ]
        }
        args = {"raw_message": "Bro, kitchen sink leak aanu, urgent. Quote parayamo?", "terms": {}}

        with patch.object(
            agent_tools,
            "select_offer_with_llm",
            return_value={
                "offer_id": "deep-cleaning",
                "title": "Deep Cleaning",
                "summary": "Apartment deep cleaning service.",
                "scope_of_work": "Deep clean a 2 bedroom apartment including kitchen and bathrooms.",
                "price": 6500.0,
                "timeline": "1 day",
                "active": True,
                "match_score": 0.91,
                "match_reason": "Incorrect simulated LLM pick.",
                "selection_mode": "llm",
            },
        ):
            selected = agent_tools._select_default_offer(business, args, {"sales_session": {}}, allow_llm=True)

        self.assertEqual(selected["offer_id"], "plumbing-standard")
        self.assertEqual(selected["selection_mode"], "heuristic_override")

    def test_workspace_brief_filters_noncommercial_media_notes(self) -> None:
        merged = workspace_mod._merge_brief_requirements(
            {"media_context": ["Previous estimate note."]},
            [
                {"kind": "document", "analysis_summary": "Previous estimate note.", "caption": "Previous estimate note."},
                {"kind": "audio", "analysis_summary": "Pipe joint change cheyyanam. Rs 4500 ok.", "caption": ""},
            ],
            {},
        )

        self.assertEqual(merged["media_context"], ["Pipe joint change cheyyanam. Rs 4500 ok."])

    def test_negotiation_state_does_not_imply_provider_approved(self) -> None:
        snapshot = infer_deal_snapshot(
            {
                "last_agreement_id": "agr_1",
                "agreement_context": {"agreement_id": "agr_1", "state": "negotiation"},
                "sales_session": {
                    "active_agreement_id": "agr_1",
                    "active_offer": {
                        "terms": {"scope_of_work": "Terrace waterproofing", "price": 24000.0},
                        "provider_approved": False,
                        "presented_to_client": False,
                    },
                    "signing": {},
                },
            }
        )

        self.assertFalse(snapshot["provider_approved"])
        self.assertFalse(snapshot["can_prepare_contract"])

    def test_route_records_clarification_before_repeating_risk_question(self) -> None:
        state = {
            "last_agreement_id": "agr_1",
            "sales_session": {
                "contract_review": {"next_questions": ["What final price should govern the contract?"]},
                "signing": {},
            },
            "agreement_context": {
                "contract_context": {
                    "progression_risk": {
                        "mode": "ask",
                        "top_questions": ["What final price should govern the contract?"],
                    }
                }
            },
        }
        analysis = {
            "deal_snapshot": {"agreement_id": "agr_1", "clarity_pending_count": 1},
            "probable_yes": False,
            "provider_message": False,
            "asks_question": False,
            "asks_terms_clarification": True,
            "transactional_intent": True,
            "counter_offer": False,
            "structured_changes": {"price": 4500.0, "timeline": "1 day"},
        }

        decision = route_by_phase("negotiation", "Rs 4500 ok. One day timeline.", state, analysis)

        self.assertIsNotNone(decision)
        self.assertEqual(decision.action, "record_negotiation_event")


if __name__ == "__main__":
    unittest.main()
