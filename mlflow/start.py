"""Create the MLflow database if missing, then start the tracking server.

Configuration from the environment (see docker-compose.yml):
- MLFLOW_DB_ADMIN_URL: libpq URL of an existing database, used to create the MLflow one;
- MLFLOW_BACKEND_STORE_URI: SQLAlchemy URL of the MLflow database;
- MLFLOW_ALLOWED_HOSTS: Host headers the server accepts (protection against DNS rebinding).
"""

import os
import time

import psycopg
from psycopg import sql

ADMIN_URL = os.environ["MLFLOW_DB_ADMIN_URL"]
STORE_URI = os.environ["MLFLOW_BACKEND_STORE_URI"]
DB_NAME = STORE_URI.rsplit("/", 1)[1].split("?", 1)[0]


def ensure_database() -> None:
    for attempt in range(30):
        try:
            # autocommit: CREATE DATABASE cannot run in a transaction
            conn = psycopg.connect(ADMIN_URL, autocommit=True)
            break
        except psycopg.OperationalError:
            if attempt == 29:
                raise
            time.sleep(1)
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DB_NAME,))
        if cur.fetchone() is None:
            cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB_NAME)))
            print(f"Created database {DB_NAME}", flush=True)
    conn.close()


if __name__ == "__main__":
    ensure_database()
    args = [
        "mlflow",
        "server",
        "--backend-store-uri",
        STORE_URI,
        "--serve-artifacts",
        "--artifacts-destination",
        "/mlartifacts",
        "--host",
        "0.0.0.0",
        "--port",
        "5000",
        "--allowed-hosts",
        os.environ.get("MLFLOW_ALLOWED_HOSTS", "mlflow:5000,localhost:5000,127.0.0.1:5000"),
    ]
    os.execvp(args[0], args)
