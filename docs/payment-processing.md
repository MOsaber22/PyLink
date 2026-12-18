# Payment Processing

The first runnable flow uses an in-process ElectroCo simulator that quotes EGP 50.00. The adapter interface is ready for the separate Biller Integration module.

## Try one payment

1. Register a customer and top up their wallet by EGP 100.00. Use the customer's Basic Auth credentials for the following requests.
2. Send `POST /payments/quotes` with `{"biller":"electroco","bill_reference":"test-meter"}`. The response gives a `quote_id`, an EGP 2.50 fee, and an EGP 52.50 total.
3. Send `POST /payments` with `{"quote_id":1,"confirmed_total":"52.50"}`, using the ID you received. Add the `Idempotency-Key` header with a value such as `electroco-demo-1`. The response shows `Completed`. Use its reference at `GET /payments/{reference}`.
4. Repeat the same payment request with the same key. The payment reference stays the same. `GET /wallet` shows EGP 47.50 available and zero held.

An agent can include a customer ID in the quote request. The customer reviews it with `GET /payments/quotes/{quote_id}` and approves the total with `POST /payments/quotes/{quote_id}/approve` before the agent submits it. Support and admin accounts can see transitions and money movements via `GET /support/payments/{reference}` and apply or lift account restrictions via `PUT /support/accounts/{user_id}/restriction`.

The second Alembic revision adds quotes, payments, state history, settlements, and an outbox. Apply it locally with `python -m alembic upgrade head` before running the updated API. Run `python -m pytest -v` with `TEST_DATABASE_URL` configured against PostgreSQL for the integration tests.

## Payment consistency

- The quote stores the bill amount, fee, commission, customer, and expiry. The customer confirms the total. One quote can produce one payment. An idempotency key is scoped to the customer. A retry during processing returns the existing payment's current state. A changed request gets HTTP 409.
- The payment and hold commit together before the biller call. Rejection records a reason and skips the biller. Failure releases the hold and records both `Failed` and `Refunded`. A timeout keeps the hold in `Unknown`.
- A trusted result locks the payment, then posts the matching wallet movement and state transition in the same transaction. Completed payments record gross fee income and commission in the settlement. Agent commission credits the agent wallet once. Each money movement has an audit record.
- Daily limits count bill principal reserved or completed during the Africa/Cairo calendar day. In-flight and unknown payments count until failure is confirmed. The velocity check counts attempts per customer, including rejected attempts, while idempotent retries reuse the original attempt.
- The default rules are in `payment_processing/policy.json`. Set `PAYLINK_PAYMENT_POLICY` to the path of a replacement file to configure them. A promotion starts inclusively and ends exclusively. Quoted fees stay fixed until the five-minute quote expires.

## Integration contracts

- **Biller Integration:** Implement `BillerGateway` and replace the FastAPI dependency `get_biller_gateway`. Map inquiry results to a service type and exact bill amount. Honor the supplied timeout. Return `accepted` for a pending acknowledgement. Send trusted callback, retry, or reconciliation evidence to `apply_biller_result` within a database transaction. Pass the stable PayLink payment reference on every biller call. A process crash after committing the hold can leave a payment in `SentToBiller`. Re-query using the original reference before taking another action. The status scheduler and callback authentication belong to the adapter work.
- **Notifications and Reconciliation:** Poll `payment_events` where `published_at` is null. Join through the transition to the payment, use the event ID for deduplication, and mark publication after the broker accepts it. The events cover `Unknown`, `Completed`, and `Refunded`. The outbox commits with payment and wallet updates. The dispatcher and consumers belong to the event integration work.
- **Testing:** The PostgreSQL API tests exercise duplicate requests, a duplicate arriving while the first adapter call is in progress, timeout and release, fee and commission postings, fraud limits, and role checks.

## Design pattern evidence

| Pattern | Problem and implemented design | Code |
| --- | --- | --- |
| State | A payment outcome can arrive more than once or arrive late. The transition table validates the permitted lifecycle edges and records each accepted change with its history. | `payment_processing/service.py` |
| Strategy | Fixed, percentage, and tiered fees vary independently. Configured strategy objects expose one calculation interface. The promotion rule and piaster rounding are applied to the result in one place. | `payment_processing/policy.py` |

The implementation was generated in response to the request to connect Student 2’s payment flow to the existing Wallet. The team should use its review notes and actual Git diffs for the final report's before/after and AI critique evidence.
