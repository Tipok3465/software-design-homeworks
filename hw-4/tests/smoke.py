import json
import os
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

BASE = os.environ.get("VYSHMARKET_URL", "http://127.0.0.1:8000")
USER = f"smoke-{uuid4()}"


def call(path, *, method="GET", body=None, expected=200, user=USER):
    headers = {"X-User-Id": user, "Content-Type": "application/json"}
    data = json.dumps(body).encode() if body is not None else None
    with urlopen(Request(BASE + path, data=data, headers=headers, method=method), timeout=5) as response:
        assert response.status == expected, response.status
        return json.load(response)


def wait_for(check, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.25)
    raise AssertionError("Сценарий не завершился за отведённое время")


def ready():
    try:
        return call("/orders") == []
    except URLError:
        return False


def order(amount, expected_status):
    created = call(
        "/orders", method="POST", expected=201, body={"amount": amount, "description": "Демо"}
    )
    assert created["status"] == "NEW", created
    path = f"/orders/{created['id']}"

    def completed():
        result = call(path)
        return result if result["status"] != "NEW" else None

    result = wait_for(completed)
    assert result["status"] == expected_status, result
    return result


def check_api_docs():
    schema = call("/openapi.json")
    methods = {
        (method.upper(), path): operation
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
    }
    collection_path = Path(__file__).resolve().parents[1] / "postman/VyshMarket.postman_collection.json"
    collection = json.loads(collection_path.read_text(encoding="utf-8"))
    documented = set()
    for item in collection["item"]:
        request = item["request"]
        path = request["url"].removeprefix("{{base_url}}").replace("{{order_id}}", "{order_id}")
        key = (request["method"], path)
        operation = methods[key]
        assert any(p["in"] == "header" and p["name"] == "X-User-Id" for p in operation["parameters"])
        assert "application/json" in operation["responses"][
            "201" if key in {("POST", "/orders"), ("POST", "/accounts")} else "200"
        ]["content"]
        assert any(header["key"] == "X-User-Id" for header in request["header"])
        if "requestBody" in operation:
            assert json.loads(request["body"]["raw"])["amount"] > 0
        documented.add(key)
    assert set(methods) == documented and len(documented) == 6


def main():
    wait_for(ready)
    check_api_docs()
    assert call("/accounts", method="POST", expected=201)["balance"] == 0
    assert call("/accounts/deposits", method="POST", body={"amount": 100_000})["balance"] == 100_000
    order(30_000, "FINISHED")
    assert call("/accounts/balance")["balance"] == 70_000
    assert order(80_000, "CANCELLED")["reason"] == "INSUFFICIENT_FUNDS"
    assert call("/accounts/balance")["balance"] == 70_000
    assert {row["status"] for row in call("/orders")} == {"FINISHED", "CANCELLED"}
    print("Проверено: NEW -> FINISHED, баланс 700 ₽, отказ при нехватке средств, список заказов.")


if __name__ == "__main__":
    main()
