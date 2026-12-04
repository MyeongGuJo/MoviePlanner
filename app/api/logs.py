"""실행 로그 조회 및 삭제 API 라우터 (F3014, F3017)."""
from fastapi import APIRouter, HTTPException

from ..schemas import LogEventOut, LogSessionSummary
from ..store import delete_session_logs, get_session_logs, list_log_sessions

router = APIRouter(prefix="/api/logs", tags=["logs"])


@router.get("", response_model=list[LogSessionSummary])
def get_log_sessions():
    return list_log_sessions()


@router.get("/{session_id}", response_model=list[LogEventOut])
def get_log_detail(session_id: str):
    logs = get_session_logs(session_id)
    if not logs:
        raise HTTPException(status_code=404, detail="해당 세션의 실행 로그가 없습니다.")
    return logs


@router.delete("/{session_id}", status_code=204)
def remove_session_logs(session_id: str):
    deleted = delete_session_logs(session_id)
    if deleted == 0:
        raise HTTPException(status_code=404, detail="삭제할 실행 로그가 없습니다.")