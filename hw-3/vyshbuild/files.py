import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

MAX_UPLOAD_BYTES = 2 * 1024 * 1024


def data_file(service: str, name: str) -> Path:
    return Path(os.getenv("DATA_DIR", f".data/{service}")) / name


def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
