from __future__ import annotations

import os
import sys
import types
import unittest
from unittest.mock import patch


if "fastapi" not in sys.modules:
    fastapi = types.ModuleType("fastapi")

    class _HTTPException(Exception):
        def __init__(self, status_code=500, detail=""):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    class _Response:
        def __init__(self):
            self.headers = {}

        def set_cookie(self, key, value, **kwargs):
            self.headers["set-cookie"] = f"{key}={value}; Path=/"

        def delete_cookie(self, key, **kwargs):
            self.headers["set-cookie"] = f"{key}=; Path=/"

    fastapi.Cookie = lambda default=None, alias=None: default
    fastapi.Header = lambda default=None, **kwargs: default
    fastapi.HTTPException = _HTTPException
    fastapi.Response = _Response
    sys.modules["fastapi"] = fastapi

if "bcrypt" not in sys.modules:
    bcrypt = types.ModuleType("bcrypt")
    bcrypt.gensalt = lambda: b"salt"
    bcrypt.hashpw = lambda password, salt: b"$2stubbedhash"
    bcrypt.checkpw = lambda password, hashed: True
    sys.modules["bcrypt"] = bcrypt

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
elif not hasattr(sys.modules["pymongo"], "ReturnDocument"):
    sys.modules["pymongo"].ReturnDocument = types.SimpleNamespace(AFTER="after")


from fastapi import HTTPException, Response

from app.services import auth as auth_mod


class _FakeCollection:
    def __init__(self) -> None:
        self.docs: list[dict] = []

    def create_index(self, *args, **kwargs) -> None:
        return None

    def find_one(self, query: dict) -> dict | None:
        for row in self.docs:
            if all(row.get(key) == value for key, value in query.items()):
                return dict(row)
        return None

    def insert_one(self, document: dict) -> None:
        self.docs.append(dict(document))

    def update_one(self, query: dict, update: dict, upsert: bool = False) -> None:
        for row in self.docs:
            if all(row.get(key) == value for key, value in query.items()):
                if "$set" in update:
                    row.update(update["$set"])
                if "$setOnInsert" in update and not row:
                    row.update(update["$setOnInsert"])
                return
        if upsert:
            document = dict(query)
            document.update(update.get("$setOnInsert", {}))
            document.update(update.get("$set", {}))
            self.docs.append(document)


class AuthRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        auth_mod.get_settings.cache_clear()

    def tearDown(self) -> None:
        auth_mod.get_settings.cache_clear()

    def test_refresh_token_rotation_and_logout_revocation(self) -> None:
        collections = {
            "users": _FakeCollection(),
            "refresh_tokens": _FakeCollection(),
        }
        user_document = {
            "user_id": "user_1",
            "email": "owner@example.com",
            "name": "Owner",
            "role": auth_mod.ROLE_SUPERADMIN,
            "active": True,
            "password_hash": auth_mod.hash_password("secret-pass"),
        }
        collections["users"].docs.append(user_document)

        with patch.dict(os.environ, {"MANAGER_SESSION_SECRET": "test-secret", "ENV": "dev"}, clear=False):
            with patch.object(auth_mod, "get_collection", side_effect=lambda name: collections[name]):
                response = Response()
                issued = auth_mod.issue_auth_tokens(response, auth_mod._serialize_user(user_document))
                self.assertEqual(issued["user"]["email"], "owner@example.com")
                original_token = response.headers["set-cookie"].split("=", 1)[1].split(";", 1)[0]

                refreshed_response = Response()
                refreshed = auth_mod.refresh_auth_tokens(refreshed_response, original_token)
                self.assertEqual(refreshed["user"]["email"], "owner@example.com")
                self.assertEqual(len(collections["refresh_tokens"].docs), 2)
                self.assertIsNotNone(collections["refresh_tokens"].docs[0].get("revoked_at"))

                rotated_token = refreshed_response.headers["set-cookie"].split("=", 1)[1].split(";", 1)[0]
                logout_response = Response()
                auth_mod.revoke_refresh_token(logout_response, rotated_token)
                self.assertIsNotNone(collections["refresh_tokens"].docs[1].get("revoked_at"))

    def test_api_user_rejects_missing_auth_header(self) -> None:
        with self.assertRaises(HTTPException):
            auth_mod.get_current_api_user(authorization=None)


if __name__ == "__main__":
    unittest.main()
