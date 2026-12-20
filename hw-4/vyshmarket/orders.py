from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException

from vyshmarket.contracts import (
    PAYMENT_REQUESTS,
    PAYMENT_RESULTS,
    NewOrder,
    PaymentCompleted,
    PaymentRequested,
    UserId,
)
from vyshmarket.db import connect, enqueue
from vyshmarket.messaging import worker_lifespan


def receive_result(body: bytes, message_id: str | None) -> None:
    event = PaymentCompleted.model_validate_json(body)
    if str(event.event_id) != message_id:
        raise ValueError("Invalid event ID")
    status = "FINISHED" if event.success else "CANCELLED"
    with connect() as db:
        db.execute(
            "UPDATE orders SET status = %s, reason = %s WHERE id = %s AND status = 'NEW'",
            (status, event.reason, event.order_id),
        )


app = FastAPI(
    title="ВышМаркет Orders",
    lifespan=worker_lifespan(PAYMENT_REQUESTS, PAYMENT_RESULTS, receive_result),
)


@app.post("/orders", status_code=201)
def create_order(user_id: UserId, payload: NewOrder) -> dict:
    order_id = uuid4()
    with connect() as db:
        result = db.execute(
            """INSERT INTO orders (id, user_id, amount, description, status)
               VALUES (%s, %s, %s, %s, 'NEW') RETURNING *""",
            (order_id, user_id, payload.amount, payload.description),
        ).fetchone()
        enqueue(db, PaymentRequested(
            event_id=uuid4(), order_id=order_id, user_id=user_id, amount=payload.amount
        ))
    return result


@app.get("/orders")
def list_orders(user_id: UserId) -> list[dict]:
    with connect() as db:
        return db.execute(
            "SELECT * FROM orders WHERE user_id = %s ORDER BY created_at, id", (user_id,)
        ).fetchall()


@app.get("/orders/{order_id}")
def get_order(order_id: UUID, user_id: UserId) -> dict:
    with connect() as db:
        result = db.execute(
            "SELECT * FROM orders WHERE id = %s AND user_id = %s", (order_id, user_id)
        ).fetchone()
    if result is None:
        raise HTTPException(404, "Заказ не найден")
    return result
