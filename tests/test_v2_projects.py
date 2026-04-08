from __future__ import annotations

import copy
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


class _Cursor:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def sort(self, field: str, direction: int) -> "_Cursor":
        reverse = direction == -1
        self._rows = sorted(self._rows, key=lambda row: row.get(field), reverse=reverse)
        return self

    def limit(self, count: int) -> "_Cursor":
        self._rows = self._rows[:count]
        return self

    def __iter__(self):
        return iter(copy.deepcopy(self._rows))


class _Collection:
    def __init__(self) -> None:
        self.docs: list[dict] = []

    def create_index(self, *args, **kwargs) -> None:
        return None

    def insert_one(self, document: dict) -> None:
        self.docs.append(copy.deepcopy(document))

    def find_one(self, query: dict, sort=None) -> dict | None:
        rows = [row for row in self.docs if _matches(row, query)]
        if sort:
            field, direction = sort[0]
            rows = sorted(rows, key=lambda row: row.get(field), reverse=direction == -1)
        return copy.deepcopy(rows[0]) if rows else None

    def find(self, query: dict | None = None) -> _Cursor:
        rows = [row for row in self.docs if _matches(row, query or {})]
        return _Cursor(rows)

    def update_one(self, query: dict, update: dict, upsert: bool = False) -> None:
        document = self._find_mutable(query)
        if document is None:
            if not upsert:
                return
            document = copy.deepcopy(query)
            self.docs.append(document)
        _apply_update(document, update, is_insert=document == query)

    def find_one_and_update(self, query: dict, update: dict, return_document=None) -> dict | None:
        document = self._find_mutable(query)
        if document is None:
            return None
        _apply_update(document, update, is_insert=False)
        return copy.deepcopy(document)

    def _find_mutable(self, query: dict) -> dict | None:
        for row in self.docs:
            if _matches(row, query):
                return row
        return None


def _matches(document: dict, query: dict) -> bool:
    for key, value in query.items():
        if document.get(key) != value:
            return False
    return True


def _apply_update(document: dict, update: dict, *, is_insert: bool) -> None:
    for key, value in (update.get("$set") or {}).items():
        _set_nested(document, key, value)
    if is_insert:
        for key, value in (update.get("$setOnInsert") or {}).items():
            _set_nested(document, key, value)


def _set_nested(document: dict, dotted_key: str, value) -> None:
    parts = dotted_key.split(".")
    current = document
    for part in parts[:-1]:
        current = current.setdefault(part, {})
    current[parts[-1]] = copy.deepcopy(value)


class _Database(dict):
    def __missing__(self, key: str) -> _Collection:
        self[key] = _Collection()
        return self[key]


from app.services import v2_projects as v2_mod


class V2ProjectsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = _Database()
        v2_mod._V2_READY = False
        self.collection_patch = patch.object(v2_mod, "get_collection", side_effect=lambda name: self.db[name])
        self.llm_patch = patch.object(v2_mod, "call_llm", return_value="{}")
        self.collection_patch.start()
        self.llm_patch.start()

    def tearDown(self) -> None:
        self.collection_patch.stop()
        self.llm_patch.stop()

    def test_create_generate_and_review_project_workspace(self) -> None:
        created = v2_mod.create_project(
            {
                "title": "Warm apartment reset",
                "category": "interiors",
                "location": "Bengaluru",
                "budget_inr": "2200000",
                "timeline": "14 weeks",
                "style_notes": "earthy warm modern",
                "spaces": ["Living room", "Primary bedroom"],
                "description": "Need a calmer home with better storage.",
            }
        )

        project_id = created["project"]["project_id"]
        token = created["access_token"]

        workspace = v2_mod.add_project_message(project_id, token, "Need concealed storage and a hotel-like bedroom.")
        self.assertEqual(workspace["project"]["project_id"], project_id)

        workspace = v2_mod.add_project_asset(project_id, token, {"kind": "photo", "title": "Living room current state", "notes": "Too cluttered"})
        workspace = v2_mod.generate_project_outputs(project_id, token, mode="package")

        self.assertTrue(workspace["design_brief"]["headline"])
        self.assertTrue(workspace["construction_package"]["deliverables"])
        self.assertIn("Only the reviewed package", workspace["construction_package"]["client_protection_clauses"][0])

        submitted = v2_mod.submit_project_for_review(project_id, token)
        self.assertEqual(submitted["project"]["reviewer_status"], "pending")

    def test_full_handoff_lifecycle_reaches_matched_state(self) -> None:
        created = v2_mod.create_project(
            {
                "title": "Villa renovation",
                "category": "renovation",
                "location": "Pune",
                "budget_inr": "4500000",
                "timeline": "20 weeks",
                "style_notes": "luxury modern",
                "spaces": ["Living room", "Kitchen", "Terrace"],
                "area_sqft": "3200",
            }
        )
        project_id = created["project"]["project_id"]
        token = created["access_token"]

        v2_mod.add_project_asset(project_id, token, {"kind": "pdf", "title": "Existing plan", "notes": "Measured PDF"})
        v2_mod.generate_project_outputs(project_id, token, mode="package")
        v2_mod.submit_project_for_review(project_id, token)
        approved = v2_mod.reviewer_decision(project_id, decision="approve", reviewer_email="reviewer@example.com")
        self.assertEqual(approved["project"]["reviewer_status"], "approved")

        client_ok = v2_mod.record_client_move_forward(project_id, token, approved=True, signer_name="Asha")
        self.assertEqual(client_ok["project"]["client_approval"]["status"], "approved")

        offer = v2_mod.create_contract_offer(project_id, contractor_id="contractor_earthworks", actor_email="reviewer@example.com")
        self.assertEqual(offer["state"], "drafted")
        public_offer = v2_mod.get_public_contract_offer(offer["offer_id"], contractor_token=offer["contractor_token"])
        self.assertEqual(public_offer["offer"]["offer_id"], offer["offer_id"])
        self.assertEqual(public_offer["contractor"]["contractor_id"], "contractor_earthworks")

        signed = v2_mod.client_sign_contract_offer(offer["offer_id"], project_access_token=token, signer_name="Asha")
        self.assertEqual(signed["state"], "awaiting_contractor")

        accepted = v2_mod.reviewer_force_contractor_decision(offer["offer_id"], decision="accept", actor_email="reviewer@example.com")
        self.assertEqual(accepted["state"], "accepted")
        self.assertEqual(v2_mod.get_reviewer_project_detail(project_id)["project"]["handoff_status"], "matched")

    def test_invalid_project_token_is_rejected(self) -> None:
        created = v2_mod.create_project({"title": "Office fit-out", "category": "commercial"})
        with self.assertRaises(ValueError):
            v2_mod.get_public_project_workspace(created["project"]["project_id"], "bad-token")


if __name__ == "__main__":
    unittest.main()
