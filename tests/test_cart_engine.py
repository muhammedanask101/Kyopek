from __future__ import annotations

import unittest

from app.services.agent.input_parser import parse_user_input


class AgreementInputTests(unittest.TestCase):
    def test_followup_phrase_maps_to_followup(self) -> None:
        parsed = parse_user_input("I will confirm later")
        self.assertEqual(parsed["intent"], "followup")

    def test_confirmation_phrase_maps_to_confirmation(self) -> None:
        parsed = parse_user_input("YES")
        self.assertEqual(parsed["intent"], "agreement_confirmation")

    def test_negotiation_phrase_extracts_terms(self) -> None:
        parsed = parse_user_input("Can you reduce the price to Rs 8500 and finish in 5 days?")
        self.assertEqual(parsed["intent"], "negotiation")
        self.assertEqual(parsed["terms_detected"]["price"], 8500.0)
        self.assertEqual(parsed["terms_detected"]["timeline"], "5 days")


if __name__ == "__main__":
    unittest.main()
