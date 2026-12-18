# ADR 0003 · Deliver payment events through PostgreSQL

**Status:** Accepted for Phase 2.

Payment Processing commits payment status, wallet changes, and the outbox event together. Notifications and Reconciliation run as independently deployable workers and each processes that event stream.

## Options

1. **PostgreSQL durable event bus.** Reuse the outbox and store one receipt per event and consumer. Workers claim rows using `FOR UPDATE SKIP LOCKED`. Receipts and consumer changes commit together. This avoids operating another datastore and adds polling load to the payment database. [PostgreSQL locking clause](https://www.postgresql.org/docs/16/sql-select.html#SQL-FOR-UPDATE-SHARE)
2. **Redis Streams with an outbox publisher.** Consumer groups give workers an independent stream queue and blocking reads. This adds a broker and publisher to deployment. A retry between publishing and acknowledging the PostgreSQL row may deliver the event again, so consumers still need idempotency.

## Decision and consequences

Use PostgreSQL for this phase. Each worker inserts a receipt keyed by consumer and event ID in the same transaction as its notification job or reconciliation watch update. A failed transaction can be retried. The earlier `published_at` column is reserved for a future external broker.

**Performance:** Workers poll small batches every two seconds and reconcile one payment per transaction. Throughput also depends on authentication, the database, and biller latency.

**Availability:** An SMS outage leaves the payment complete. Notification retries and reconciliation backlog survive worker restarts. PostgreSQL is the common availability dependency.

**Modifiability:** A new consumer can subscribe to the persisted events without editing Payment Processing. Reconciliation uses the existing result handler to preserve wallet and state rules.
