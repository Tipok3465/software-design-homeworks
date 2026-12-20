"""Integration checks against a dedicated Compose stack."""

import json
import os
import subprocess
from pathlib import Path
from urllib.error import HTTPError, URLError
from uuid import uuid4

from smoke import call, wait_for

ROOT = Path(__file__).resolve().parents[1]
PROBE = Path(__file__).with_name("compose_probe.py")


def compose(*args, stdin=None):
    return subprocess.run(
        ["docker", "compose", *args],
        cwd=ROOT, input=stdin, encoding="utf-8", capture_output=True, timeout=45, check=True,
    ).stdout


def probe(mode, value):
    return compose("exec", "-T", "--index", "1", "payments", "python", "-", mode, value,
                   stdin=PROBE.read_text(encoding="utf-8"))


def disposable_probe(service, mode, order_id, marker=None):
    args = ("run", "--rm", "--no-deps", "-T", service, "python", "-", mode, order_id)
    try:
        output = compose(*args, stdin=PROBE.read_text(encoding="utf-8"))
    except subprocess.CalledProcessError as error:
        if marker and error.returncode == 73 and marker in error.stdout:
            return
        raise
    assert marker is None, f"Ожидался аварийный выход в точке {marker}"
    return output


def account(amount):
    user = f"integration-{uuid4()}"
    call("/accounts", method="POST", expected=201, user=user)
    call("/accounts/deposits", method="POST", body={"amount": amount}, user=user)
    return user


def submit(user, amount):
    result = call(
        "/orders", method="POST", expected=201, body={"amount": amount, "description": "Тест"},
        user=user,
    )
    assert result["status"] == "NEW", result
    return result["id"]


def result(user, order_id):
    def completed():
        value = call(f"/orders/{order_id}", user=user)
        return value if value["status"] != "NEW" else None

    return wait_for(completed, timeout=45)


def wait_for_service(path, user):
    def ready():
        try:
            call(path, user=user)
        except HTTPError as error:
            if error.code not in (503, 504):
                raise
            return False
        except URLError:
            return False
        return True

    wait_for(ready)


def test_repeated_delivery():
    user = account(100_000)
    order_id = submit(user, 30_000)
    assert result(user, order_id)["status"] == "FINISHED"
    probe("replay", order_id)
    assert call("/accounts/balance", user=user)["balance"] == 70_000
    assert result(user, order_id)["status"] == "FINISHED"
    print("OK: тот же event_id и новый event_id для того же заказа. Списание одно.")


def test_broker_recovery():
    user = account(100_000)
    compose("stop", "rabbitmq")
    try:
        order_id = submit(user, 30_000)
        assert call(f"/orders/{order_id}", user=user)["status"] == "NEW"
        assert call("/accounts/balance", user=user)["balance"] == 100_000
    finally:
        compose("start", "rabbitmq")
    assert result(user, order_id)["status"] == "FINISHED"
    assert call("/accounts/balance", user=user)["balance"] == 70_000
    print("OK: заказ принят при остановленном брокере и оплачен после запуска.")


def test_concurrent_debits():
    user = account(10_000)
    order_ids = json.loads(probe("parallel", user))
    orders = [result(user, order_id) for order_id in order_ids]
    assert sorted(order["status"] for order in orders) == ["CANCELLED", "FINISHED"]
    assert next(order for order in orders if order["status"] == "CANCELLED")["reason"] == (
        "INSUFFICIENT_FUNDS"
    )
    assert call("/accounts/balance", user=user)["balance"] == 2000
    print("OK: два обработчика ждали один счёт. Один заказ оплачен, остаток 20 ₽.")


def test_crash_windows():
    user = account(100_000)
    compose("stop", "rabbitmq")
    try:
        order_id = submit(user, 30_000)
        compose("stop", "orders", "payments")
        initial = json.loads(disposable_probe("orders", "orders-state", order_id))
        assert initial == {"status": "NEW", "published": False}
        compose("start", "rabbitmq")

        disposable_probe("orders", "publish-crash", order_id, marker="BROKER_CONFIRMED")
        after_confirm = json.loads(disposable_probe("orders", "orders-state", order_id))
        assert after_confirm == initial

        disposable_probe("payments", "inbox-ack-crash", order_id, marker="CONSUMER_COMMITTED")
        after_inbox = json.loads(disposable_probe("payments", "payments-state", order_id))
        assert after_inbox == {
            "received": 1, "processed": 0, "payments": 0, "results": 0, "published": 0,
        }
        disposable_probe("payments", "inbox-redelivered", order_id)
        disposable_probe("orders", "republish", order_id)
        disposable_probe(
            "payments", "payment-commit-crash", order_id, marker="PAYMENT_COMMITTED"
        )
        after_debit = json.loads(disposable_probe("payments", "payments-state", order_id))
        assert after_debit == {
            "received": 1, "processed": 1, "payments": 1, "results": 1, "published": 0,
        }
        compose("start", "payments")

        disposable_probe("orders", "result-ack-crash", order_id, marker="CONSUMER_COMMITTED")
        settled = json.loads(disposable_probe("orders", "orders-state", order_id))
        assert settled == {"status": "FINISHED", "published": True}
        disposable_probe("orders", "result-redelivered", order_id)
    finally:
        compose("start", "rabbitmq", "payments", "orders")
    wait_for_service("/orders", user)
    wait_for_service("/accounts/balance", user)
    assert result(user, order_id)["status"] == "FINISHED"
    assert call("/accounts/balance", user=user)["balance"] == 70_000
    final = json.loads(probe("payments-state", order_id))
    assert final == {"received": 1, "processed": 1, "payments": 1, "results": 1, "published": 1}
    print("OK: аварии после коммита, подтверждения публикации и до обоих ACK.")


if __name__ == "__main__":
    if not os.environ.get("COMPOSE_PROJECT_NAME", "").startswith("vyshmarket-test"):
        raise SystemExit("Укажи COMPOSE_PROJECT_NAME с префиксом vyshmarket-test для тестового стека")
    try:
        test_repeated_delivery()
        test_broker_recovery()
        test_concurrent_debits()
        test_crash_windows()
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.stderr or str(error)) from error
