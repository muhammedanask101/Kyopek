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

    def test_low_signal_attachment_skips_llm_extraction(self) -> None:
        with patch.object(multimodal_mod, "_extract_multimodal_requirements") as extract_mock:
            analysis = multimodal_mod._analyze_attachment(
                kind="reaction",
                attachment={"kind": "reaction", "caption": "Thumbs up"},
                download={},
            )

        extract_mock.assert_not_called()
        self.assertEqual(analysis["summary"], "Client reacted to a previous message.")
        self.assertEqual(analysis["requirements"], {})

    def test_ingest_multimodal_marks_reaction_only_message_non_actionable(self) -> None:
        with patch.object(
            multimodal_mod,
            "_store_media_asset",
            return_value={
                "asset_id": "media_1",
                "kind": "reaction",
                "label": "Reaction received",
                "caption": "Thumbs up",
                "analysis": {"summary": "Client reacted to a previous message.", "requirements": {}},
            },
        ):
            with patch.object(multimodal_mod, "record_evidence_entry", return_value=None):
                result = multimodal_mod.ingest_multimodal_message(
                    business_id="biz_default",
                    phone="whatsapp:+919100000001",
                    incoming={"attachments": [{"kind": "reaction", "caption": "Thumbs up"}]},
                    role="customer",
                )

        self.assertFalse(result["actionable"])
        self.assertEqual(result["normalized_text"], "")

    def test_ingest_multimodal_ignores_parser_injected_reaction_label(self) -> None:
        with patch.object(
            multimodal_mod,
            "_store_media_asset",
            return_value={
                "asset_id": "media_1",
                "kind": "reaction",
                "label": "Reaction received",
                "caption": "",
                "analysis": {"summary": "Client reacted to a previous message.", "requirements": {}},
            },
        ):
            with patch.object(multimodal_mod, "record_evidence_entry", return_value=None):
                result = multimodal_mod.ingest_multimodal_message(
                    business_id="biz_default",
                    phone="whatsapp:+919100000001",
                    incoming={
                        "message": "Reaction received",
                        "attachments": [{"kind": "reaction", "label": "Reaction received"}],
                    },
                    role="customer",
                )

        self.assertFalse(result["actionable"])
        self.assertEqual(result["normalized_text"], "")

    def test_ingest_multimodal_document_caption_only_stays_non_actionable(self) -> None:
        with patch.object(
            multimodal_mod,
            "_store_media_asset",
            return_value={
                "asset_id": "media_2",
                "kind": "document",
                "label": "Document received",
                "caption": "Previous estimate note.",
                "analysis": {"summary": "Previous estimate note.", "requirements": {}},
            },
        ):
            with patch.object(multimodal_mod, "record_evidence_entry", return_value=None):
                result = multimodal_mod.ingest_multimodal_message(
                    business_id="biz_default",
                    phone="whatsapp:+919100000001",
                    incoming={"attachments": [{"kind": "document", "caption": "Previous estimate note."}]},
                    role="customer",
                )

        self.assertFalse(result["actionable"])
        self.assertEqual(result["normalized_text"], "")

    def test_ingest_multimodal_ignores_parser_injected_document_note(self) -> None:
        with patch.object(
            multimodal_mod,
            "_store_media_asset",
            return_value={
                "asset_id": "media_2",
                "kind": "document",
                "label": "Document received",
                "caption": "Old service note.",
                "analysis": {"summary": "Old service note.", "requirements": {}},
            },
        ):
            with patch.object(multimodal_mod, "record_evidence_entry", return_value=None):
                result = multimodal_mod.ingest_multimodal_message(
                    business_id="biz_default",
                    phone="whatsapp:+919100000001",
                    incoming={
                        "message": "Old service note.",
                        "attachments": [{"kind": "document", "caption": "Old service note."}],
                    },
                    role="customer",
                )

        self.assertFalse(result["actionable"])
        self.assertEqual(result["normalized_text"], "")


if __name__ == "__main__":
    unittest.main()
