"""Measure completed API payments against local mock billers using a disposable database."""

import argparse
import asyncio
import math
import secrets
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
from sqlalchemy import insert
from sqlalchemy.orm import Session

from accounts_wallet.accounts import PASSWORD_HASH
from accounts_wallet.models import User, Wallet
from accounts_wallet.sessions import issue_session
from accounts_wallet.wallet import top_up
from database import get_engine
from payment_processing.models import PaymentQuote


def seed_quotes(count: int, authentication: str) -> tuple[list[tuple[int, str]], str]:
    # Keep each customer below the five-payment velocity limit.
    customers = math.ceil(count / 5)
    run_id = secrets.token_hex(6)
    phone_prefix = f"{secrets.randbelow(10**8):08d}"
    password = secrets.token_urlsafe(18)
    password_hash = PASSWORD_HASH.hash(password)
    emails = [f"{run_id}-{index}@load.example.test" for index in range(customers)]
    expires_at = datetime.now(UTC) + timedelta(hours=1)
    with Session(get_engine()) as session, session.begin():
        users = session.scalars(
            insert(User).returning(User.user_id, sort_by_parameter_order=True),
            [
                {
                    "email": email,
                    "full_name": "Load Test",
                    "phone": f"{phone_prefix}{index:08d}",
                    "password_hash": password_hash,
                }
                for index, email in enumerate(emails)
            ],
        ).all()
        wallets = session.scalars(
            insert(Wallet).returning(Wallet.wallet_id, sort_by_parameter_order=True),
            [{"user_id": user_id} for user_id in users],
        ).all()
        for user_id, wallet_id in zip(users, wallets, strict=True):
            top_up(
                session,
                wallet_id,
                Decimal("300.00"),
                method="card",
                reference="load-test-funding",
                actor_user_id=user_id,
                accepted=True,
            )
        credentials = (
            [issue_session(session, user_id)[0] for user_id in users]
            if authentication == "bearer"
            else emails
        )
        quote_ids = session.scalars(
            insert(PaymentQuote).returning(
                PaymentQuote.quote_id, sort_by_parameter_order=True
            ),
            [
                {
                    "customer_id": users[index % customers],
                    "actor_id": users[index % customers],
                    "biller": "electroco",
                    "service_code": "electricity",
                    "bill_reference": "load-meter",
                    "bill_amount": Decimal("50.00"),
                    "fee": Decimal("2.50"),
                    "total": Decimal("52.50"),
                    "commission": Decimal("0.00"),
                    "expires_at": expires_at,
                }
                for index in range(count)
            ],
        ).all()
    return [
        (quote_id, credentials[index % customers])
        for index, quote_id in enumerate(quote_ids)
    ], password


async def measure(
    args: argparse.Namespace, quotes: list[tuple[int, str]], password: str
) -> None:
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[int, str] | None] = asyncio.Queue(
        maxsize=args.concurrency * 2
    )
    results: Counter[str] = Counter()
    windows = [0] * math.ceil(args.seconds / 10)
    async with httpx.AsyncClient(
        base_url=args.url, timeout=15, trust_env=False
    ) as client:
        health = await client.get("/health/db")
        health.raise_for_status()
        start = loop.time()
        end = start + args.seconds

        async def worker() -> None:
            while (job := await queue.get()) is not None:
                quote_id, credential = job
                if loop.time() >= end:
                    results["not_started"] += 1
                    continue
                try:
                    headers = {"Idempotency-Key": f"load-{quote_id}"}
                    auth = None
                    if args.authentication == "bearer":
                        headers["Authorization"] = f"Bearer {credential}"
                    else:
                        auth = (credential, password)
                    response = await client.post(
                        "/payments",
                        auth=auth,
                        headers=headers,
                        json={"quote_id": quote_id, "confirmed_total": "52.50"},
                    )
                except httpx.RequestError:
                    results["transport_error"] += 1
                    continue
                if (
                    response.status_code == 200
                    and response.json()["status"] == "Completed"
                ):
                    elapsed = loop.time() - start
                    if elapsed < args.seconds:
                        results["completed"] += 1
                        windows[int(elapsed // 10)] += 1
                    else:
                        results["completed_late"] += 1
                else:
                    results[f"http_{response.status_code}"] += 1

        async with asyncio.TaskGroup() as group:
            for _ in range(args.concurrency):
                group.create_task(worker())
            for index, quote in enumerate(quotes):
                await asyncio.sleep(max(0, start + index / args.rate - loop.time()))
                try:
                    queue.put_nowait(quote)
                except asyncio.QueueFull:
                    results["not_started"] += 1
            for _ in range(args.concurrency):
                await queue.put(None)
    print(
        f"Offered {len(quotes)} payments in {args.seconds}s with {args.concurrency} workers"
    )
    print(
        f"Completed within window: {results['completed']} ({results['completed'] / args.seconds:.2f}/s)"
    )
    print("Counts:", dict(results))
    print("Completed in consecutive 10-second intervals:", windows)
    print(
        "100 payments/s window-average target:",
        "met" if results["completed"] >= 100 * args.seconds else "missed",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--rate", type=int, default=100)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--concurrency", type=int, default=12)
    parser.add_argument(
        "--authentication", choices=("basic", "bearer"), default="bearer"
    )
    parser.add_argument("--seed-disposable-db", required=True, action="store_true")
    args = parser.parse_args()
    if min(args.rate, args.seconds, args.concurrency) < 1:
        parser.error("Rate, time and concurrency must be positive")
    quotes, password = seed_quotes(args.rate * args.seconds, args.authentication)
    asyncio.run(measure(args, quotes, password))


if __name__ == "__main__":
    main()
