# E-commerce Integration Lab

An AI-assisted personal portfolio and learning demonstration for validating synthetic commerce events and reconciling order records. Inspired by common integration problems, not by any confidential employer or client code or data.

## Scenario

An upstream system delivers JSON events and a separate reference export describes expected orders. The receiver validates the event against a product catalog, persists order state and deduplicates retried events. Reconciliation identifies orders missing on either side or records with conflicting totals, currencies or statuses.

```text
Synthetic catalog + JSONL events
        |
        v
Validation -> reject invalid data
        |
        v
SQLite event ledger + order state (atomic transaction)
        |
        v
Compare with reference export -> discrepancy report
```

## Run locally

Python 3.10+; no external packages, accounts or credentials needed.

```bash
python integration.py --catalog catalog.json --events events.jsonl --expected expected.json
python -m unittest -v
```

Add `--db demo.sqlite3` to persist records between runs. Re-running the same valid events produces duplicate outcomes rather than creating new orders.

The sample intentionally includes one duplicate, one rejected amount, one status mismatch and one missing order. Amounts use integer minor currency units (e.g. 2500 represents EUR 25.00). The reference export is local synthetic data, not a live payment or commerce service.

## Design decisions

- SQLite transactions ensure that the event ledger and order state update together.
- Event IDs and payload hashes distinguish an exact retry from re-use of an ID with a different payload.
- Explicit order status transition rules reject regressions.
- A separate reconciliation pass compares the local state with the reference, without mutating either side.
- Unit tests cover validation, retries, conflicting IDs, order state, mismatches and duplicate SKUs.

## Boundaries

This is a local, deliberately simplified simulation, not a production-ready integration or webhook server. It assumes a single SKU per order, a fixed catalog snapshot and totals without shipping, promotions or VAT adjustments. It does not authenticate external events, call external APIs, protect real customer data, or implement a dead-letter queue, signing, retries/backoff, monitoring or provider-specific state machines. Rejected malformed events are reported to stdout, not persisted. A real implementation needs authenticated transport, versioned catalog/pricing and a durable rejection/retry workflow. Test data is entirely synthetic.

## Validation

Eleven automated unit tests and the included synthetic sample were run locally using Python 3.12. The tests are reproducible using the commands above.
