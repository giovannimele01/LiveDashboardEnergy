# MLflow tracking server and model registry (spec 0002, §12).
# Metadata in the "mlflow" database of the project's Postgres, artifacts on a volume served
# by the server itself (clients never need the volume).
FROM python:3.12-slim

RUN pip install --no-cache-dir "mlflow==3.18.2" "psycopg[binary]>=3.2,<4"

ENV MLFLOW_DISABLE_AGENT_HINT=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv
COPY start.py .

EXPOSE 5000
CMD ["python", "start.py"]
