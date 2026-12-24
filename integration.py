"""Synthetic event intake and order reconciliation demo. Standard library only."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
    order_id TEXT NOT NULL, outcome TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY, amount_minor INTEGER NOT NULL,
    currency TEXT NOT NULL, status TEXT NOT NULL
);
"""
STATUSES = {"pending", "paid", "failed", "refunded"}
TRANSITIONS = {
    "pending": {"pending", "paid", "failed"},
    "paid": {"paid", "refunded"},
    "failed": {"failed"},
    "refunded": {"refunded"},
}


def load_catalog(path: Path) -> dict[str, dict[str, Any]]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError("catalog must be a JSON list")
    catalog = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("catalog entry must be an object")
        sku, price, currency = row.get("sku"), row.get("price_minor"), row.get("currency")
        if not isinstance(sku, str) or not sku.strip() or sku in catalog:
            raise ValueError("catalog SKU is missing or duplicated")
        if type(price) is not int or price <= 0:
            raise ValueError(f"invalid price for {sku}")
        if not isinstance(currency, str) or len(currency) != 3 or not currency.isascii() or not currency.isalpha() or currency != currency.upper():
            raise ValueError(f"invalid currency for {sku}")
        catalog[sku] = {"price_minor": price, "currency": currency}
    return catalog


def validate(event: Any, catalog: dict) -> tuple[str, str, int, str, str]:
    if not isinstance(event, dict):
        raise ValueError("event must be an object")
    event_id, order_id, status = (event.get(k) for k in ("event_id", "order_id", "status"))
    if any(not isinstance(v, str) or not v.strip() for v in (event_id, order_id)):
        raise ValueError("event_id and order_id are required")
    if not isinstance(status, str) or status not in STATUSES:
        raise ValueError("unsupported status")
    sku = event.get("sku")
    if not isinstance(sku, str) or sku not in catalog:
        raise ValueError("unknown SKU")
    quantity, total = event.get("quantity"), event.get("amount_minor")
    if type(quantity) is not int or quantity <= 0 or type(total) is not int or total <= 0:
        raise ValueError("quantity and amount_minor must be positive integers")
    item = catalog[sku]
    if event.get("currency") != item["currency"] or total != quantity * item["price_minor"]:
        raise ValueError("catalog amount or currency mismatch")
    return event_id, order_id, total, item["currency"], status


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    return db


def process(db: sqlite3.Connection, event: Any, catalog: dict) -> dict:
    # BEGIN IMMEDIATE serializes writers; event and order share one transaction.
    try:
        event_id, order_id, total, currency, status = validate(event, catalog)
    except ValueError as exc:
        return {"outcome": "rejected", "reason": str(exc)}
    fingerprint = hashlib.sha256(json.dumps(event, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    db.execute("BEGIN IMMEDIATE")
    try:
        prior = db.execute("SELECT fingerprint FROM events WHERE event_id = ?", (event_id,)).fetchone()
        if prior:
            result = "duplicate" if prior[0] == fingerprint else "event_id_conflict"
            db.commit()
            return {"event_id": event_id, "order_id": order_id, "outcome": result}
        existing = db.execute("SELECT amount_minor, currency, status FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if existing and (existing[0], existing[1]) != (total, currency):
            outcome = "order_amount_conflict"
        elif existing and status not in TRANSITIONS[existing[2]]:
            outcome = "invalid_transition"
        elif not existing and status == "refunded":
            outcome = "invalid_transition"
        else:
            db.execute(
                "INSERT INTO orders VALUES (?, ?, ?, ?) ON CONFLICT(order_id) DO UPDATE SET status=excluded.status",
                (order_id, total, currency, status),
            )
            outcome = "accepted"
        db.execute("INSERT INTO events VALUES (?, ?, ?, ?)", (event_id, fingerprint, order_id, outcome))
        db.commit()
        return {"event_id": event_id, "order_id": order_id, "outcome": outcome}
    except Exception:
        db.rollback()
        raise


def reconcile(db: sqlite3.Connection, expected: Any) -> list[dict]:
    if not isinstance(expected, list):
        raise ValueError("expected orders must be a JSON list")
    reference = {}
    for row in expected:
        if not isinstance(row, dict):
            raise ValueError("expected entry must be an object")
        oid, amount, currency, status = (row.get(k) for k in ("order_id", "amount_minor", "currency", "status"))
        if (not isinstance(oid, str) or not oid.strip() or oid in reference
                or type(amount) is not int or amount <= 0
                or not isinstance(currency, str) or len(currency) != 3
                or not isinstance(status, str) or status not in STATUSES):
            raise ValueError("invalid or duplicate reference order")
        reference[oid] = (amount, currency, status)
    actual = {row[0]: row[1:] for row in db.execute("SELECT order_id, amount_minor, currency, status FROM orders")}
    findings = []
    for oid in sorted(reference.keys() | actual.keys()):
        if oid not in actual:
            findings.append({"order_id": oid, "issue": "missing_local"})
        elif oid not in reference:
            findings.append({"order_id": oid, "issue": "missing_reference"})
        elif reference[oid] != actual[oid]:
            findings.append({"order_id": oid, "issue": "mismatch",
                             "expected": list(reference[oid]), "actual": list(actual[oid])})
    return findings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True, help="One JSON event per line")
    parser.add_argument("--expected", type=Path, required=True, help="Reference order JSON list")
    parser.add_argument("--db", default=":memory:")
    args = parser.parse_args()
    catalog = load_catalog(args.catalog)
    db = connect(args.db)
    try:
        with args.events.open(encoding="utf-8") as source:
            for line_no, line in enumerate(source, 1):
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    print(json.dumps({"line": line_no, "outcome": "rejected", "reason": "invalid JSON"}))
                    continue
                print(json.dumps(process(db, event, catalog)))
        print(json.dumps({"reconciliation": reconcile(db, json.loads(args.expected.read_text(encoding="utf-8")))}, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
