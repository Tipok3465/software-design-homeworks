import json
import logging
import os
from collections.abc import Callable
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Any

import pika
import psycopg
from pika.exceptions import AMQPError

from vyshmarket.contracts import PAYMENT_REQUESTS, PAYMENT_RESULTS
from vyshmarket.db import connect

log = logging.getLogger(__name__)


def publish_one(channel, queue: str) -> None:
    with connect() as db:
        event = db.execute(
            """SELECT id, payload FROM outbox WHERE published_at IS NULL
               ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED"""
        ).fetchone()
        if event is None:
            return
        channel.basic_publish(
            exchange="",
            routing_key=queue,
            body=json.dumps(event["payload"]).encode(),
            mandatory=True,
            properties=pika.BasicProperties(
                content_type="application/json", delivery_mode=2, message_id=str(event["id"])
            ),
        )
        db.execute("UPDATE outbox SET published_at = now() WHERE id = %s", (event["id"],))


def worker_lifespan(
    outbound: str,
    inbound: str,
    receive: Callable[[bytes, str | None], None],
    process: Callable[[], None] | None = None,
):
    def run(stop: Event) -> None:
        parameters = pika.URLParameters(os.environ["AMQP_URL"])
        parameters.socket_timeout = 3
        parameters.stack_timeout = 5
        parameters.blocked_connection_timeout = 5
        parameters.heartbeat = 15
        while not stop.is_set():
            connection = None
            try:
                connection = pika.BlockingConnection(parameters)
                channel = connection.channel()
                for queue in (PAYMENT_REQUESTS, PAYMENT_RESULTS):
                    channel.queue_declare(queue=queue, durable=True)
                channel.confirm_delivery()
                while not stop.is_set():
                    connection.process_data_events(time_limit=0)
                    publish_one(channel, outbound)
                    delivery, properties, body = channel.basic_get(queue=inbound)
                    if delivery is not None:
                        try:
                            receive(body, properties.message_id)
                        except ValueError:
                            log.exception("Invalid internal event on %s", inbound)
                            channel.basic_reject(delivery.delivery_tag, requeue=False)
                        else:
                            channel.basic_ack(delivery.delivery_tag)
                    if process is not None:
                        process()
                    stop.wait(0.2)
            except (AMQPError, psycopg.Error, OSError):
                if not stop.is_set():
                    log.warning("Worker for %s will reconnect", inbound, exc_info=True)
                    stop.wait(1)
            finally:
                if connection is not None and connection.is_open:
                    try:
                        connection.close()
                    except (AMQPError, OSError):
                        pass

    @asynccontextmanager
    async def lifespan(_app: Any):
        stop = Event()
        worker = Thread(target=run, args=(stop,), daemon=True, name=inbound)
        worker.start()
        try:
            yield
        finally:
            stop.set()

    return lifespan
