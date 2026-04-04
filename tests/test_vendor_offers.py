from __future__ import annotations

import unittest

from app.services.vendor import _normalize_default_offers


class VendorDefaultOfferTests(unittest.TestCase):
    def test_normalize_default_offers_preserves_contract_fields(self) -> None:
        offers = _normalize_default_offers(
            [
                {
                    "offer_id": "waterproofing_site",
                    "title": "Terrace waterproofing",
                    "summary": "Crack filling and waterproof coating for terrace work.",
                    "scope_of_work": "Surface prep, crack filling, and waterproof coating application.",
                    "price": 24000,
                    "timeline": "4 days",
                    "conditions": ["Weather-dependent schedule"],
                    "payment_terms": ["50% advance and balance on completion"],
                    "client_responsibilities": ["Clear movable items and provide terrace access"],
                    "exclusions": ["Structural slab repair and parapet masonry work"],
                    "deliverables": ["Surface prep, crack filling, and waterproof coating on the agreed terrace area"],
                    "warranty": "10 day revisit support",
                    "availability_window": "9am to 5pm",
                    "validity_window": "7 days",
                    "active": True,
                }
            ]
        )

        self.assertEqual(len(offers), 1)
        normalized = offers[0]
        self.assertEqual(normalized["payment_terms"], ["50% advance and balance on completion"])
        self.assertEqual(normalized["client_responsibilities"], ["Clear movable items and provide terrace access"])
        self.assertEqual(normalized["exclusions"], ["Structural slab repair and parapet masonry work"])
        self.assertEqual(normalized["deliverables"], ["Surface prep, crack filling, and waterproof coating on the agreed terrace area"])
        self.assertEqual(normalized["warranty"], "10 day revisit support")
        self.assertEqual(normalized["availability_window"], "9am to 5pm")
        self.assertEqual(normalized["validity_window"], "7 days")


if __name__ == "__main__":
    unittest.main()
