import json
import tempfile
import unittest
from pathlib import Path

from integration import connect, load_catalog, process, reconcile


CATALOG = {"DEMO-1": {"price_minor": 2500, "currency": "EUR"}}


def event(**changes):
    data = {"event_id": "evt-1", "order_id": "ord-1", "sku": "DEMO-1",
            "quantity": 2, "amount_minor": 5000, "currency": "EUR", "status": "pending"}
    return data | changes


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")

    def tearDown(self):
        self.db.close()

    def process(self, data):
        return process(self.db, data, CATALOG)["outcome"]

    def test_new_order(self):
        self.assertEqual(self.process(event()), "accepted")
        self.assertEqual(self.db.execute("SELECT status FROM orders").fetchone()[0], "pending")

    def test_retry_is_idempotent(self):
        self.assertEqual(self.process(event()), "accepted")
        self.assertEqual(self.process(event()), "duplicate")
        self.assertEqual(self.db.execute("SELECT count(*) FROM orders").fetchone()[0], 1)

    def test_reused_event_id_conflict(self):
        self.process(event())
        self.assertEqual(self.process(event(status="paid")), "event_id_conflict")

    def test_valid_status_update(self):
        self.process(event())
        self.assertEqual(self.process(event(event_id="evt-2", status="paid")), "accepted")
        self.assertEqual(self.db.execute("SELECT status FROM orders").fetchone()[0], "paid")

    def test_state_regression_rejected(self):
        self.process(event(status="paid"))
        self.assertEqual(self.process(event(event_id="evt-2")), "invalid_transition")

    def test_amount_immutable(self):
        self.process(event())
        self.assertEqual(self.process(event(event_id="evt-2", quantity=1, amount_minor=2500)), "order_amount_conflict")

    def test_bad_catalog_amount(self):
        self.assertEqual(self.process(event(amount_minor=1)), "rejected")
        self.assertEqual(self.db.execute("SELECT count(*) FROM orders").fetchone()[0], 0)

    def test_unexpected_sku(self):
        self.assertEqual(self.process(event(sku="ABSENT")), "rejected")

    def test_boolean_quantity_rejected(self):
        self.assertEqual(self.process(event(quantity=True)), "rejected")

    def test_missing_and_mismatched_orders(self):
        self.process(event(status="paid"))
        self.process(event(event_id="evt-3", order_id="extra"))
        expected = [{"order_id": "ord-1", "amount_minor": 5000, "currency": "EUR", "status": "pending"},
                    {"order_id": "missing", "amount_minor": 5000, "currency": "EUR", "status": "paid"}]
        self.assertEqual({row["order_id"]: row["issue"] for row in reconcile(self.db, expected)},
                         {"ord-1": "mismatch", "missing": "missing_local", "extra": "missing_reference"})

    def test_catalog_rejects_duplicate_sku(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalog.json"
            path.write_text(json.dumps([{"sku": "X", "price_minor": 10, "currency": "EUR"}] * 2))
            with self.assertRaisesRegex(ValueError, "duplicated"):
                load_catalog(path)


if __name__ == "__main__":
    unittest.main()
