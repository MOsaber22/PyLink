# PayLink

## Phase 2 final report

PayLink is a wallet-funded bill payment backend built with Python 3.12, FastAPI, and PostgreSQL 16. The final system connects customer and agent payments to three independently running mock billers. Separate notification and reconciliation workers react to committed payment events.

| Verified capability | Evidence |
| --- | --- |
| Documented interface and schema | 33 OpenAPI operations and 20 PostgreSQL application tables |
| Functional correctness | 25 tests passed, including all eight specified hard cases |
| Application line coverage | 88.69% across Accounts and Wallet, Payment Processing, Biller Integration, and Payment Follow-up |
| Tested billers | ElectroCo REST/JSON with signed v2, AquaCo XML, and TopUpNet REST with signed asynchronous callbacks |
| Throughput | 115.53 completed ElectroCo v2 payments/s on native Windows over 60 seconds. All six ten-second intervals exceeded 100/s. |

### Release status

Phase 2 is merged into master at 75787cf. GitHub Actions run 50371219259 passed lint, pytest, image build, and the hosted Docker Compose database health check. It published the coverage and throughput artifacts. GitHub skipped deploy-local because the repository deployment variable is unset. The repository has zero self-hosted runners. Team-machine deployment evidence is pending.

## System implementation

| Module | Responsibility and code |
| --- | --- |
| Accounts and Wallet | accounts_wallet owns registration, role checks, one wallet per user, top-ups, and an audited decimal ledger. |
| Biller Catalog | biller_integration/api.py and models.py define providers, services, required input fields, and admin catalog changes. |
| Payments and Fees | payment_processing/service.py controls idempotency, fraud checks, balance holds, and lifecycle. policy.py applies fees, promotions, limits, and commission rules. |
| Provider adapters | biller_integration contains the three client adapters and callback and retry handling. biller_mocks contains the mock servers. |
| Notifications | payment_followup/notifications.py queues SMS and push deliveries, then retries transient simulated delivery failure. |
| Reconciliation | payment_followup/reconciliation.py compares provider CSV rows with payment records. It flags discrepancies and resolves pending payments only on matched evidence. |

### One payment, from quote to receipt

1. The customer obtains a biller quote. PayLink returns the principal, fee, total, and the quote ID. An agent obtains customer approval before using a quote for that customer.
2. Payment Processing validates the idempotency key, account limits, and wallet funds. The payment and wallet hold commit together before calling the biller.
3. Confirmed payments capture held funds. Definitive refusals release the hold. An ambiguous outcome goes to Unknown and keeps the hold for later verification.
4. The payment transaction records an outbox event. Follow-up workers acknowledge events independently, so customer SMS delivery can fail while the payment stays completed.

The command-line client is scripts/paylink_demo.py. It submits a payment and can repeat the exact request to demonstrate one charge. Existing customers can also use Swagger or Postman.

## Architecture quality analysis

The modular monolith keeps Wallet and Payment Processing within one PostgreSQL transaction while providers and follow-up workers have independent process boundaries. Three ADRs record the alternatives for architecture style, data ownership, and module communication. The payment outcome contract connects the modules without allowing one module to rewrite another module's ledger.

### Performance

PostgreSQL routines batch wallet reservations and payment state writes, then batch capture, fees, and the outbox event. The hold still commits before the provider call. A local profile went from about 37 to 14 top-level SQL statements per payment. The optimized run used eight API workers, PostgreSQL 16, the signed ElectroCo v2 HTTP mock, and two follow-up workers on Windows. Of 8,400 offered submissions with pre-created quotes and bearer sessions, 6,932 completed within 60 seconds. The slowest ten-second interval completed 1,054. The generator skipped 1,436 starts and 32 completions arrived after the window. The four-worker hosted Compose benchmark on master completed 3,333 payments in 60 seconds (55.55/s). Host resources and worker configuration affect throughput.

### Availability

A failing biller has its own adapter and timeout path. The new resilience test makes ElectroCo unavailable and confirms an AquaCo payment can still complete. Unknown payments retain their holds, and the retry worker re-queries the same provider reference. The durable outbox and notification retry rows survive a worker restart. PostgreSQL remains a common dependency.

### Modifiability

Biller protocol details live behind a shared inquiry and outcome interface. The factory selects the adapter from the catalog. A fourth-biller test extends the registry and catalog and completes a payment through the existing core. Notifications and Reconciliation can add consumers or policy without editing the wallet's balance rules. The communication ADR compares this design with a Redis Streams publisher and independent consumer groups.

## Five design patterns

The detailed catalogue at docs/phase-2-patterns.md records the before excerpts, actual prompt excerpts, summarized AI answers, review critiques, and the final code locations.

| Pattern | Before and problem | Final code and review decision |
| --- | --- | --- |
| State | Phase 1 specified edges in PlantUML. Parallel outcomes can race. | payment_processing/service.py checks transitions under a payment row lock before settling the wallet. |
| Strategy | Fixed, percentage, and tiered fee rules need independent calculations. | payment_processing/policy.py selects a typed strategy and applies promotion and piaster rounding centrally. |
| Adapter | The initial in-process ElectroCo returned a fixed result. The three real mock protocols differ. | biller_integration/electroco.py, aquaco.py, and topupnet.py translate protocol replies and distinguish acknowledgement from confirmation. |
| Factory | The earlier gateway instantiated one simulator directly. | biller_integration/gateway.py selects a configured constructor and address. Catalog operators choose known adapter keys. |
| Observer | Payment Processing persisted outcomes but had no follow-up consumer. | payment_followup/events.py dispatches persisted outcomes to independently acknowledged notification and reconciliation handlers. |

The pattern review asked for implementations that preserved the current wallet interface, kept protocol changes in integration, and allowed testing without Docker. The final design applies those constraints explicitly through the test suite and the three ADRs.

## Verification and TDD

| Hard case | Automated evidence |
| --- | --- |
| 1. Duplicate mobile payment | Payment API repeats the original reference and charges once, including an overlapping request. |
| 2. ElectroCo responds after timeout | The payment becomes Unknown, keeps the hold, and later resolves through a status re-query. |
| 3. AquaCo refuses | The XML error takes the Failed and Refunded path and releases the hold. |
| 4. Two payments compete for one balance | Concurrent transactions leave a single successful spend and a nonnegative balance. |
| 5. SMS provider unavailable | The payment stays completed, push succeeds, and SMS records one attempt plus three retries. |
| 6. Duplicate TopUpNet callback | One verified receipt produces one capture and one terminal event. |
| 7. Biller reports a refunded payment as paid | The settlement report flags state_mismatch and preserves the refunded balance. |
| 8. Add a biller without changing payment orchestration | A fourth registry and catalog entry uses the same payment API. |

### Test-first commit evidence

The release branch records three genuine red runs, followed by passing implementations and cleanup commits. This adds evidence to the existing, already-published feature history.

| Feature | Red test | Passing implementation | Cleanup |
| --- | --- | --- | --- |
| Expiring bearer session | 003ed9e | 1f857b9 | 8eda71b |
| Support audit history | 4b56fb9 | 90c6f92 | c8bc9c3 |
| Repeatable payment CLI | 4c3fbe0 | 393bea7 | 48d3331 |

The PostgreSQL fixture checks every persisted ledger movement in the integration tests for an audit actor, timestamp, and reason. The support audit test also checks the fee posting. CI reports coverage and enforces the configured threshold.

## ElectroCo v2 change request

| Provider contract | V1 | V2 |
| --- | --- | --- |
| Inquiry fields | meter and amount_egp | meterNumber and balancePiasters |
| Payment fields | request_id and amount_egp | merchantPaymentId and paymentPiasters |
| Amount representation | Decimal EGP string | Integer piasters |
| Request authorization | Local v1 mock contract | HMAC-SHA256 covering method, path, and body |

The v2-specific source changes are in biller_integration/electroco.py and biller_mocks/electroco.py. tests/test_billers.py verifies the signed request and integer piasters and runs the same public payment, duplicate request, and wallet assertions for v1 and v2. The version switch is confined to the ElectroCo adapter. The shared signing helper already serves TopUpNet. Wallet, fee calculation, payment transitions, and follow-up consumers use the same contracts in both versions.

Student 3's committed integration contains both versions. The provider code, version-switch matrix, and regression tests provide the isolation evidence. docs/phase-2-electroco.md lists exact paths and the repeatable tests.

## Pipeline and deployment comparison

GitHub Actions installs dependencies, lints, runs PostgreSQL-backed tests, exports coverage, and builds a Docker image on pushes and pull requests. A hosted job starts the Compose stack and calls the database health endpoint. On a successful default-branch push, the opt-in deployment job targets a team runner labeled paylink-deploy and records the revision after it passes health checks. The setup and native Windows commands are in docs/local-deployment.md.

For 75787cf, the hosted Compose request to /health/db returned {"status":"ok","database":"connected"}. The team-runner job and its health response still need to be recorded. [GitHub Actions run 50371219259](https://github.com/MOsaber22/PyLink/actions/runs/50371219259)

| Option | Cost | Scaling | Risk |
| --- | --- | --- | --- |
| Team laptop with Docker Compose | Existing machine, power, disk, and team maintenance | One host scales vertically initially; worker processes can be replicated | Machine and PostgreSQL volume share a failure boundary |
| Cloud VM with Docker Compose | VM uptime, disks, backups, transfer, and administration | Resize the VM first; split services as demand grows | Team maintains the OS, networking, database recovery, and access controls |
| Managed containers and PostgreSQL | Per-service compute, database capacity, storage, retention, and transfer | API and workers can scale independently; database connections require sizing | More provider configuration and recurring charges; durable event processing still required |

The local stack uses one application Dockerfile and separate Compose processes for the API, workers, and mocks. docs/deployment-comparison.md gives the one-page planning comparison. The rollback command restores the last healthy image and Compose snapshot while keeping PostgreSQL data. Database migrations must be compatible with the previous application release.

## AI use and hand-in

The Phase 2 prompt log has 15 entries, including eight explicit fixes or rejections. AI helped build test fixtures, adapters, permission checks, and deployment documentation. Runtime evidence exposed configuration assumptions, a retry test based on a different clock, incorrect fixture transaction boundaries, and the cost of authenticating every benchmark request with a password.

The team changed the initial Redis Streams plan to a PostgreSQL-backed event bus. Each consumer acknowledges independently and can be tested with the same PostgreSQL service as the payment flow. The final decisions and their trade-offs are recorded in the ADRs.

### Phase 2 team roles

| Team member | Student ID | Phase 2 workstream |
| --- | --- | --- |
| Mohamed Saber Ahmed | 20240502 | Student 1: Accounts and Wallet |
| Seif Azab | 20240262 | Student 2: Payment Processing, Fees and Commissions |
| Eslam Adel | 20231019 | Student 3: Biller Catalog and Integration |
| Mohamed Hany | 20240532 | Student 4: Notifications, Reconciliation, and DevOps |

### Repository and submission

The repository is private. GitHub declined the branch-protection request for master on the current plan. GitHub also shows no review recorded on the merged Phase 2 pull request.

- Implementation map, pattern catalogue, ADRs, deployment comparison, and actual test and performance measurements are in docs.
- The README gives the two-command startup for a fresh Docker Compose checkout. The handoff covers testing without Docker.
- The team supplied the recorded demonstration in its [Google Drive demo video folder](https://drive.google.com/drive/folders/1OYoVB7jcVYdyc4nKhmRiZIyVyvjX9tiX?usp=drive_link).
- The final tag and course upload are pending. Deployment on a team Docker host remains unverified.
