from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy.orm import Session

from accounts_wallet.accounts import authenticate, create_account, verify_customer
from accounts_wallet.errors import AccountWalletError, Conflict, NotFound
from accounts_wallet.models import User
from accounts_wallet.schemas import (
    AccountInput,
    AccountView,
    BalanceView,
    LedgerEntryView,
    TopUpInput,
    TopUpView,
    VerificationInput,
)
from accounts_wallet.wallet import get_balance, get_history, top_up
from database import get_session

router = APIRouter(tags=["Accounts and Wallet"])
basic = HTTPBasic()
DatabaseSession = Annotated[Session, Depends(get_session)]


def authenticated_user(
    credentials: Annotated[HTTPBasicCredentials, Depends(basic)],
    session: DatabaseSession,
) -> User:
    user = authenticate(session, credentials.username, credentials.password)
    if user is None:
        raise HTTPException(
            401, "Invalid email or password", headers={"WWW-Authenticate": "Basic"}
        )
    return user


AuthenticatedUser = Annotated[User, Depends(authenticated_user)]


def current_user(user: AuthenticatedUser) -> User:
    if user.account_status != "active" or (
        user.blocked_until is not None and user.blocked_until > datetime.now(UTC)
    ):
        raise HTTPException(403, "Account is blocked")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def account_wallet_error(_request: Request, exc: AccountWalletError) -> JSONResponse:
    status_code = 422
    if isinstance(exc, NotFound):
        status_code = 404
    elif isinstance(exc, Conflict):
        status_code = 409
    return JSONResponse(status_code=status_code, content={"detail": str(exc)})


@router.post("/accounts/register", response_model=AccountView, status_code=201)
def register(body: AccountInput, session: DatabaseSession) -> AccountView:
    customer = create_account(session, **body.model_dump())
    result = AccountView.model_validate(customer)
    session.commit()
    return result


@router.get("/accounts/me", response_model=AccountView)
def profile(user: CurrentUser) -> User:
    return user


@router.post("/accounts/{user_id}/verify", response_model=AccountView)
def verify(
    user_id: int, body: VerificationInput, user: CurrentUser, session: DatabaseSession
) -> AccountView:
    if user.role != "admin":
        raise HTTPException(403, "Only administrators may verify a customer")
    customer = verify_customer(
        session, user_id, actor_user_id=user.user_id, reason=body.reason
    )
    result = AccountView.model_validate(customer)
    session.commit()
    return result


@router.get("/wallet", response_model=BalanceView)
def balance(user: CurrentUser, session: DatabaseSession) -> BalanceView:
    wallet = user.wallet
    value = get_balance(session, wallet.wallet_id)
    return BalanceView(
        wallet_id=wallet.wallet_id,
        currency=wallet.currency,
        available=value.available,
        held=value.held,
    )


@router.get("/wallet/transactions", response_model=list[LedgerEntryView])
def history(
    user: CurrentUser,
    session: DatabaseSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before: Annotated[int | None, Query(gt=0)] = None,
):
    return get_history(session, user.wallet.wallet_id, limit=limit, before=before)


@router.post("/wallet/top-ups/card", response_model=TopUpView)
def card_top_up(
    body: TopUpInput, user: CurrentUser, session: DatabaseSession
) -> TopUpView:
    if user.role != "customer":
        raise HTTPException(403, "Only customers may use simulated card top-ups")
    result = top_up(
        session,
        user.wallet.wallet_id,
        body.amount,
        method="card",
        reference=body.reference,
        actor_user_id=user.user_id,
        accepted=not body.simulate_failure,
    )
    response = TopUpView.model_validate(result)
    session.commit()
    return response


@router.post("/wallet/{customer_id}/top-ups/agent-cash", response_model=TopUpView)
def agent_cash_top_up(
    customer_id: int, body: TopUpInput, user: CurrentUser, session: DatabaseSession
) -> TopUpView:
    if user.role != "agent":
        raise HTTPException(403, "Only agents may accept simulated cash top-ups")
    customer = session.get(User, customer_id)
    if customer is None or customer.role != "customer":
        raise NotFound("Customer not found")
    result = top_up(
        session,
        customer.wallet.wallet_id,
        body.amount,
        method="agent_cash",
        reference=body.reference,
        actor_user_id=user.user_id,
        accepted=not body.simulate_failure,
    )
    response = TopUpView.model_validate(result)
    session.commit()
    return response
