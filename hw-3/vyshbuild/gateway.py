import json
import os
import re
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from httpx import Response
from pydantic import BaseModel

from vyshbuild.files import MAX_UPLOAD_BYTES, data_file, save_json
from vyshbuild.http import request
from vyshbuild.schemas import BuildReport, SubmissionStatus

app = FastAPI(title="ВышBuild")
ASSIGNMENT_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]+")


class SubmissionResponse(BaseModel):
    submission_id: UUID
    artifact_id: UUID
    student_id: str
    assignment_id: str
    status: SubmissionStatus
    report: BuildReport


class SubmissionSummary(BaseModel):
    submission_id: UUID
    student_id: str
    filename: str
    created_at: datetime
    status: SubmissionStatus
    success: bool | None


class AssignmentReports(BaseModel):
    assignment_id: str
    total: int
    passed: int
    failed: int
    interrupted: int
    pending: int
    submissions: list[SubmissionSummary]


def parse_report(response: Response, submission_id: UUID, artifact_id: UUID) -> BuildReport:
    try:
        report = BuildReport.model_validate(response.json())
        if (
            report.submission_id != submission_id
            or report.artifact_id != artifact_id
            or report.success != (report.status == "passed")
        ):
            raise ValueError("Отчёт не соответствует сдаче")
        return report
    except ValueError as error:
        raise HTTPException(
            502, detail={"service": "analyze", "message": "Сервис вернул некорректный отчёт"}
        ) from error


@app.post("/submissions", status_code=201, response_model=SubmissionResponse)
async def submit(
    student_id: Annotated[str, Form(max_length=100)],
    assignment_id: Annotated[
        str, Form(max_length=100, description="Латинские буквы, цифры, дефис и подчёркивание")
    ],
    file: Annotated[UploadFile, File()],
) -> dict:
    student_id, assignment_id = student_id.strip(), assignment_id.strip()
    if not student_id or not assignment_id:
        raise HTTPException(422, "Укажите студента и задание")
    if not ASSIGNMENT_ID_PATTERN.fullmatch(assignment_id):
        raise HTTPException(
            422, "Код задания может содержать только латинские буквы, цифры, дефис и подчёркивание"
        )
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Файл больше 2 МиБ")

    submission_id = str(uuid4())
    filename = file.filename or "source"
    submission = {
        "submission_id": submission_id,
        "student_id": student_id,
        "assignment_id": assignment_id,
        "filename": filename,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "received",
    }
    path = data_file("gateway", f"{submission_id}.json")
    save_json(path, submission)
    store_url = os.getenv("STORE_URL", "http://127.0.0.1:8001")
    analyze_url = os.getenv("ANALYZE_URL", "http://127.0.0.1:8002")
    try:
        stored = await request(
            "store", "POST", f"{store_url}/artifacts", files={"file": (filename, content)}
        )
        try:
            artifact_id = str(UUID(stored.json()["artifact_id"]))
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise HTTPException(
                502, detail={"service": "store", "message": "Сервис вернул некорректный ID файла"}
            ) from error
        submission.update(artifact_id=artifact_id, status="stored")
        save_json(path, submission)
        analyzed = await request(
            "analyze", "POST", f"{analyze_url}/reports",
            json={"submission_id": submission_id, "artifact_id": artifact_id, "filename": filename},
        )
        report = parse_report(analyzed, UUID(submission_id), UUID(artifact_id))
    except HTTPException as error:
        submission.update(status="interrupted", error=error.detail)
        save_json(path, submission)
        raise HTTPException(
            error.status_code, detail={**error.detail, "submission_id": submission_id}
        ) from error

    submission["status"] = report.status
    save_json(path, submission)
    return {**submission, "report": report}


@app.get("/submissions/{submission_id}/report", response_model=BuildReport)
async def get_report(submission_id: UUID) -> BuildReport:
    path = data_file("gateway", f"{submission_id}.json")
    if not path.is_file():
        raise HTTPException(404, "Сдача не найдена")
    submission = json.loads(path.read_text(encoding="utf-8"))
    if submission["status"] not in ("passed", "failed"):
        raise HTTPException(409, detail=submission)
    analyze_url = os.getenv("ANALYZE_URL", "http://127.0.0.1:8002")
    response = await request("analyze", "GET", f"{analyze_url}/reports/{submission_id}")
    return parse_report(response, submission_id, UUID(submission["artifact_id"]))


@app.get("/assignments/{assignment_id}/reports", response_model=AssignmentReports)
def assignment_reports(assignment_id: str) -> AssignmentReports:
    submissions = []
    for path in data_file("gateway", "").glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["assignment_id"] != assignment_id:
            continue
        status = data["status"]
        success = (status == "passed") if status in ("passed", "failed") else None
        submissions.append(SubmissionSummary(**data, success=success))

    submissions.sort(key=lambda item: (item.created_at, item.submission_id))
    return AssignmentReports(
        assignment_id=assignment_id,
        total=len(submissions),
        passed=sum(item.status == "passed" for item in submissions),
        failed=sum(item.status == "failed" for item in submissions),
        interrupted=sum(item.status == "interrupted" for item in submissions),
        pending=sum(item.status in ("received", "stored") for item in submissions),
        submissions=submissions,
    )
