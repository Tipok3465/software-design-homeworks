from uuid import uuid4

from fastapi import FastAPI, HTTPException
from psycopg.types.json import Jsonb

from vyshmarket.contracts import (
    MAX_BALANCE,
    PAYMENT_REQUESTS,
    PAYMENT_RESULTS,
    Deposit,
    PaymentCompleted,
    PaymentRequested,
    UserId,
)
from vyshmarket.db import connect, enqueue
from vyshmarket.messaging import worker_lifespan


def receive_request(body: bytes, message_id: str | None) -> None:
    event = PaymentRequested.model_validate_json(body)
    if str(event.event_id) != message_id:
        raise ValueError("Invalid event ID")
    with connect() as db:
        db.execute(
            "INSERT INTO inbox (id, payload) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (event.event_id, Jsonb(event.model_dump(mode="json"))),
        )


def process_payment() -> None:
    with connect() as db:
        row = db.execute(
            """SELECT id, payload FROM inbox WHERE processed_at IS NULL
               ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED"""
        ).fetchone()
        if row is None:
            return
        event = PaymentRequested.model_validate(row["payload"])
        reserved = db.execute(
            "INSERT INTO payments (order_id) VALUES (%s) ON CONFLICT DO NOTHING RETURNING order_id",
            (event.order_id,),
        ).fetchone()
        if reserved is not None:
            account = db.execute(
                "SELECT balance FROM accounts WHERE user_id = %s FOR UPDATE", (event.user_id,)
            ).fetchone()
            reason = None
            if account is None:
                reason = "ACCOUNT_NOT_FOUND"
            elif account["balance"] < event.amount:
                reason = "INSUFFICIENT_FUNDS"
            else:
                db.execute(
                    "UPDATE accounts SET balance = balance - %s WHERE user_id = %s",
                    (event.amount, event.user_id),
                )
            result = PaymentCompleted(
                event_id=uuid4(), order_id=event.order_id, success=reason is None, reason=reason
            )
            db.execute(
                "UPDATE payments SET success = %s, reason = %s WHERE order_id = %s",
                (result.success, result.reason, event.order_id),
            )
            enqueue(db, result)
        db.execute("UPDATE inbox SET processed_at = now() WHERE id = %s", (row["id"],))


app = FastAPI(
    title="ВышМаркет Payments",
    lifespan=worker_lifespan(PAYMENT_RESULTS, PAYMENT_REQUESTS, receive_request, process_payment),
)


@app.post("/accounts", status_code=201)
def create_account(user_id: UserId) -> dict:
    with connect() as db:
        result = db.execute(
            """INSERT INTO accounts (user_id) VALUES (%s)
               ON CONFLICT DO NOTHING RETURNING *""",
            (user_id,),
        ).fetchone()
    if result is None:
        raise HTTPException(409, "Счёт уже существует")
    return result


@app.post("/accounts/deposits")
def deposit(user_id: UserId, payload: Deposit) -> dict:
    with connect() as db:
        result = db.execute(
            """UPDATE accounts SET balance = balance + %s
               WHERE user_id = %s AND balance <= %s RETURNING *""",
            (payload.amount, user_id, MAX_BALANCE - payload.amount),
        ).fetchone()
        if result is None:
            exists = db.execute(
                "SELECT 1 FROM accounts WHERE user_id = %s", (user_id,)
            ).fetchone()
            if exists is None:
                raise HTTPException(404, "Счёт не найден")
            raise HTTPException(409, "Превышен максимальный баланс")
    return result


@app.get("/accounts/balance")
def get_balance(user_id: UserId) -> dict:
    with connect() as db:
        result = db.execute("SELECT * FROM accounts WHERE user_id = %s", (user_id,)).fetchone()
    if result is None:
        raise HTTPException(404, "Счёт не найден")
    return result
