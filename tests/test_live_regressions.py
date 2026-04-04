from __future__ import annotations

import unittest

from app.services.agent.deal_state import infer_deal_snapshot
from app.services.agent.message_intelligence import detect_message_features, extract_money_amount, extract_timeline_phrase
from app.services.agent.planner import route_by_phase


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
