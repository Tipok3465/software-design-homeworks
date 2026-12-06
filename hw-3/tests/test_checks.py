from io import BytesIO
from zipfile import ZipFile

import pytest

from vyshbuild.checks import check_artifact


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("main.py", b"", "пустой"),
        ("main.py", b"def f(:", "не разбирается"),
        ("source.zip", b"not a zip", "ZIP повреждён"),
        ("main.txt", b"print(1)", "Поддерживаются"),
    ],
)
def test_invalid_artifact(name: str, content: bytes, message: str) -> None:
    assert message in check_artifact(name, content)[0]


def test_python_is_parsed_without_execution() -> None:
    assert check_artifact("main.py", b"raise RuntimeError('must never run')") == []


def test_zip_checks_every_python_file() -> None:
    content = BytesIO()
    with ZipFile(content, "w") as archive:
        archive.writestr("package/main.py", "print(1)")
        archive.writestr("package/broken.py", "def f(:")
    assert check_artifact("source.zip", content.getvalue()) == [
        "package/broken.py: исходник не разбирается как Python"
    ]
