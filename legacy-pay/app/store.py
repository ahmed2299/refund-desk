"""Persistent SQLite-backed idempotent ledger for the legacy-pay mock provider.

Stores every settled payout keyed by `idempotency_key` with a UNIQUE constraint so
concurrent calls or retries after a dropped response can never create a second payout.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal


@dataclass(frozen=True)
class LedgerRecord:
    idempotency_key: str
    provider_reference: str
    order_number: str
    amount: str
    currency: str
    paid_at: str
    created_new: bool


class PayoutLedger:
    def __init__(self, db_path: str | None = None) -> None:
        default_path = os.path.join(tempfile.gettempdir(), "legacy_pay_ledger.db")
        self.db_path = db_path or os.getenv("LEGACY_PAY_DB_PATH", default_path)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        parent = os.path.dirname(self.db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS payouts (
                    idempotency_key TEXT PRIMARY KEY,
                    provider_reference TEXT NOT NULL UNIQUE,
                    order_number TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    paid_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def record_or_get(
        self,
        *,
        idempotency_key: str,
        order_number: str,
        amount: Decimal,
        currency: str = "EGP",
    ) -> LedgerRecord:
        """Atomically persist a payout once per idempotency_key, or return the existing receipt."""
        normalized_amount = f"{amount.quantize(Decimal('0.01'))}"
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM payouts WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                return LedgerRecord(
                    idempotency_key=existing["idempotency_key"],
                    provider_reference=existing["provider_reference"],
                    order_number=existing["order_number"],
                    amount=existing["amount"],
                    currency=existing["currency"],
                    paid_at=existing["paid_at"],
                    created_new=False,
                )

            provider_reference = f"LP-{uuid.uuid4().hex[:12].upper()}"
            paid_at = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                INSERT INTO payouts (
                    idempotency_key, provider_reference, order_number, amount, currency, paid_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    idempotency_key,
                    provider_reference,
                    order_number,
                    normalized_amount,
                    currency,
                    paid_at,
                ),
            )
            conn.commit()
            return LedgerRecord(
                idempotency_key=idempotency_key,
                provider_reference=provider_reference,
                order_number=order_number,
                amount=normalized_amount,
                currency=currency,
                paid_at=paid_at,
                created_new=True,
            )

    def get(self, idempotency_key: str) -> LedgerRecord | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM payouts WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if row is None:
                return None
            return LedgerRecord(
                idempotency_key=row["idempotency_key"],
                provider_reference=row["provider_reference"],
                order_number=row["order_number"],
                amount=row["amount"],
                currency=row["currency"],
                paid_at=row["paid_at"],
                created_new=False,
            )

    def count(self) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM payouts").fetchone()
            return int(row["cnt"])
