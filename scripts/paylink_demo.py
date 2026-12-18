"""Quote and pay a bill using the local PayLink API."""

import argparse
import json
from getpass import getpass
from uuid import uuid4

import httpx


def pay_bill(
    client: httpx.Client, *, biller: str, bill_reference: str, key: str, repeat: bool
) -> dict:
    response = client.post(
        "/payments/quotes", json={"biller": biller, "bill_reference": bill_reference}
    )
    response.raise_for_status()
    quote = response.json()
    body = {"quote_id": quote["quote_id"], "confirmed_total": quote["total"]}
    headers = {"Idempotency-Key": key}
    response = client.post("/payments", json=body, headers=headers)
    response.raise_for_status()
    result = {"payment": response.json()}
    if repeat:
        response = client.post("/payments", json=body, headers=headers)
        response.raise_for_status()
        result["repeat"] = response.json()
        result["same_payment"] = (
            result["payment"]["reference"] == result["repeat"]["reference"]
        )
    response = client.get("/wallet")
    response.raise_for_status()
    result["wallet"] = response.json()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--email", required=True)
    parser.add_argument("--biller", default="electroco")
    parser.add_argument("--bill-reference", required=True)
    parser.add_argument("--repeat", action="store_true")
    args = parser.parse_args()
    password = getpass("PayLink customer password: ")
    with httpx.Client(
        base_url=args.url, auth=(args.email, password), timeout=20
    ) as client:
        try:
            result = pay_bill(
                client,
                biller=args.biller,
                bill_reference=args.bill_reference,
                key=uuid4().hex,
                repeat=args.repeat,
            )
        except httpx.HTTPStatusError as exc:
            parser.exit(
                1,
                f"PayLink returned HTTP {exc.response.status_code}: {exc.response.text}\n",
            )
        except httpx.RequestError as exc:
            parser.exit(1, f"Could not reach PayLink: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
