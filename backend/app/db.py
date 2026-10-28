"""Short, explicit PostgreSQL transactions; credentials never enter logs."""
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row


def connect():
    dsn = os.environ.get("ETL_AI_DATABASE_URL")
    if dsn:
        return psycopg.connect(dsn, row_factory=dict_row)
    password = Path(os.environ["ETL_AI_DATABASE_PASSWORD_FILE"]).read_text().strip()
    return psycopg.connect(
        host=os.environ.get("ETL_AI_DATABASE_HOST", "db"),
        dbname="etl_ai", user="etl_ai", password=password, row_factory=dict_row,
    )
