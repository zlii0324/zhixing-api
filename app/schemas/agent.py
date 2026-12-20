"""Wire format of the external coach. These fields never enter the student answer API."""
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from app.schemas.practice import Feedback, Identifier, Index, Payload, Point


EmployeeId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=8000, pattern=r"\S")]


class AgentTarget(Payload):
    emp_id: EmployeeId
    # A process name or a kmN| prefix followed by the full 200-character unit title.
    sub_process: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=204)]


class AgentStart(AgentTarget):
    session_id: Name | None = None
    force_new: Literal["true", "false", "1", "0"] = "false"


class Source(Payload):
    title: Point
    slug: Point


class AgentQuestion(Feedback):
    emp_id: EmployeeId
    practice_id: Identifier
    question_index: Index
    direction: Identifier
    question_text: Text
    user_text: Text
    mcp_sources: list[Source] = Field(default_factory=list, max_length=50)


class AgentSummary(AgentTarget):
    practice_id: Identifier
    app_id: Identifier
    chat_session_id: Name | None = None
    scenario: Name
    message_count: int = Field(strict=True, ge=0, le=1_000_000)
    start_time: datetime
    end_time: datetime

    @model_validator(mode="after")
    def valid_times(self):
        if (self.start_time.tzinfo is None) != (self.end_time.tzinfo is None) or self.end_time < self.start_time:
            raise ValueError("请按同一时区提供有效起止时间")
        return self


class AgentProcess(Payload):
    sub_process: str
    process_module: str
    code: str


class AgentInfo(Payload):
    ok: bool
    emp_id: str
    name: str
    dept: str
    dept_name: str
    department: str
    role: str
    role_name: str
    job_rank: int
    level_name: str
    pass_line: float | None
    sub_processes: list[AgentProcess]


class AgentProgress(Payload):
    ok: bool
    practice_id: str
    answered_count: int
    total_questions: int
    all_directions: list[str]
    next_direction: str | None


class AgentOpening(AgentProgress):
    sub_process: str
    pass_line: float | None
    first_direction: str | None
    next_question_index: int | None


class AgentRecorded(AgentProgress):
    question_index: int
    direction: str


class LearningResource(Payload):
    title: Point
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class AgentResult(Payload):
    ok: bool
    session_id: str
    answered_count: int
    total_questions: int
    total_score: float | None
    period_best_score: float | None
    rolling_score: float | None
    rolling_count: int | None
    pass_line: float | None
    pass_status: str
    dim_scores: dict[str, float]
    weak_directions: list[str]
    overall_suggestion: str
    learning_resources: list[LearningResource]
    report_token: str
    report_url: str
