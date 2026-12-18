# Student 4 handoff

## Run the workers

Run `python -m alembic upgrade head` with `DATABASE_URL` set to apply `0004_payment_followup`. Compose starts both workers after the API is healthy. To run without Docker, configure the same `DATABASE_URL` in one PowerShell terminal per worker:

```powershell
.\.venv\Scripts\python.exe -m payment_followup.worker notifications
.\.venv\Scripts\python.exe -m payment_followup.worker reconciliation
```

Append `--once` for one polling pass. Start the API and mocks using the [Student 3 handoff](biller-integration.md).

## Verify the workflows

Pay a bill and use customer Basic Auth to call `GET /notifications`. Completed and refused payments produce simulated SMS and push receipts. Unknown payments get a push update. Set `PAYLINK_SMS_OUTAGE=1` in the worker's environment to simulate an SMS outage. The worker retries after 15, 60, and 300 seconds, then marks SMS `undelivered` if every attempt fails. The payment stays completed. Support and admin can inspect delivery at `GET /support/notifications/{payment_reference}`.

With support or admin Basic Auth, POST a biller's CSV as `Content-Type: text/csv` to:

```text
POST /support/reconciliation/imports?biller=electroco&settlement_date=2026-12-18
```

```csv
payment_reference,biller_reference,amount,status
REPLACE_WITH_PAYLINK_REFERENCE,REPLACE_WITH_BILLER_REFERENCE,50.00,confirmed
```

Use the actual date, references, and **bill principal** before fees. The allowed provider statuses are `confirmed` and `refused`. Use the returned `batch_id` at `GET /support/reconciliation/imports/{batch_id}`. The report is complete once `completed_at` is populated. Re-uploading the same data returns the existing batch. List reports at `GET /support/reconciliation/imports`.

- A confirmed file row for a refunded payment produces `state_mismatch` for support. The wallet remains refunded.
- A matching, explicit settlement outcome can resolve a pending payment through the existing payment result handler. Append `&complete_statement=true` to report PayLink-only entries for that Cairo calendar date. Missing entries are flagged for review and their holds stay in place.
- `GET /support/reconciliation/pending` lists payments the worker observed in the unknown state that still await evidence.

## Verification and design evidence

Run `python -m pytest -q` with `TEST_DATABASE_URL` set. Hard case #5 verifies the SMS outage and three retries with the payment still completed. Hard case #7 verifies a biller settlement entry for a refunded payment is flagged. Additional checks exercise duplicate CSV submission and resolution with explicit evidence.

**Observer pattern:** Earlier Payment Processing persisted outcomes for downstream modules. The two workers now observe those events independently and acknowledge their own progress. See `payment_followup/events.py` and the [communication ADR](adr/0003-payment-event-communication.md).

To reproduce the 60-second native benchmark, use a **disposable PostgreSQL database** and apply the migrations. Point the API, follow-up workers, and benchmark at that same database. Run the ElectroCo v2 mock as in the biller handoff. With the disposable database configured in the local `.env`, start the API in its own terminal with eight workers:

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --port 8000 --workers 8 --no-access-log --env-file .env
```

Then run the load generator in another terminal. It seeds customers, wallet balances, and quotes before timing authenticated payment submissions.

```powershell
.\.venv\Scripts\python.exe -m dotenv run -- .\.venv\Scripts\python.exe -m scripts.load_payments --seed-disposable-db --rate 140 --seconds 60 --concurrency 32
```

The optimized native Windows run used PostgreSQL 16 with `max_connections=180`, eight API workers, the signed ElectroCo v2 HTTP mock, and both follow-up workers. It completed **6,932 payments in 60 seconds (115.53/s)**, with 1,054, 1,176, 1,197, 1,130, 1,222, and 1,153 completed in the six consecutive ten-second intervals. The generator skipped 1,436 starts at the offered rate of 140/s, and 32 completed after the window. Every request started by the generator completed successfully. The scoped PostgreSQL profile recorded about 14 top-level statements per completion, including transaction control and worker traffic, compared with about 37 before batching.

The earlier four-worker configurations measured 44.93/s on Windows and 31.48/s on GitHub-hosted Compose. Worker count, connection capacity, and host resources affect the rate. The native run measures the prequoted ElectroCo payment path with independent customer wallets. [Earlier hosted release check](https://github.com/MOsaber22/PyLink/actions/runs/50361401746)

## CI and local deployment

GitHub Actions runs lint, integration tests, coverage, a Docker image build, and a Compose health check on pushes and pull requests. The self-hosted deploy job runs on the repository's default branch after the hosted checks pass and the repository variable `PAYLINK_LOCAL_DEPLOY_ENABLED` is `true`.

1. Register a team-controlled self-hosted runner with Docker and Compose and add the `paylink-deploy` label. Windows runners can use Docker Desktop in Linux-container mode and Git for Windows for the workflow's Bash step. [Local deployment walkthrough](local-deployment.md)
2. Put the runner's deployment environment file at `$HOME/.config/paylink/.env`, or set `PAYLINK_DEPLOY_ENV` to its path. Use the updated `.env.example` field names. Then enable `PAYLINK_LOCAL_DEPLOY_ENABLED`.
3. The deploy script builds a commit-tagged image, starts Compose, verifies API/database health, and records the last successful release. Retain the image tags and release metadata for rollback. [Docker Compose startup checks](https://docs.docker.com/reference/cli/docker/compose/up/)

On the runner, `bash scripts/deploy-local.sh rollback` restores the previous successful image and Compose file. The database volume persists. Schema compatibility with the previous release is required. Database recovery remains a separate operation.

For the report, use the [deployment comparison](deployment-comparison.md). In the team demo, show a successful payment and receipt, a failed payment releasing its hold, and the default-branch workflow deploying the stack.
