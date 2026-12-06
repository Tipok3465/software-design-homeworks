from typing import Annotated
from uuid import UUID, uuid4

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from vyshbuild.files import MAX_UPLOAD_BYTES, data_file

app = FastAPI(title="ВышBuild Store")


@app.post("/artifacts", status_code=201)
async def save_artifact(file: Annotated[UploadFile, File()]) -> dict:
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Файл больше 2 МиБ")
    artifact_id = uuid4()
    path = data_file("store", str(artifact_id))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return {"artifact_id": str(artifact_id)}


@app.get("/artifacts/{artifact_id}")
def get_artifact(artifact_id: UUID) -> FileResponse:
    path = data_file("store", str(artifact_id))
    if not path.is_file():
        raise HTTPException(404, "Артефакт не найден")
    return FileResponse(path, media_type="application/octet-stream")
