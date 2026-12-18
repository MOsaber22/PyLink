
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY main.py database.py alembic.ini ./
COPY accounts_wallet/ ./accounts_wallet/
COPY biller_integration/ ./biller_integration/
COPY biller_mocks/ ./biller_mocks/
COPY payment_followup/ ./payment_followup/
COPY payment_processing/ ./payment_processing/
COPY migrations/ ./migrations/
COPY scripts/load_payments.py ./scripts/load_payments.py

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
