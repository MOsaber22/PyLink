# Phase 2 implementation map

| Part | Implementation | Verification or evidence |
| --- | --- | --- |
| Accounts, roles, and wallet | [accounts_wallet](../accounts_wallet), [database setup](../database.py) | [Account and wallet tests](../tests/test_wallet_concurrency.py), [session tests](../tests/test_sessions.py) |
| Catalog and service configuration | [Catalog API](../biller_integration/api.py), [catalog models](../biller_integration/models.py) | [Catalog and provider tests](../tests/test_billers.py) |
| Payment orchestration, idempotency, and fraud checks | [Payment service](../payment_processing/service.py), [payment API](../payment_processing/api.py) | [Payments tests](../tests/test_payments.py) |
| Fees, promotions, and commission | [Policy](../payment_processing/policy.py), [policy data](../payment_processing/policy.json), [commission posting](../accounts_wallet/wallet.py) | [Fees, agent approval, and settlement tests](../tests/test_payments.py) |
| ElectroCo, AquaCo, and TopUpNet | [Adapters](../biller_integration), [mock servers](../biller_mocks), [provider factory](../biller_integration/gateway.py) | [Integration and ElectroCo v1/v2 tests](../tests/test_billers.py) |
| Callback deduplication and provider timeouts | [Callback handler](../biller_integration/api.py), [retry worker](../biller_integration/retry.py) | [Timeout and callback tests](../tests/test_billers.py) |
| Notifications and CSV reconciliation | [Payment event consumers](../payment_followup), [PostgreSQL worker setup](payment-followup.md) | [SMS outage, reconciliation, and payment audit tests](../tests/test_payment_followup.py) |
| OpenAPI and PostgreSQL schema | [FastAPI app](../main.py), [Alembic revisions](../migrations/versions) | Run the app and open `/docs` or `/openapi.json` |
| Demo client | [Payment CLI](../scripts/paylink_demo.py) | [CLI test](../tests/test_demo_cli.py) |
| Compose, CI, and rollback | [Compose](../compose.yaml), [Dockerfile](../Dockerfile), [GitHub Actions](../.github/workflows/ci.yml), [deploy script](../scripts/deploy-local.sh) | [Deployment instructions](payment-followup.md#ci-and-local-deployment) |
| Architecture, patterns, and submission evidence | [Architecture decisions](adr), [pattern catalogue](phase-2-patterns.md), [deployment comparison](deployment-comparison.md), [AI log](prompt-log.md), [report source](phase-2-report.md) | [Demo runbook](phase-2-demo.md) |
