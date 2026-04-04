from __future__ import annotations

import re
import types
import uuid
from copy import deepcopy
from typing import Any, Dict, Iterable, List


class InMemoryCursor(list):
    def sort(self, field: str, direction: int = 1):
        reverse = direction < 0
        return InMemoryCursor(sorted(self, key=lambda row: _sort_key(row, field), reverse=reverse))

    def limit(self, count: int):
        return InMemoryCursor(self[: max(0, int(count))])


class InMemoryCollection:
    def __init__(self, name: str) -> None:
        self.name = name
        self.docs: list[dict[str, Any]] = []
        self._indexes: dict[str, dict[str, Any]] = {}

    def insert_one(self, document: dict[str, Any]):
        doc = deepcopy(document)
        doc.setdefault("_id", f"{self.name}_{uuid.uuid4().hex[:12]}")
        self.docs.append(doc)
        return types.SimpleNamespace(inserted_id=doc["_id"])

    def find(self, query: dict[str, Any] | None = None):
        query = dict(query or {})
        return InMemoryCursor([deepcopy(row) for row in self.docs if _matches(row, query)])

    def find_one(self, query: dict[str, Any], sort: list[tuple[str, int]] | None = None):
        rows = self.find(query)
        if sort:
            field, direction = sort[0]
            rows = rows.sort(field, direction)
        return rows[0] if rows else None

    def update_one(self, query: dict[str, Any], update: dict[str, Any], upsert: bool = False):
        for stored in self.docs:
            if _matches(stored, query):
                _apply_update(stored, update, is_insert=False)
                return types.SimpleNamespace(upserted_id=None, matched_count=1)
        if upsert:
            base = {
                key: deepcopy(value)
                for key, value in query.items()
                if not isinstance(value, dict) and not key.startswith("$")
            }
            doc = {"_id": f"{self.name}_{uuid.uuid4().hex[:12]}", **base}
            _apply_update(doc, update, is_insert=True)
            self.docs.append(doc)
            return types.SimpleNamespace(upserted_id=doc["_id"], matched_count=0)
        return types.SimpleNamespace(upserted_id=None, matched_count=0)

    def find_one_and_update(self, query: dict[str, Any], update: dict[str, Any], return_document: Any = None):
        for stored in self.docs:
            if _matches(stored, query):
                _apply_update(stored, update, is_insert=False)
                return deepcopy(stored)
        return None

    def delete_many(self, query: dict[str, Any]):
        kept: list[dict[str, Any]] = []
        deleted = 0
        for stored in self.docs:
            if _matches(stored, query):
                deleted += 1
                continue
            kept.append(stored)
        self.docs = kept
        return types.SimpleNamespace(deleted_count=deleted)

    def count_documents(self, query: dict[str, Any], limit: int | None = None) -> int:
        count = len(self.find(query))
        return min(count, int(limit)) if limit else count

    def distinct(self, field: str, query: dict[str, Any] | None = None) -> list[Any]:
        values: list[Any] = []
        for row in self.find(query or {}):
            value = _get_value(row, field)
            if isinstance(value, list):
                for item in value:
                    if item not in values:
                        values.append(item)
            elif value not in values and value not in (None, ""):
                values.append(value)
        return values

    def create_index(self, *args: Any, **kwargs: Any) -> str:
        name = kwargs.get("name") or f"idx_{len(self._indexes) + 1}"
        self._indexes[name] = {"args": args, "kwargs": kwargs}
        return name

    def drop_index(self, name: str) -> None:
        self._indexes.pop(name, None)

    def index_information(self) -> dict[str, dict[str, Any]]:
        return deepcopy(self._indexes)


class InMemoryMongoDatabase:
    def __init__(self) -> None:
        self.collections: dict[str, InMemoryCollection] = {}

    def __getitem__(self, name: str) -> InMemoryCollection:
        return self.get_collection(name)

    def get_collection(self, name: str) -> InMemoryCollection:
        if name not in self.collections:
            self.collections[name] = InMemoryCollection(name)
        return self.collections[name]


def _matches(document: dict[str, Any], query: dict[str, Any]) -> bool:
    for key, expected in query.items():
        if key == "$or":
            if not any(_matches(document, clause) for clause in list(expected or [])):
                return False
            continue
        actual = _get_value(document, key)
        if isinstance(expected, dict):
            if not _match_operator(actual, expected):
                return False
            continue
        if actual != expected:
            return False
    return True


def _match_operator(actual: Any, expected: dict[str, Any]) -> bool:
    for op, value in expected.items():
        if op == "$in":
            if actual not in list(value or []):
                return False
        elif op == "$ne":
            if actual == value:
                return False
        elif op == "$lte":
            if actual is None or actual > value:
                return False
        elif op == "$gte":
            if actual is None or actual < value:
                return False
        elif op == "$regex":
            flags = 0
            options = str(expected.get("$options") or "")
            if "i" in options.lower():
                flags |= re.IGNORECASE
            if actual is None or not re.search(str(value), str(actual), flags):
                return False
        elif op == "$elemMatch":
            if not isinstance(actual, list):
                return False
            if isinstance(value, dict) and "$regex" in value:
                pattern = str(value.get("$regex") or "")
                flags = re.IGNORECASE if "i" in str(value.get("$options") or "").lower() else 0
                if not any(re.search(pattern, str(item), flags) for item in actual):
                    return False
            elif not any(_matches(item, value) if isinstance(item, dict) else item == value for item in actual):
                return False
        elif op == "$options":
            continue
        else:
            return False
    return True


def _apply_update(document: dict[str, Any], update: dict[str, Any], *, is_insert: bool) -> None:
    for key, value in dict(update.get("$set", {})).items():
        _set_value(document, key, deepcopy(value))
    if is_insert:
        for key, value in dict(update.get("$setOnInsert", {})).items():
            if _get_value(document, key) in (None, ""):
                _set_value(document, key, deepcopy(value))
    for key, value in dict(update.get("$inc", {})).items():
        current = _get_value(document, key) or 0
        _set_value(document, key, current + value)
    for key, value in dict(update.get("$push", {})).items():
        current = list(_get_value(document, key) or [])
        if isinstance(value, dict) and "$each" in value:
            current.extend(deepcopy(list(value.get("$each") or [])))
        else:
            current.append(deepcopy(value))
        _set_value(document, key, current)
    for key, value in dict(update.get("$addToSet", {})).items():
        current = list(_get_value(document, key) or [])
        if isinstance(value, dict) and "$each" in value:
            for candidate in deepcopy(list(value.get("$each") or [])):
                if candidate not in current:
                    current.append(candidate)
        else:
            candidate = deepcopy(value)
            if candidate not in current:
                current.append(candidate)
        _set_value(document, key, current)


def _get_value(document: dict[str, Any], dotted_key: str) -> Any:
    current: Any = document
    for part in str(dotted_key).split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _set_value(document: dict[str, Any], dotted_key: str, value: Any) -> None:
    parts = str(dotted_key).split(".")
    current = document
    for part in parts[:-1]:
        node = current.get(part)
        if not isinstance(node, dict):
            node = {}
            current[part] = node
        current = node
    current[parts[-1]] = value


def _sort_key(document: dict[str, Any], field: str) -> Any:
    value = _get_value(document, field)
    if value is None:
        return ""
    return value
