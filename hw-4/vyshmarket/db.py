import os

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=3)


def enqueue(conn, event: BaseModel) -> None:
    payload = event.model_dump(mode="json")
    conn.execute(
        "INSERT INTO outbox (id, payload) VALUES (%s, %s)",
        (payload["event_id"], Jsonb(payload)),
    )
