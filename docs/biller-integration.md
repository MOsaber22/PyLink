# Biller Integration handoff

The Biller Catalog exposes active providers and their required fields. The payment API receives the corresponding value in `bill_reference`. Include `service_code` if the provider has more than one active service. Existing single-service payment requests continue to work.

| Biller | Quote inputs and amount | Mock demonstration |
| --- | --- | --- |
| `electroco` | Meter number, EGP 50.00 principal | `meter-1` completes. `slow-meter-1` produces a 12-second response. PayLink times out at 10 seconds, keeps the hold, and can discover the confirmed result on re-query. |
| `aquaco` | Water account number, EGP 75.00 principal | `water-1` completes over XML. `refuse-water-1` returns an invalid-account error. AquaCo also rejects payment above its balance due. |
| `topupnet` | A 7–19 digit mobile number, EGP 25.00 principal | `01000000071` gets an asynchronous acknowledgement. The mock later posts a signed success callback. Numbers starting with `000` trigger a signed refusal. |

## Run locally

For Compose, add distinct local values for `ELECTROCO_SIGNING_SECRET` and `TOPUPNET_CALLBACK_SECRET` to `.env`, then run `docker compose up --build -d`. Compose starts the API, PostgreSQL, the three mocks, and the retry worker. Its API startup applies the migrations.

Without Docker, use the existing PostgreSQL `DATABASE_URL`. Add both secrets to your local `.env`. From a VS Code PowerShell terminal where `DATABASE_URL` is already set, apply the migration and start the API:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn main:app --port 8000 --env-file .env
```

Start one mock per additional terminal:

```powershell
.\.venv\Scripts\python.exe -m uvicorn biller_mocks.electroco:app --port 8011 --env-file .env
.\.venv\Scripts\python.exe -m uvicorn biller_mocks.aquaco:app --port 8012 --env-file .env
.\.venv\Scripts\python.exe -m uvicorn biller_mocks.topupnet:app --port 8013 --env-file .env
```

To run the retry worker without Docker, open another terminal with the same `DATABASE_URL` and run `python -m dotenv run -- python -m biller_integration.retry` using the project's virtual environment. This loads the signing secret from `.env`. Use `--once` on the retry module for one polling pass.

## Postman and operator routes

1. Send `GET /billers` or `GET /billers/{code}/services` to view service codes and input fields.
2. As a funded customer, send `POST /payments/quotes` with `{"biller":"electroco","service_code":"electricity","bill_reference":"meter-1"}`.
3. Send `POST /payments` with the resulting `quote_id`, the returned total as a string, and an `Idempotency-Key` header. Use the returned PayLink reference at `GET /payments/{reference}`. TopUpNet can initially return `SentToBiller`. The local mock sends the callback after three seconds.

Catalog writes require admin Basic Auth:

| Route | Body example |
| --- | --- |
| `POST /admin/billers` | `{"code":"demo_power","name":"Demo Power","adapter":"electroco"}` |
| `PATCH /admin/billers/{code}` | `{"active":false}` |
| `POST /admin/billers/{code}/services` | `{"code":"power","name":"Power","service_type":"electricity","required_input":"meter_number","reference_format":"text"}` |
| `PATCH /admin/billers/{code}/services/{service_code}` | `{"active":false}` |

Callbacks go to `POST /billers/topupnet/callback`. TopUpNet signs the raw body using HMAC-SHA256 in `X-TopUpNet-Signature`. The authenticated event ID is recorded in the same transaction as settlement. Repeating that event returns `duplicate`. The retry worker persists progress in PostgreSQL and looks up the **original payment reference** after one, five, and fifteen minutes. When no provider result establishes an outcome, the hold remains for reconciliation.

## Design and change evidence

| Pattern | Before and after | Location |
| --- | --- | --- |
| Adapter | Student 2 used an in-process fixed-result implementation. The new adapters convert HTTP/JSON, XML, or asynchronous acknowledgements to the same bill and outcome objects. | `biller_integration/electroco.py`, `aquaco.py`, `topupnet.py` |
| Factory | Student 2 constructed one simulator. The catalog now selects a configured adapter through a registry. An additional biller can be registered in the integration and catalog without editing the payment core. | `biller_integration/gateway.py` |

The ElectroCo v1 baseline was tested before adding v2. The v2 provider code changes are confined to `biller_integration/electroco.py` and `biller_mocks/electroco.py`. The adapter and mock translate renamed fields, integer piasters, and signed requests. The same payment test runs in both versions. V2 is the default. To run the baseline, set `ELECTROCO_API_VERSION=v1` for the API and retry worker.

Automated tests cover hard case #2 (timeout with hold), #3 (AquaCo refusal and release), #6 (signed duplicate TopUpNet callback), and #8 (add a biller through the integration registry and catalog). The [Student 4 workers](payment-followup.md) consume the payment outbox for notifications and reconciliation. Mock provider records are kept in memory for local testing.
