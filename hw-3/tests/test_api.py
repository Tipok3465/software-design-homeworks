from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import httpx
import pytest
from fastapi.testclient import TestClient

from vyshbuild import analyze, gateway, store


@pytest.fixture
def api(monkeypatch, tmp_path: Path) -> tuple[TestClient, set[str]]:
    apps = {"store": store.app, "analyze": analyze.app}
    disabled: set[str] = set()
    real_client = httpx.AsyncClient
    monkeypatch.setenv("STORE_URL", "http://store")
    monkeypatch.setenv("ANALYZE_URL", "http://analyze")
    for service, module in (("gateway", gateway), ("store", store), ("analyze", analyze)):
        def find_file(_service: str, name: str, root: Path = tmp_path / service) -> Path:
            return root / name

        monkeypatch.setattr(module, "data_file", find_file)

    class LocalClient(real_client):
        async def request(self, method: str, url: str, **kwargs) -> httpx.Response:
            host = httpx.URL(url).host
            if host in disabled:
                raise httpx.ConnectError("service offline")
            async with real_client(transport=httpx.ASGITransport(app=apps[host])) as client:
                return await client.request(method, url, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", LocalClient)
    return TestClient(gateway.app), disabled


def submit(client: TestClient, file: tuple[str, bytes], assignment: str = "hw1") -> httpx.Response:
    return client.post(
        "/submissions", data={"student_id": "s1", "assignment_id": assignment}, files={"file": file}
    )


def test_submission_report_and_assignment_summary(api) -> None:
    client, disabled = api
    passed = submit(client, ("main.py", b"print(1)"))
    assert passed.status_code == 201
    record = passed.json()
    assert record["report"]["success"]
    assert client.get(f"/submissions/{record['submission_id']}/report").json() == record["report"]

    archive = BytesIO()
    with ZipFile(archive, "w") as file:
        file.writestr("README.md", "Описание")
    failed = submit(client, ("source.zip", archive.getvalue()))
    assert failed.status_code == 201
    assert not failed.json()["report"]["success"]
    assert submit(client, ("main.py", b"print(1)"), assignment="other").status_code == 201

    disabled.add("analyze")
    summary = client.get("/assignments/hw1/reports").json()
    assert (summary["total"], summary["passed"], summary["failed"]) == (2, 1, 1)
    assert [row["success"] for row in summary["submissions"]] == [True, False]


@pytest.mark.parametrize("service", ["store", "analyze"])
def test_service_outage_is_distinct_from_failed_build(api, service: str) -> None:
    client, disabled = api
    disabled.add(service)
    response = submit(client, ("main.py", b"print(1)"))
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["service"] == service
    report = client.get(f"/submissions/{detail['submission_id']}/report")
    assert report.status_code == 409
    assert ("artifact_id" in report.json()["detail"]) == (service == "analyze")
    summary = client.get("/assignments/hw1/reports").json()
    assert summary["interrupted"] == 1
    assert summary["failed"] == 0
    assert summary["submissions"][0]["success"] is None


def test_oversized_upload_creates_no_submission(api) -> None:
    client, _ = api
    response = submit(client, ("main.py", b"x" * (2 * 1024 * 1024 + 1)))
    assert response.status_code == 413
    assert client.get("/assignments/hw1/reports").json()["total"] == 0


def test_assignment_id_with_slash_is_rejected_before_registration(api, tmp_path: Path) -> None:
    client, _ = api
    response = submit(client, ("main.py", b"print(1)"), assignment="course/hw1")

    assert response.status_code == 422
    assert "Код задания" in response.json()["detail"]
    assert not list((tmp_path / "gateway").glob("*.json"))
    assert not (tmp_path / "store").exists()


def test_assignment_id_with_dash_and_underscore_is_available_in_summary(api) -> None:
    client, _ = api
    assignment = "Course-1_hw3"
    response = submit(client, ("main.py", b"print(1)"), assignment=assignment)

    assert response.status_code == 201
    summary = client.get(f"/assignments/{assignment}/reports")
    assert summary.status_code == 200
    assert summary.json()["submissions"][0]["submission_id"] == response.json()["submission_id"]
