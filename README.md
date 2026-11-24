# PayLink

PayLink is a year-work software engineering project: a bill-payment and digital-wallet backend for customers in Egypt. Customers can use a wallet to inquire about and pay electricity, water, mobile top-up, and internet bills through biller integrations or an agent.

The project focuses on safe money movement, clear payment status, modular biller integrations, automated tests, and a repeatable local deployment.

## Project status

**Selected stack:** Python 3 and FastAPI.

This repository is currently at the requirements and design stage. The runnable API, database, Docker configuration, mock billers, and CI workflow have not been added yet, so there is no application start command at this stage. Once the runnable foundation is committed, this section will include the exact local setup steps.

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
- [Use-case diagram source](docs/design/use-case.puml) - editable PlantUML source.
- [AI prompt log](docs/prompt-log.md) - record AI prompts, tool/model, answer summary, and the team's verdict.

## Repository layout

```text
.
├── README.md
├── docs/
│   ├── requirements.md
│   ├── prompt-log.md
│   └── design/
│       └── use-case.puml
└── output/
    └── pdf/
        └── paylink-requirements-pack.pdf
```

The Phase 1 design pack also requires editable source for the domain class diagram, pay-a-bill sequence diagram, failed-payment refund sequence diagram, payment-state diagram, and ER diagram. Add those sources under `docs/design/` as the team completes them.

## Local development

The backend and Docker files are not in this repository yet. When the foundation is ready, the intended local workflow is to start the API, database, and mock billers with Docker Compose. The final run command and any environment configuration will be documented here alongside those files.

## Phase 1 submission

Before submission, the team should:

1. Complete and review the requirements and all six diagram source files.
2. Add the Dockerfile, Docker Compose setup, and GitHub Actions workflow.
3. Maintain the required prompt log and review AI-generated work before using it.
4. Tag the complete repository as `phase-1` and upload one PDF report to the course page by the deadline.

See the [requirements pack](docs/requirements.md) for the detailed criteria and currently open decisions.

## Using AI responsibly

AI output is a draft. Verify it against the project brief, correct mistakes, and run and test generated code before trusting it. Record prompts and verdicts in the prompt log. Do not paste passwords, real personal data, or another team's code into an AI tool.
