import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from accounts_wallet.api import account_wallet_error, router
from accounts_wallet.errors import AccountWalletError
from biller_integration.api import router as biller_router
from database import get_engine
from payment_followup.api import router as followup_router
from payment_processing.api import router as payment_router
from payment_processing.billers import BillerUnavailable


@asynccontextmanager
async def lifespan(app: FastAPI):
    with httpx.Client(trust_env=False) as client:
        app.state.biller_http_client = client
        yield


app = FastAPI(title="PayLink API", lifespan=lifespan)
app.include_router(router)
app.include_router(payment_router)
app.include_router(biller_router)
app.include_router(followup_router)
app.add_exception_handler(AccountWalletError, account_wallet_error)


@app.exception_handler(BillerUnavailable)
def biller_unavailable(_request: Request, exc: BillerUnavailable) -> JSONResponse:
    return JSONResponse(status_code=502, content={"detail": str(exc)})


@app.exception_handler(RequestValidationError)
def request_validation_error(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    errors = [
        {key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


@app.get("/")
def home():
    return {"message": "Welcome to PayLink"}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/health/db")
def database_health():
    if not os.getenv("DATABASE_URL"):
        raise HTTPException(status_code=503, detail="Database URL is not configured")

    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))

        return {"status": "ok", "database": "connected"}

    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503, detail="Database connection failed"
        ) from exc
