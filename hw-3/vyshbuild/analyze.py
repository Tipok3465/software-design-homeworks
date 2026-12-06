import os
from uuid import UUID

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from vyshbuild.checks import check_artifact
from vyshbuild.files import data_file, save_json
from vyshbuild.http import request
from vyshbuild.schemas import BuildReport

app = FastAPI(title="ВышBuild Analyze")


class AnalysisRequest(BaseModel):
    submission_id: UUID
    artifact_id: UUID
    filename: str


@app.post("/reports", response_model=BuildReport, status_code=201)
async def analyze(payload: AnalysisRequest) -> BuildReport:
    store_url = os.getenv("STORE_URL", "http://127.0.0.1:8001")
    response = await request("store", "GET", f"{store_url}/artifacts/{payload.artifact_id}")
    errors = check_artifact(payload.filename, response.content)
    report = BuildReport(
        submission_id=payload.submission_id,
        artifact_id=payload.artifact_id,
        success=not errors,
        status="failed" if errors else "passed",
        details=errors or ["Статическая проверка Python-исходников пройдена"],
    )
    save_json(data_file("analyze", f"{report.submission_id}.json"), report.model_dump(mode="json"))
    return report


@app.get("/reports/{submission_id}", response_model=BuildReport)
def get_report(submission_id: UUID) -> FileResponse:
    path = data_file("analyze", f"{submission_id}.json")
    if not path.is_file():
        raise HTTPException(404, "Отчёт не найден")
    return FileResponse(path, media_type="application/json")
