import ast
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile
from zlib import error as ZipReadError

MAX_ARCHIVE_ENTRIES = 200
MAX_ARCHIVE_BYTES = 4 * 1024 * 1024


def check_source(content: bytes, filename: str) -> str | None:
    if not content.strip():
        return f"{filename}: пустой Python-файл"
    try:
        ast.parse(content, filename=filename)
    except (SyntaxError, ValueError, RecursionError):
        return f"{filename}: исходник не разбирается как Python"
    return None


def check_artifact(filename: str, content: bytes) -> list[str]:
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix == ".py":
        error = check_source(content, filename)
        return [error] if error else []
    if suffix != ".zip":
        return ["Поддерживаются только файлы .py и .zip"]

    try:
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ARCHIVE_ENTRIES:
                return ["В архиве больше 200 записей"]
            if sum(entry.file_size for entry in entries) > MAX_ARCHIVE_BYTES:
                return ["Объём содержимого архива превышает 4 МиБ"]
            sources = [
                entry for entry in entries
                if not entry.is_dir() and entry.filename.lower().endswith(".py")
            ]
            if not sources:
                return ["В архиве нет Python-исходников"]
            errors = []
            remaining = MAX_ARCHIVE_BYTES
            for entry in sources:
                with archive.open(entry) as source:
                    content = source.read(remaining + 1)
                remaining -= len(content)
                if remaining < 0:
                    return ["Объём содержимого архива превышает 4 МиБ"]
                if error := check_source(content, entry.filename):
                    errors.append(error)
            return errors
    except (BadZipFile, ZipReadError, RuntimeError, EOFError, ValueError, NotImplementedError):
        return ["ZIP повреждён или использует неподдерживаемый формат"]
