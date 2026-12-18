# ElectroCo v2 change evidence

The underlying provider changed its fields, switched its amounts from EGP to integer piasters, and required request signatures. Both provider versions are available in the mock and the HTTP integration test exercises the same public PayLink flow against both.

| Operation | ElectroCo v1 | ElectroCo v2 |
| --- | --- | --- |
| Inquiry | `POST /v1/inquiries`, `meter`, and `amount_egp` | `POST /v2/lookup`, `meterNumber`, and `balancePiasters` |
| Payment | `POST /v1/payments`, `request_id`, and `amount_egp` | `POST /v2/settlements`, `merchantPaymentId`, and `paymentPiasters` |
| Status | `GET /v1/payments/{reference}` | `GET /v2/settlements/{reference}` |
| Provider authorization | The v1 mock accepts the request directly. | The v2 mock verifies HMAC-SHA256 over method, path, and raw body. |

The **v2-specific source changes** are in [the ElectroCo adapter](../biller_integration/electroco.py) and [the ElectroCo mock](../biller_mocks/electroco.py). [Provider tests](../tests/test_billers.py) verify signatures, integer piasters, and identical customer totals and idempotency. The shared signing helper was already introduced for TopUpNet. The public quote, payment, wallet, fee, and reconciliation contracts are the same in both modes. The Student 3 commit includes both modes, so the version switch and parametrized regression tests carry the isolation evidence.

With `TEST_DATABASE_URL` configured:

```powershell
.\.venv\Scripts\python.exe -m pytest -v tests/test_billers.py -k "idempotent_retry or valid_signature"
```
