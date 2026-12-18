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

To measure throughput, use a **disposable local database** with the API and ElectroCo mock running against it. The script seeds test customers, funded wallets, and quotes, then times the authenticated payment requests:

```powershell
.\.venv\Scripts\python.exe -m scripts.load_payments --seed-disposable-db --rate 100 --seconds 60 --concurrency 8
```

The local non-Docker verification used PostgreSQL 16, one API process, the ElectroCo HTTP mock, both follow-up workers, and eight load workers on Windows. It offered 6,000 authenticated requests in 60 seconds. 436 completed within the window (7.27 payments/s), eight completed after the window, and 5,556 were skipped when the load generator's bounded queue was full. This run missed the 100 payments/s target. The full automated suite passed 21 tests with 87.85% line coverage across the four application packages.

The final release adds expiring bearer sessions and reuses HTTP connections to the billers. At an offered rate of 120 payments/s over 60 seconds, one API worker completed 2,231 payments (37.18/s) with 24 load workers, and four API workers completed 2,696 payments (44.93/s) with 48 load workers. Both runs used native Windows, PostgreSQL 16, the ElectroCo HTTP mock, and the two follow-up workers. The 100/s target remains unmet in this environment.

In hosted Docker Compose, four API workers completed 1,889 payments within 60 seconds (31.48/s). There were 5,283 requests the bounded queue could not start and 28 completions after the window. Hosted CI passed its Compose smoke test, measured 88.72% application coverage, and published both artifacts. [Hosted release check](https://github.com/MOsaber22/PyLink/actions/runs/50361401746)

## CI and local deployment

GitHub Actions runs lint, integration tests, coverage, a Docker image build, and a Compose health check on pushes and pull requests. The self-hosted deploy job runs on the repository's default branch after the hosted checks pass and the repository variable `PAYLINK_LOCAL_DEPLOY_ENABLED` is `true`.

1. Register a team-controlled Linux self-hosted runner with Docker and Compose and add the `paylink-deploy` label. Use your private team repository and protect the default branch. Pull-request checks run on GitHub-hosted machines. [GitHub Actions secure use](https://docs.github.com/en/actions/reference/security/secure-use)
2. Put the runner's deployment environment file at `$HOME/.config/paylink/.env`, or set `PAYLINK_DEPLOY_ENV` to its path. Use the updated `.env.example` field names. Then enable `PAYLINK_LOCAL_DEPLOY_ENABLED`.
3. The deploy script builds a commit-tagged image, starts Compose, verifies API/database health, and records the last successful release. Retain the image tags and release metadata for rollback. [Docker Compose startup checks](https://docs.docker.com/reference/cli/docker/compose/up/)

On the runner, `bash scripts/deploy-local.sh rollback` restores the previous successful image and Compose file. The database volume persists. Schema compatibility with the previous release is required. Database recovery remains a separate operation.

For the report, use the [deployment comparison](deployment-comparison.md). In the team demo, show a successful payment and receipt, a failed payment releasing its hold, and the default-branch workflow deploying the stack.
