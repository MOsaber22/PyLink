# Eight-minute team demo runbook

Prepare a fresh customer funded with EGP 250, a support operator, the OpenAPI page, and the GitHub Actions page. Set up the team runner before recording if it is available. Keep passwords and signing keys off-screen.

| Time | Show | Expected evidence |
| --- | --- | --- |
| 0:00–0:45 | Architecture and OpenAPI | API, PostgreSQL, three mock billers, and separate follow-up workers |
| 0:45–2:45 | Quote and pay an ElectroCo bill from the wallet | EGP 50.00 bill plus EGP 2.50 fee, one completed charge, one receipt |
| 2:45–3:30 | Resend the same payment with the same idempotency key | Same reference and unchanged wallet balance |
| 3:30–5:15 | Quote and pay AquaCo account `refuse-water-1` | `Failed → Refunded`, hold and release movements, same available balance as before the attempt |
| 5:15–6:00 | Support looks up the failed reference and opens the audit history | State transitions, actor, timestamps, and the reason for release |
| 6:00–8:00 | Show the CI run and local deployment | Tests and coverage, image build, Compose health check, and documented rollback |

The [Student 3 guide](biller-integration.md) has the request bodies. The [Student 4 guide](payment-followup.md) has the runner setup and rollback. If you cannot access a Docker-enabled runner, explain that in the video and distinguish hosted CI evidence from a local-deployment result.
