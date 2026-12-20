"""Test helpers run inside Orders and Payments containers."""

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import httpx
import pika

from vyshmarket.contracts import PAYMENT_REQUESTS, PaymentRequested
from vyshmarket.db import connect
from vyshmarket.messaging import publish_one


def wait_for(check, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(0.1)
    raise AssertionError("Не дождались ожидаемого состояния в PostgreSQL")


def replay(order_id: UUID):
    with connect() as db:
        original = db.execute(
            """SELECT payload FROM inbox
               WHERE payload->>'order_id' = %s AND processed_at IS NOT NULL""",
            (str(order_id),),
        ).fetchone()
    assert original is not None, "Исходное событие не обработано"
    first = PaymentRequested.model_validate(original["payload"])
    second = first.model_copy(update={"event_id": uuid4()})

    with pika.BlockingConnection(pika.URLParameters(os.environ["AMQP_URL"])) as connection:
        channel = connection.channel()
        channel.confirm_delivery()
        for event in (first, second):
            channel.basic_publish(
                exchange="",
                routing_key=PAYMENT_REQUESTS,
                body=event.model_dump_json().encode(),
                mandatory=True,
                properties=pika.BasicProperties(
                    content_type="application/json", delivery_mode=2,
                    message_id=str(event.event_id),
                ),
            )

    def replay_processed():
        with connect() as db:
            return db.execute(
                "SELECT 1 FROM inbox WHERE id = %s AND processed_at IS NOT NULL",
                (second.event_id,),
            ).fetchone()

    wait_for(replay_processed)
    with connect() as db:
        inbox_count = db.execute(
            "SELECT count(*) AS n FROM inbox WHERE payload->>'order_id' = %s", (str(order_id),)
        ).fetchone()["n"]
        payment_count = db.execute(
            "SELECT count(*) AS n FROM payments WHERE order_id = %s AND success", (order_id,)
        ).fetchone()["n"]
        outbox_count = db.execute(
            "SELECT count(*) AS n FROM outbox WHERE payload->>'order_id' = %s", (str(order_id),)
        ).fetchone()["n"]
    assert (inbox_count, payment_count, outbox_count) == (2, 1, 1)


def simultaneous_orders(user_id: str):
    start = Barrier(2, timeout=5)

    def submit():
        start.wait()
        response = httpx.post(
            "http://gateway:8000/orders",
            headers={"X-User-Id": user_id},
            json={"amount": 8000, "description": "Конкурентное списание"},
            timeout=5,
            trust_env=False,
        )
        assert response.status_code == 201, response.text
        assert response.json()["status"] == "NEW", response.text
        return response.json()["id"]

    def both_workers_waiting():
        with connect() as db:
            count = db.execute(
                """SELECT count(*) AS n FROM pg_stat_activity
                   WHERE datname = current_database() AND wait_event_type = 'Lock'
                   AND query LIKE %s""",
                ("SELECT balance FROM accounts WHERE user_id = % FOR UPDATE",),
            ).fetchone()["n"]
        return count == 2

    with connect() as lock:
        row = lock.execute(
            "SELECT user_id FROM accounts WHERE user_id = %s FOR UPDATE", (user_id,)
        ).fetchone()
        assert row is not None
        with ThreadPoolExecutor(max_workers=2) as pool:
            requests = [pool.submit(submit) for _ in range(2)]
            order_ids = [request.result() for request in requests]
        wait_for(both_workers_waiting)
    print(json.dumps(order_ids))


def open_broker():
    def try_connect():
        try:
            return pika.BlockingConnection(pika.URLParameters(os.environ["AMQP_URL"]))
        except pika.exceptions.AMQPConnectionError:
            return None

    return wait_for(try_connect, timeout=20)


def check_recovery(mode: str, order_id: str):
    from vyshmarket.contracts import PAYMENT_RESULTS

    if mode == "payment-commit-crash":
        from vyshmarket.payments import process_payment

        process_payment()
        print("PAYMENT_COMMITTED", flush=True)
        os._exit(73)

    with open_broker() as connection:
        channel = connection.channel()
        if mode in ("publish-crash", "republish"):
            channel.confirm_delivery()
            with connect() as db:
                pending = db.execute(
                    """SELECT payload FROM outbox WHERE published_at IS NULL
                       ORDER BY created_at, id LIMIT 1"""
                ).fetchone()
            assert pending and pending["payload"]["order_id"] == order_id

            class ExitAfterConfirm:
                def basic_publish(self, **kwargs):
                    channel.basic_publish(**kwargs)
                    print("BROKER_CONFIRMED", flush=True)
                    os._exit(73)

            publish_one(ExitAfterConfirm() if mode == "publish-crash" else channel, PAYMENT_REQUESTS)
            return

        queue = PAYMENT_REQUESTS if mode in ("inbox-ack-crash", "inbox-redelivered") else PAYMENT_RESULTS

        def delivery_available():
            delivery, properties, body = channel.basic_get(queue)
            return (delivery, properties, body) if delivery else None

        delivery, properties, body = wait_for(delivery_available, timeout=20)
        assert json.loads(body)["order_id"] == order_id
        if mode.endswith("-redelivered"):
            assert delivery.redelivered, "RabbitMQ не отметил событие как повторно доставленное"
            channel.basic_nack(delivery.delivery_tag, requeue=True)
            return
        if mode == "inbox-ack-crash":
            from vyshmarket.payments import receive_request

            receive_request(body, properties.message_id)
        else:
            from vyshmarket.orders import receive_result

            receive_result(body, properties.message_id)
        assert delivery.delivery_tag
        print("CONSUMER_COMMITTED", flush=True)
        os._exit(73)


def snapshot(mode: str, order_id: str):
    order_id = UUID(order_id)
    with connect() as db:
        if mode == "orders-state":
            result = db.execute(
                """SELECT o.status, b.published_at IS NOT NULL AS published
                   FROM orders o JOIN outbox b ON b.payload->>'order_id' = o.id::text
                   WHERE o.id = %s""", (order_id,),
            ).fetchone()
        else:
            result = db.execute(
                """SELECT count(*) AS received, count(processed_at) AS processed,
                   (SELECT count(*) FROM payments WHERE order_id = %s) AS payments,
                   (SELECT count(*) FROM outbox WHERE payload->>'order_id' = %s) AS results,
                   (SELECT count(published_at) FROM outbox WHERE payload->>'order_id' = %s)
                   AS published
                   FROM inbox WHERE payload->>'order_id' = %s""",
                (order_id, str(order_id), str(order_id), str(order_id)),
            ).fetchone()
    print(json.dumps(result))


if __name__ == "__main__":
    mode, value = sys.argv[1:]
    if mode == "replay":
        replay(UUID(value))
    elif mode == "parallel":
        simultaneous_orders(value)
    elif mode in (
        "publish-crash", "republish", "inbox-ack-crash", "result-ack-crash",
        "inbox-redelivered", "result-redelivered", "payment-commit-crash",
    ):
        check_recovery(mode, value)
    elif mode in ("orders-state", "payments-state"):
        snapshot(mode, value)
    else:
        raise ValueError(f"Unknown probe: {mode}")
