import json

import httpx


def test_payment_cli_replays_the_exact_request():
    from scripts.paylink_demo import pay_bill

    requests = []

    def respond(request):
        requests.append(request)
        if request.url.path == "/payments/quotes":
            return httpx.Response(201, json={"quote_id": 3, "total": "52.50"})
        if request.url.path == "/payments":
            return httpx.Response(200, json={"reference": "sample", "status": "Completed"})
        return httpx.Response(200, json={"available": "47.50", "held": "0.00"})

    with httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(respond)) as client:
        result = pay_bill(client, biller="electroco", bill_reference="meter-1", key="demo", repeat=True)
    assert json.loads(requests[0].content) == {"biller": "electroco", "bill_reference": "meter-1"}
    assert requests[1].content == requests[2].content
    assert requests[1].headers["Idempotency-Key"] == requests[2].headers["Idempotency-Key"] == "demo"
    assert result["payment"]["status"] == "Completed"
    assert result["wallet"]["available"] == "47.50"
