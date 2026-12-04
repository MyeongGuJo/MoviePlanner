"""요청 · 응답 Pydantic 스키마 정의 (F3014 ~ F3017)."""
from datetime import date
from typing import Any

from pydantic import BaseModel, Field


# ── 관람 계획 스키마 (F3015 ~ F3016) ─────────────────────────
class PlanIn(BaseModel):
    movie_nm: str = Field(..., min_length=1, description="영화 제목")
    watch_date: date = Field(..., description="관람 예정일 (YYYY-MM-DD)")
    start_time: str | None = Field(default=None, description="시작 시각 (HH:MM)")
    end_time: str | None = Field(default=None, description="종료 시각 (HH:MM)")
    theater_nm: str | None = Field(default=None, description="영화관 이름")
    memo: str | None = Field(default=None, description="메모")


class OverlapWarning(BaseModel):
    plan_id: int
    movie_nm: str
    watch_date: str
    start_time: str | None = None
    end_time: str | None = None
    message: str


class PlanOut(PlanIn):
    plan_id: int
    created_at: str
    overlap_warnings: list[OverlapWarning] = Field(default_factory=list)


# ── 대화 요청 · 응답 스키마 (F3005 ~ F3011, F3017) ──────────
class ChatRequest(BaseModel):
    session_id: str = Field(default="default-session", min_length=1)
    message: str = Field(..., min_length=1)


class TraceStep(BaseModel):
    step: str
    event_type: str
    summary: str
    is_replan: bool = False
    ok: bool | None = None
    duration_ms: int | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class MovieRecommendation(BaseModel):
    rank: int | None = None
    movie_cd: str
    movie_nm: str
    show_tm: int
    required_minutes: int
    watch_grade_nm: str | None = None
    genres: list[str] = Field(default_factory=list)
    latest_start_time: str | None = None
    estimated_end_time: str | None = None
    reason: str


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    intent: str
    extracted_conditions: dict[str, Any] = Field(default_factory=dict)
    plan_steps: list[str] = Field(default_factory=list)
    replan_count: int = 0
    recommendations: list[MovieRecommendation] = Field(default_factory=list)
    theaters: list[dict[str, Any]] = Field(default_factory=list)
    execution_trace: list[TraceStep] = Field(default_factory=list)
    warnings: list[dict[str, str]] = Field(default_factory=list)


# ── 실행 로그 조회 스키마 (F3014) ────────────────────────────
class LogSessionSummary(BaseModel):
    session_id: str
    event_count: int
    replan_count: int
    started_at: str
    last_event_at: str


class LogEventOut(BaseModel):
    log_id: int
    session_id: str
    seq: int
    event_type: str
    step: str
    payload: dict[str, Any]
    created_at: str