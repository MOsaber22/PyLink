import os

import psycopg
from fastapi import FastAPI, HTTPException

app = FastAPI(title="PayLink API")


@app.get("/")
def home():
    return {"message": "Welcome to PayLink"}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/health/db")
def database_health():
    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise HTTPException(
            status_code=503,
            detail="Database URL is not configured"
        )

    try:
        with psycopg.connect(database_url, connect_timeout=3) as conn:
            conn.execute("SELECT 1")

        return {
            "status": "ok",
            "database": "connected"
        }

    except psycopg.Error:
        raise HTTPException(
            status_code=503,
            detail="Database connection failed"
        )