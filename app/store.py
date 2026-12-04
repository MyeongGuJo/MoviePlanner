"""SQLite 기반 영구 저장소 (관람 계획 + 실행 로그) 및 세션 대화 메모리 (F3010, F3013~F3016)."""
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

DB_PATH = Path(__file__).resolve().parent.parent / "movie_planner.db"

# 세션별 대화 맥락 저장소 (원본 API 응답 대신 요약된 조건·이력만 보관, F3010)
SESSION_MEMORY: dict[str, dict[str, Any]] = {}


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS plans (
                plan_id INTEGER PRIMARY KEY AUTOINCREMENT,
                movie_nm TEXT NOT NULL,
                watch_date TEXT NOT NULL,
                start_time TEXT,
                end_time TEXT,
                theater_nm TEXT,
                memo TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS execution_logs (
                log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                step TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_logs_session ON execution_logs(session_id, seq)"
        )


def _to_minutes(hhmm: str | None) -> int | None:
    if not hhmm:
        return None
    parts = hhmm.strip().split(":")
    if len(parts) != 2:
        return None
    try:
        h, m = int(parts[0]), int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h * 60 + m
    except ValueError:
        return None
    return None


def find_overlapping_plans(
    watch_date: str,
    start_time: str | None,
    end_time: str | None,
    exclude_plan_id: int | None = None,
) -> list[dict[str, Any]]:
    """같은 날짜에 시간이 겹치는 기존 관람 계획을 찾는다 (F3015)."""
    new_start = _to_minutes(start_time)
    if new_start is None:
        return []
    new_end = _to_minutes(end_time) or (new_start + 120)

    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM plans WHERE watch_date = ?", (watch_date,)
        ).fetchall()

    overlaps = []
    for row in rows:
        if exclude_plan_id is not None and row["plan_id"] == exclude_plan_id:
            continue
        old_start = _to_minutes(row["start_time"])
        if old_start is None:
            continue
        old_end = _to_minutes(row["end_time"]) or (old_start + 120)
        if new_start < old_end and old_start < new_end:
            overlaps.append(
                {
                    "plan_id": row["plan_id"],
                    "movie_nm": row["movie_nm"],
                    "watch_date": row["watch_date"],
                    "start_time": row["start_time"],
                    "end_time": row["end_time"],
                    "message": (
                        f"같은 날({row['watch_date']}) 기존 계획 '{row['movie_nm']}' "
                        f"({row['start_time']}~{row['end_time'] or '미정'})과 시간이 겹칩니다."
                    ),
                }
            )
    return overlaps


# ── 관람 계획 CRUD ───────────────────────────────────────────
def create_plan_record(data: dict[str, Any]) -> dict[str, Any]:
    now = datetime.now().isoformat(timespec="seconds")
    watch_date_str = str(data["watch_date"])
    with _connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO plans (movie_nm, watch_date, start_time, end_time, theater_nm, memo, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["movie_nm"],
                watch_date_str,
                data.get("start_time"),
                data.get("end_time"),
                data.get("theater_nm"),
                data.get("memo"),
                now,
            ),
        )
        plan_id = cur.lastrowid
    overlaps = find_overlapping_plans(
        watch_date_str, data.get("start_time"), data.get("end_time"), exclude_plan_id=plan_id
    )
    record = get_plan_record(plan_id)
    assert record is not None
    record["overlap_warnings"] = overlaps
    return record


def list_plan_records() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM plans ORDER BY watch_date ASC, start_time ASC, plan_id DESC"
        ).fetchall()
    return [{**dict(r), "overlap_warnings": []} for r in rows]


def get_plan_record(plan_id: int) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM plans WHERE plan_id = ?", (plan_id,)).fetchone()
    if not row:
        return None
    return {**dict(row), "overlap_warnings": []}


def update_plan_record(plan_id: int, data: dict[str, Any]) -> dict[str, Any] | None:
    if not get_plan_record(plan_id):
        return None
    watch_date_str = str(data["watch_date"])
    with _connect() as conn:
        conn.execute(
            """
            UPDATE plans
            SET movie_nm = ?, watch_date = ?, start_time = ?, end_time = ?, theater_nm = ?, memo = ?
            WHERE plan_id = ?
            """,
            (
                data["movie_nm"],
                watch_date_str,
                data.get("start_time"),
                data.get("end_time"),
                data.get("theater_nm"),
                data.get("memo"),
                plan_id,
            ),
        )
    overlaps = find_overlapping_plans(
        watch_date_str, data.get("start_time"), data.get("end_time"), exclude_plan_id=plan_id
    )
    record = get_plan_record(plan_id)
    assert record is not None
    record["overlap_warnings"] = overlaps
    return record


def delete_plan_record(plan_id: int) -> bool:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM plans WHERE plan_id = ?", (plan_id,))
        return cur.rowcount > 0


# ── 실행 로그 저장/조회/삭제 (수정 함수는 의도적으로 두지 않음, F3014) ──
def append_execution_log(
    session_id: str, event_type: str, step: str, payload: dict[str, Any], created_at: str
) -> None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM execution_logs WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        next_seq = row["next_seq"] if row else 1
        conn.execute(
            """
            INSERT INTO execution_logs (session_id, seq, event_type, step, payload, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (session_id, next_seq, event_type, step, json.dumps(payload, ensure_ascii=False), created_at),
        )


def list_log_sessions() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT
                session_id,
                COUNT(*) AS event_count,
                SUM(CASE WHEN event_type = 'replan' THEN 1 ELSE 0 END) AS replan_count,
                MIN(created_at) AS started_at,
                MAX(created_at) AS last_event_at
            FROM execution_logs
            GROUP BY session_id
            ORDER BY last_event_at DESC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def get_session_logs(session_id: str) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT log_id, session_id, seq, event_type, step, payload, created_at
            FROM execution_logs
            WHERE session_id = ?
            ORDER BY seq ASC
            """,
            (session_id,),
        ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["payload"] = json.loads(item["payload"])
        result.append(item)
    return result


def delete_session_logs(session_id: str) -> int:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM execution_logs WHERE session_id = ?", (session_id,))
        return cur.rowcount


init_db()