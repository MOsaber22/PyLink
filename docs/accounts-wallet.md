# Accounts and Wallet handoff

The first Alembic revision creates six tables for users, wallets, holds, top-ups, ledger entries, and audit logs. A customer starts at the basic verification level and receives one EGP wallet in the same transaction. The API serializes balances and transaction amounts as decimal strings. Domain logic uses `Decimal` and PostgreSQL `NUMERIC(12, 2)` for individual movements.

## Local API

| Endpoint | Access and behavior |
| --- | --- |
| `POST /accounts/register` | Public. Takes `full_name`, `phone`, `email`, and `password` and creates a customer. Use 8–128 printable ASCII characters for the demo password. |
| `GET /accounts/me` | Authenticated account profile. |
| `POST /accounts/{user_id}/verify` | Admin. Takes a `reason`, sets a customer to `verified`, and writes an audit record. |
| `GET /wallet` | Authenticated account's EGP wallet and available and held balances. |
| `GET /wallet/transactions` | Authenticated account's latest movements. Pass the last returned `ledger_entry_id` as `before` for the next page. |
| `POST /wallet/top-ups/card` | Customer. Simulates funding their own wallet. |
| `POST /wallet/{customer_id}/top-ups/agent-cash` | Agent. Simulates collecting cash and funding the target customer wallet. |

Top-ups accept `amount` and `reference`. Send fractional amounts as strings, such as `"50.25"`. Set `simulate_failure` to `true` to exercise a declined top-up. An identical retry returns the original top-up. A changed request using the same wallet reference returns HTTP 409. Use fictitious amounts and payment references.

Create local operator accounts after starting Compose. The command prompts for a password. Run it with `agent` or `support` and distinct contact details for the other roles.

```powershell
docker compose exec api python -m accounts_wallet.create_operator admin --name "Demo Admin" --email admin@example.test --phone 01000000010
```

HTTP Basic uses the account email as the username. The Compose API listens on host loopback, and passwords are stored as Argon2 hashes. The role dependency is `accounts_wallet.api.current_user`.

## Payment Processing interface

- Use `hold_funds`, `capture_funds`, and `release_funds` in `accounts_wallet.wallet`. Each takes a SQLAlchemy session, wallet ID, stable payment reference, and actor user ID. `hold_funds` also takes the full amount to reserve.
- The caller owns the transaction. Persist the payment update and wallet movement together, then commit the transaction containing the hold before calling a biller. Handle `InsufficientFunds` as a payment rejection. PostgreSQL row locks serialize writes to one wallet even when two API workers use separate connections.
- Once a biller result is known, call capture or release in the transaction that records the outcome. An `Unknown` payment leaves the hold in place. Reapplying the same terminal action is idempotent. The opposite terminal action raises `Conflict`.
- A capture removes the total from the customer's held balance. Payment Processing still needs its fee-income and agent-commission postings when that module is integrated.
- Each ledger entry is paired with an audit row with actor, timestamp, reason, and target. To determine balances, sum the available and held deltas independently. The wallet row is the lock target and stores no balance.

The hold uses the PayLink payment reference because the Payments table will be introduced in a later revision. Compared with the Phase 1 ER diagram, the ledger uses explicit available and held deltas. The two amounts let the database derive both balances from the same ledger.

## Verification and report evidence

The PostgreSQL integration tests use a dedicated schema and apply the real Alembic revision. Hard case #4 gives two workers separate connections and has them compete for the same funded wallet. One reserves and captures EGP 80.00, one is rejected for insufficient funds, and the remaining balance is EGP 20.00 available and EGP 0.00 held. The test verifies that the winning reference appears in the ledger and every movement has an actor, reason, and timestamp.

The tests also cover registration and role checks, approved and declined top-ups, duplicate top-up requests, history, and hold release. The local verification run on PostgreSQL 16.16 passed all four tests, including the Phase 1 health test. Alembic downgraded to `base` and upgraded to `head` successfully, `alembic check` found no schema drift, and `/health/db` returned HTTP 200. CI starts a PostgreSQL 16 service for these tests. For local runs, set `TEST_DATABASE_URL` to a PostgreSQL connection URL with permission to create an isolated schema, then run `python -m pytest -q`.
