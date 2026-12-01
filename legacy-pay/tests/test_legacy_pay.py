from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient

from app import main as legacy_main
from app.store import PayoutLedger

TOKEN = "dev-legacy-pay-service-token-change-me"
HEADERS = {"X-Service-Token": TOKEN}


def _fresh_client(tmp_path: Path) -> TestClient:
    os.environ["LEGACY_PAY_MIN_DELAY_SECONDS"] = "0"
    os.environ["LEGACY_PAY_MAX_DELAY_SECONDS"] = "0"
    os.environ["LEGACY_PAY_FAILURE_RATE"] = "0"
    os.environ["LEGACY_PAY_DROP_AFTER_PAY_RATE"] = "0"
    os.environ["LEGACY_PAY_DROP_DELAY_SECONDS"] = "0.05"
    legacy_main.ledger = PayoutLedger(str(tmp_path / "ledger.db"))
    return TestClient(legacy_main.app)


def test_unauthorized_call_rejected(tmp_path: Path) -> None:
    client = _fresh_client(tmp_path)
    resp = client.post(
        "/refunds",
        json={"idempotency_key": "ref-1", "order_number": "1001", "amount": "50.00"},
    )
    assert resp.status_code == 401


def test_idempotent_replay_pays_once(tmp_path: Path) -> None:
    client = _fresh_client(tmp_path)
    payload = {"idempotency_key": "ref-abc", "order_number": "1001", "amount": "33.33"}

    r1 = client.post("/refunds", json=payload, headers={**HEADERS, "X-Simulate-Mode": "instant"})
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["idempotent_replay"] is False

    r2 = client.post("/refunds", json=payload, headers={**HEADERS, "X-Simulate-Mode": "instant"})
    assert r2.status_code == 200
    body2 = r2.json()
    assert body2["idempotent_replay"] is True
    assert body2["provider_reference"] == body1["provider_reference"]
    assert legacy_main.ledger.count() == 1


def test_pay_then_timeout_followed_by_retry_is_still_paid_once(tmp_path: Path) -> None:
    client = _fresh_client(tmp_path)
    payload = {"idempotency_key": "ref-drop-1", "order_number": "1002", "amount": "150.00"}

    # Attempt 1: pays in ledger then drops with 504
    r1 = client.post(
        "/refunds", json=payload, headers={**HEADERS, "X-Simulate-Mode": "pay_and_timeout"}
    )
    assert r1.status_code == 504
    assert legacy_main.ledger.count() == 1

    # Attempt 2: retry with same idempotency_key returns existing receipt without second payout
    r2 = client.post("/refunds", json=payload, headers={**HEADERS, "X-Simulate-Mode": "instant"})
    assert r2.status_code == 200
    assert r2.json()["idempotent_replay"] is True
    assert legacy_main.ledger.count() == 1


def test_float_amount_rejected(tmp_path: Path) -> None:
    client = _fresh_client(tmp_path)
    resp = client.post(
        "/refunds",
        json={"idempotency_key": "ref-float", "order_number": "1004", "amount": 33.33},
        headers={**HEADERS, "X-Simulate-Mode": "instant"},
    )
    assert resp.status_code == 422
