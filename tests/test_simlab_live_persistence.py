from __future__ import annotations

import unittest
from unittest.mock import patch

from app.services.agent import session as session_mod
from app.services import multimodal as multimodal_mod


class _RecordingCollection:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def update_one(self, query: dict, update: dict, upsert: bool = False):
        self.calls.append({"query": dict(query), "update": dict(update), "upsert": upsert})
        return None


class LivePersistenceTests(unittest.TestCase):
    def test_sales_session_upsert_keeps_created_at_only_in_set_on_insert(self) -> None:
        collection = _RecordingCollection()
        session = {
            "business_id": "biz_default",
            "client_phone": "whatsapp:+919100000001",
            "lead": {"summary": "Paint two rooms"},
        }
        with patch.object(session_mod, "get_collection", return_value=collection):
            persisted = session_mod.persist_sales_session(session)

        self.assertEqual(len(collection.calls), 1)
        update = collection.calls[0]["update"]
        self.assertNotIn("created_at", update["$set"])
        self.assertEqual(update["$setOnInsert"]["created_at"], persisted["created_at"])

    def test_media_asset_upsert_keeps_created_at_only_in_set_on_insert(self) -> None:
        collection = _RecordingCollection()
        with patch.object(multimodal_mod, "get_collection", return_value=collection):
            with patch.object(multimodal_mod, "_attempt_media_download", return_value={}):
                with patch.object(multimodal_mod, "_analyze_attachment", return_value={"summary": "Room photo"}):
                    with patch.object(multimodal_mod, "record_evidence_entry", return_value=None):
                        asset = multimodal_mod._store_media_asset(
                            business_id="biz_default",
                            phone="whatsapp:+919100000001",
                            incoming={"message_id": "wamid.1"},
                            attachment={"kind": "image", "caption": "Living room", "media_id": "mid_1"},
                            role="customer",
                        )

        self.assertEqual(len(collection.calls), 1)
        update = collection.calls[0]["update"]
        self.assertNotIn("created_at", update["$set"])
        self.assertEqual(update["$setOnInsert"]["created_at"], asset["created_at"])

    def test_media_asset_without_media_id_does_not_persist_empty_unique_key(self) -> None:
        collection = _RecordingCollection()
        with patch.object(multimodal_mod, "get_collection", return_value=collection):
            with patch.object(multimodal_mod, "_attempt_media_download", return_value={}):
                with patch.object(multimodal_mod, "_analyze_attachment", return_value={"summary": "Reaction"}):
                    with patch.object(multimodal_mod, "record_evidence_entry", return_value=None):
                        multimodal_mod._store_media_asset(
                            business_id="biz_default",
                            phone="whatsapp:+919100000001",
                            incoming={"message_id": "wamid.2"},
                            attachment={"kind": "reaction", "caption": "Thumbs up"},
                            role="customer",
                        )

        self.assertEqual(len(collection.calls), 1)
        call = collection.calls[0]
        synthetic_media_id = call["update"]["$setOnInsert"]["asset_id"]
        self.assertEqual(call["query"], {"provider": "meta", "media_id": synthetic_media_id})
        self.assertEqual(call["update"]["$set"]["media_id"], synthetic_media_id)


if __name__ == "__main__":
    unittest.main()
