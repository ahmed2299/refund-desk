"""MongoDB persistence for LLM prompt runs, raw outputs, token counts, and latency."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from pymongo import DESCENDING, MongoClient
from pymongo.errors import PyMongoError

from .config import Settings

logger = logging.getLogger("assistant.mongo")


class TriageLogRepository:
    def __init__(self, settings: Settings) -> None:
        self._uri = settings.mongo_uri
        self._db_name = settings.mongo_db
        self._client: Optional[MongoClient[dict[str, Any]]] = None

    def _collection(self):
        if self._client is None:
            self._client = MongoClient(self._uri, serverSelectionTimeoutMS=2000)
        return self._client[self._db_name]["triage_runs"]

    def record_run(self, document: dict[str, Any]) -> Optional[str]:
        """Store an immutable triage run document. Never blocks triage if Mongo is briefly slow."""
        doc = {**document, "created_at": datetime.now(timezone.utc)}
        try:
            result = self._collection().insert_one(doc)
            return str(result.inserted_id)
        except PyMongoError as exc:
            logger.warning("Failed to write triage run to MongoDB: %s", exc)
            return None

    def list_recent(self, limit: int = 50) -> list[dict[str, Any]]:
        try:
            cursor = self._collection().find().sort("created_at", DESCENDING).limit(limit)
            items: list[dict[str, Any]] = []
            for row in cursor:
                row["_id"] = str(row["_id"])
                if isinstance(row.get("created_at"), datetime):
                    row["created_at"] = row["created_at"].isoformat()
                items.append(row)
            return items
        except PyMongoError as exc:
            logger.warning("Failed to read triage runs from MongoDB: %s", exc)
            return []

    def ping(self) -> bool:
        try:
            if self._client is None:
                self._client = MongoClient(self._uri, serverSelectionTimeoutMS=1500)
            self._client.admin.command("ping")
            return True
        except PyMongoError:
            return False
