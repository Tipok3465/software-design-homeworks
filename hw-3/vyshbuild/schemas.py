from typing import Literal
from uuid import UUID

from pydantic import BaseModel

SubmissionStatus = Literal["received", "stored", "passed", "failed", "interrupted"]


class BuildReport(BaseModel):
    submission_id: UUID
    artifact_id: UUID
    success: bool
    status: Literal["passed", "failed"]
    details: list[str]
