# PayLink

PayLink is a year-work software engineering project: a bill-payment and digital-wallet backend for customers in Egypt. Customers can use a wallet to inquire about and pay electricity, water, mobile top-up, and internet bills through biller integrations or an agent.

The project focuses on safe money movement, clear payment status, modular biller integrations, automated tests, and a repeatable local deployment.

## Project status

**Selected stack:** Python 3, FastAPI, and PostgreSQL.

**Current milestone:** Accounts and Wallet, Payment Processing, Biller Integration, Notifications, and Reconciliation are connected. The API quotes and pays through three HTTP biller mocks. Independent workers deliver simulated receipts and reconcile settlement files. See the [Biller Integration handoff](docs/biller-integration.md) and [Student 4 handoff](docs/payment-followup.md).

**Phase 2 submission:** [Final report](output/pdf/paylink-phase-2-final-report.pdf) · [Implementation map](docs/phase-2-map.md) · [Pattern evidence](docs/phase-2-patterns.md) · [Demo runbook](docs/phase-2-demo.md) · [Local deployment](docs/local-deployment.md)

## Features in scope

- Customer registration and verification levels.
- Wallet top-ups, available and held balances, and transaction history.
- A ledger as the source of wallet balance calculations.
- Billers and services with their required inquiry fields and payment limits.
- Bill inquiry, fee calculation, fraud checks, and wallet-funded bill payment.
- Idempotent payment requests and an explicit payment lifecycle.
- Biller adapters for different protocols and response styles.
- SMS and push notifications, including retry handling.
- Admin configuration, support payment search, audit logging, and reconciliation.
- Agent-assisted bill payments and commission tracking.

## Payment safety rules

- Use exact decimal types for money; do not use floating-point values.
- Record balance changes in the wallet ledger; derive balances from ledger entries.
- Hold the payment total before calling the biller.
- A live-biller timeout changes the payment to **Unknown**. Keep its funds held until evidence confirms success or failure; do not automatically refund it.
- Accept only the payment-state transitions defined in the requirements pack.
- A repeated payment request with the same idempotency key must not create a second charge.

## Biller integrations

The required integrations are:

| Biller | Service | Protocol / behavior |
|---|---|---|
| ElectroCo | Electricity | REST/JSON; immediate response |
| AquaCo | Water | SOAP-style XML over HTTP; slower response and bill-specific validation |
| TopUpNet | Mobile top-up | REST/JSON; asynchronous callback result |
| NetCo | Internet | Optional daily settlement-file flow |

## Design direction

The Phase 1 design targets a layered or hexagonal modular monolith. Planned module boundaries include Accounts and Wallet, Biller Catalog, Payment Processing, Biller Integration, Fees and Commissions, Notifications, Fraud Checks, and Reconciliation. The language/framework choice is Python 3 with FastAPI.

## Project documents

- [Requirements pack (Markdown)](docs/requirements.md) - problem summary, stakeholders, all functional requirements as user stories, Given/When/Then acceptance criteria, business rules, NFRs, technical constraints, and open questions.
- [Requirements pack (PDF)](output/pdf/paylink-requirements-pack.pdf) - report version of the requirements pack.
- [Design diagrams (PlantUML)](docs/design/) - editable sources for use-case, domain class, pay-a-bill sequence, refund-failed-payment sequence, payment state, and ER diagrams.
- [AI prompt log](docs/prompt-log.md) - record of AI prompts, tools/models, answer summaries, and the team's verdicts.

## Repository layout

```text
.
├── .github/
│   └── workflows/
│       └── ci.yml
├── docs/
│   ├── requirements.md
│   ├── prompt-log.md
│   └── design/
│       ├── domain-class-diagram.puml
│       ├── er-diagram.puml
│       ├── pay-bill-sequence.puml
│       ├── payment-state.puml
│       ├── refund-sequence.puml
│       └── use-case.puml
├── output/
│   └── pdf/
│       └── paylink-requirements-pack.pdf
├── tests/
│   └── test_main.py
├── .dockerignore
├── .env.example
├── .gitignore
├── compose.yaml
├── Dockerfile
├── main.py
├── README.md
└── requirements.txt
```

## Quick Start (Docker)

With Docker Compose running, open a terminal in a fresh checkout and run these two commands on Windows, macOS, or Linux:

```text
docker compose --env-file .env.example up --build --detach --wait
docker compose --env-file .env.example ps
```

Compose applies the migrations and starts the API, database, three biller mocks, and follow-up workers. Open [Swagger UI](http://127.0.0.1:8000/docs) or check [database health](http://127.0.0.1:8000/health/db).

The example configuration is for the local demo. If this checkout already has a database volume and a working `.env`, use `--env-file .env` in both commands to keep its PostgreSQL credentials. Set `ELECTROCO_SIGNING_SECRET` and `TOPUPNET_CALLBACK_SECRET` in that file if they are missing. See the [deployment guide](docs/local-deployment.md) for your own environment values and the Windows setup without Docker.

### Verify the Setup
- **API Health Check:** `http://localhost:8000/health` → `{"status": "ok"}`
- **Database Health Check:** `http://localhost:8000/health/db` → `{"status": "ok", "database": "connected"}`
- **Interactive API Docs:** `http://localhost:8000/docs`
- **Current migration:** `docker compose --env-file .env.example exec api alembic current`

In Swagger, register a customer at `POST /accounts/register`, then use **Authorize** with the customer's email and password. Use `POST /wallet/top-ups/card` with `{"amount":"100.00","reference":"demo-top-up-1"}` and check `GET /wallet` and `GET /wallet/transactions`. The API uses HTTP Basic for the localhost demo. Use test credentials only.

### Useful Commands
- **View container logs:** `docker compose --env-file .env.example logs -f`
- **Stop containers:** `docker compose --env-file .env.example down`

## Financial and refund modeling notes

- The service fee is included in the amount held from the customer. On successful payment, the customer wallet is charged the full payment total; the fee portion is recorded as PayLink fee income in the platform account, not credited back to the customer wallet. Agent commission is a separate credit to the agent wallet.
- A failed biller payment releases the existing hold. The payment lifecycle may label the outcome `Refunded`, but this is a failed-payment recovery and is not the same workflow as a customer-requested refund of an already `Completed` payment. The latter is a separate request that requires support approval under US-27.
- The ER design uses one `users` table for the user roles (single-table role mapping). Each user has one wallet. A customer's `verification_level` selects the applicable limit rule; it is not a separate many-to-many assignment.

## Using AI responsibly

AI output is a draft. Verify it against the project brief, correct mistakes, and run and test generated code before trusting it. Record prompts and verdicts in the prompt log. Do not paste passwords, real personal data, or another team's code into an AI tool.
