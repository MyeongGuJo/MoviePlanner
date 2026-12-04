"""LangGraph 기반 메인 Agent (F3005 ~ F3012).

그래프 구조:
    START -> analyze -> plan -> (execute -> evaluate -> [replan? -> plan | respond]) | respond -> END
"""
import json
import os
import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal, TypedDict

import requests
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph

from .events import event_bus
from .store import SESSION_MEMORY
from .tools import TOOLS

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=ENV_PATH, override=True)

DEFAULT_MAX_REPLAN = int(os.getenv("MAX_REPLAN_COUNT", "3"))
DEFAULT_AD_BUFFER = int(os.getenv("AD_BUFFER_MINUTES", "15"))


class AgentState(TypedDict, total=False):
    session_id: str
    user_message: str
    intent: str
    intent_reason: str
    conditions: dict[str, Any]
    needs_clarification: bool
    clarification_question: str
    tool_plan: list[dict[str, Any]]
    replan_count: int
    max_replan_count: int
    replan_limit_reached: bool
    boxoffice_cache: dict[str, Any]
    detail_cache: dict[str, dict[str, Any]]
    theaters_cache: dict[str, dict[str, Any]]
    valid_candidates: list[dict[str, Any]]
    excluded_candidates: list[dict[str, Any]]
    theaters: list[dict[str, Any]]
    estimate_notice: str | None
    warnings: list[dict[str, str]]
    trace: list[dict[str, Any]]
    reply: str


def _get_api_key() -> str:
    load_dotenv(dotenv_path=ENV_PATH, override=True)
    return (os.getenv("GMS_API_KEY") or os.getenv("OPENAI_API_KEY") or "").strip().strip("\"'")


def _mask_secret(text: str, secret: str) -> str:
    if secret and len(secret) > 6:
        return text.replace(secret, secret[:4] + "****")
    return text


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
        return "\n".join(parts)
    return str(content)


def _invoke_llm(system_prompt: str, user_prompt: str) -> str:
    """SSAFY GMS(ChatOpenAI + x-api-key 헤더) 및 OpenAI 호환 엔드포인트 호출."""
    api_key = _get_api_key()
    if not api_key:
        raise ValueError("MISSING_API_KEY")

    base_url = (os.getenv("OPENAI_BASE_URL") or "").strip().strip("\"'")
    model = (os.getenv("OPENAI_MODEL") or "claude-haiku-5-5").strip().strip("\"'")

    # 1) SSAFY GMS 표준 양식 (ChatOpenAI + base_url + default_headers x-api-key)
    kwargs: dict[str, Any] = {
        "model": model,
        "api_key": api_key,
        "timeout": 25,
    }
    if base_url:
        kwargs["base_url"] = base_url
        kwargs["default_headers"] = {"x-api-key": api_key}

    try:
        llm = ChatOpenAI(**kwargs)
        resp = llm.invoke([SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)])
        return _content_to_text(resp.content)
    except Exception as first_err:
        # 2) 엔드포인트가 /messages 전용인 경우 자동 폴백
        if "api.anthropic.com" in base_url:
            endpoint = f"{base_url.rstrip('/')}/messages"
            res = requests.post(
                endpoint,
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": model,
                    "max_tokens": 1024,
                    "temperature": 0,
                    "system": system_prompt,
                    "messages": [{"role": "user", "content": user_prompt}],
                },
                timeout=25,
            )
            if res.ok:
                blocks = res.json().get("content", [])
                return "\n".join(
                    b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"
                )
            raise RuntimeError(
                f"ChatOpenAI 실패({first_err}) / Messages 실패(HTTP {res.status_code}: {res.text[:200]})"
            )
        raise


def _record_trace(
    state: AgentState,
    step: str,
    event_type: str,
    summary: str,
    payload: dict[str, Any] | None = None,
    is_replan: bool = False,
    ok: bool | None = None,
    duration_ms: int | None = None,
) -> None:
    session_id = state["session_id"]
    full_payload = {
        "summary": summary,
        "is_replan": is_replan,
        **(payload or {}),
    }
    if ok is not None:
        full_payload["ok"] = ok
    if duration_ms is not None:
        full_payload["duration_ms"] = duration_ms

    event_bus.publish(session_id, event_type, step, full_payload)
    state.setdefault("trace", []).append(
        {
            "step": step,
            "event_type": event_type,
            "summary": summary,
            "is_replan": is_replan,
            "ok": ok,
            "duration_ms": duration_ms,
            "detail": payload or {},
        }
    )


def _hhmm_to_min(hhmm: str | None) -> int | None:
    if not hhmm:
        return None
    m = re.match(r"^(\d{1,2}):(\d{2})$", hhmm.strip())
    if not m:
        return None
    h, mm = int(m.group(1)), int(m.group(2))
    if 0 <= h <= 23 and 0 <= mm <= 59:
        return h * 60 + mm
    return None


def _min_to_hhmm(mins: int) -> str:
    h = (mins // 60) % 24
    m = mins % 60
    return f"{h:02d}:{m:02d}"


def _extract_json_block(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if "```" in cleaned:
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.MULTILINE).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


# ── 노드 1: 분석 (F3005, F3010) ──────────────────────────────
def analyze_node(state: AgentState) -> AgentState:
    _record_trace(state, "analyze", "node_enter", "요청 분석 및 조건 추출 시작")
    session_id = state["session_id"]
    msg = state["user_message"].strip()
    prev_mem = SESSION_MEMORY.get(session_id, {})
    prev_cond = prev_mem.get("conditions", {})
    was_clarifying = bool(prev_mem.get("awaiting_clarification", False))

    api_key = _get_api_key()
    if not api_key:
        print("[LLM ERROR] .env 파일에 GMS_API_KEY 또는 OPENAI_API_KEY가 비어 있습니다.")
        state.setdefault("warnings", []).append(
            {
                "code": "MISSING_OPENAI_KEY",
                "message": "GMS_API_KEY(또는 OPENAI_API_KEY)가 설정되지 않았습니다. .env 파일을 확인해 주세요.",
            }
        )
        _record_trace(
            state,
            "analyze",
            "error",
            "API 키 누락으로 분석 중단",
            {"code": "MISSING_OPENAI_KEY"},
            ok=False,
        )
        state["intent"] = "missing_key"
        state["intent_reason"] = "LLM API 키 미설정"
        state["conditions"] = prev_cond.copy()
        state["needs_clarification"] = False
        _record_trace(state, "analyze", "node_exit", "요청 분석 종료 (API 키 누락)")
        return state

    today = date.today()
    weekday_ko = ["월", "화", "수", "목", "금", "토", "일"][today.weekday()]
    system_prompt = f"""당신은 영화 관람 플래너의 의도·조건 분석기입니다.
오늘 날짜는 {today.isoformat()} ({weekday_ko}요일)입니다.
사용자 발화와 이전 대화 조건을 분석해 반드시 아래 JSON 형식으로만 답하세요.
설명 문장 없이 순수 JSON 객체 하나만 출력하고, 추출할 수 없는 값은 null로 두세요.

{{
  "intent": "plan_movie | fact_query | confirm_plan | smalltalk",
  "intent_reason": "의도를 이렇게 분류한 한 줄 근거",
  "watch_date": "YYYY-MM-DD 또는 null",
  "start_after": "HH:MM (24시간제, 예: 오후 3시 -> 15:00) 또는 null",
  "end_before": "HH:MM (24시간제, 예: 7시 전 -> 19:00) 또는 null",
  "region": "지역명 (예: 강남, 홍대) 또는 null",
  "genre_pref": "선호 장르 또는 null",
  "keep_previous_conditions": true/false,
  "exclude_previous_movies": true/false
}}

분류 기준:
- plan_movie: 시간·날짜·지역 조건에 맞는 영화 관람 계획을 추천받으려는 요청 (직전 되묻기 질문에 대한 보충 답변 포함)
- fact_query: 단순 박스오피스 순위 또는 특정 지역 영화관 위치만 묻는 조회 요청
- confirm_plan: 추천받은 영화를 계획으로 저장·확정하고 싶다는 표현
- smalltalk: 인사, 감사, 서비스 사용법 질문 등 외부 조회가 필요 없는 일반 대화"""

    user_prompt = (
        f"이전 대화 조건: {json.dumps(prev_cond, ensure_ascii=False)}\n"
        f"직전 턴 되묻기 대기 여부: {was_clarifying}\n"
        f"이전에 추천한 영화 코드 목록: {json.dumps(prev_mem.get('recommended_movie_cds', []), ensure_ascii=False)}\n"
        f"현재 사용자 발화: {msg}"
    )

    try:
        raw_text = _invoke_llm(system_prompt, user_prompt)
        parsed = _extract_json_block(raw_text)
    except Exception as exc:
        safe_err = _mask_secret(f"{type(exc).__name__}: {exc}", api_key)
        print(f"[LLM ERROR] {safe_err}")
        state.setdefault("warnings", []).append(
            {
                "code": "LLM_ERROR",
                "message": "LLM 모델 호출 중 오류가 발생했습니다. 터미널의 [LLM ERROR] 메시지와 .env 설정을 확인해 주세요.",
            }
        )
        _record_trace(
            state,
            "analyze",
            "error",
            "LLM 분석 호출 실패",
            {"error_type": type(exc).__name__},
            ok=False,
        )
        state["intent"] = "llm_error"
        state["intent_reason"] = "LLM 호출 실패"
        state["conditions"] = prev_cond.copy()
        state["needs_clarification"] = False
        _record_trace(state, "analyze", "node_exit", "요청 분석 종료 (LLM 오류)")
        return state

    intent = parsed.get("intent") or "plan_movie"
    intent_reason = parsed.get("intent_reason") or "사용자 발화 의도 분석 완료"

    merged: dict[str, Any] = {}
    should_keep = (
        bool(parsed.get("keep_previous_conditions"))
        or was_clarifying
        or intent in ("smalltalk", "confirm_plan")
    )
    if should_keep and prev_cond:
        merged.update(prev_cond)

    for key in ("watch_date", "start_after", "end_before", "region", "genre_pref"):
        val = parsed.get(key)
        if val not in (None, "", "null"):
            merged[key] = val
        elif key not in merged:
            merged[key] = None

    exclude_cds = list(prev_cond.get("exclude_movie_cds", [])) if should_keep else []
    if parsed.get("exclude_previous_movies"):
        for cd in prev_mem.get("recommended_movie_cds", []):
            if cd not in exclude_cds:
                exclude_cds.append(cd)
    merged["exclude_movie_cds"] = exclude_cds

    _record_trace(
        state,
        "analyze",
        "llm_decision",
        f"의도 분류: {intent} — {intent_reason}",
        {"intent": intent, "reason": intent_reason, "conditions": merged},
        ok=True,
    )

    needs_clarification = False
    clarification_q = ""
    if intent == "plan_movie" and merged.get("end_before") and not merged.get("start_after"):
        needs_clarification = True
        clarification_q = (
            f"{merged['end_before']} 전에 관람을 마치려면 시작 기준 시각이 필요합니다. "
            "몇 시 이후부터 영화를 볼 수 있는지 알려주시면 러닝타임과 여유 시간(15분)을 역산해 추천해 드릴게요."
        )

    state["intent"] = intent
    state["intent_reason"] = intent_reason
    state["conditions"] = merged
    state["needs_clarification"] = needs_clarification
    state["clarification_question"] = clarification_q
    _record_trace(state, "analyze", "node_exit", "요청 분석 완료")
    return state


# ── 노드 2: 계획 수립 (F3006, F3009) ─────────────────────────
def plan_node(state: AgentState) -> AgentState:
    replan_count = state.get("replan_count", 0)
    is_replan = replan_count > 0
    _record_trace(
        state,
        "plan",
        "node_enter",
        f"{'재계획 수립 (' + str(replan_count) + '회차)' if is_replan else '작업 계획 수립 시작'}",
        {"replan_count": replan_count},
        is_replan=is_replan,
    )

    intent = state.get("intent", "plan_movie")
    cond = state.get("conditions", {})

    if intent in ("smalltalk", "confirm_plan", "missing_key", "llm_error") or state.get(
        "needs_clarification"
    ):
        state["tool_plan"] = []
        _record_trace(
            state,
            "plan",
            "node_exit",
            "외부 Tool 호출이 필요 없는 요청으로 계획 생략",
            {"tool_plan": []},
            is_replan=is_replan,
        )
        return state

    batch_ranges = [(0, 3), (3, 6), (6, 10), (0, 10)]
    start_idx, end_idx = batch_ranges[min(replan_count, len(batch_ranges) - 1)]

    steps: list[dict[str, Any]] = []
    if intent == "fact_query" and cond.get("region") and not cond.get("watch_date"):
        steps.append({"tool": "search_theaters", "args": {"region": cond["region"], "limit": 5}})
    elif intent == "fact_query" and not cond.get("start_after") and not cond.get("end_before"):
        steps.append(
            {
                "tool": "search_boxoffice",
                "args": {"target_date": cond.get("watch_date")},
                "slice": [0, 10],
            }
        )
        if cond.get("region"):
            steps.append({"tool": "search_theaters", "args": {"region": cond["region"], "limit": 5}})
    else:
        steps.append(
            {
                "tool": "search_boxoffice",
                "args": {"target_date": cond.get("watch_date")},
                "slice": [start_idx, end_idx],
            }
        )
        steps.append({"tool": "get_movie_detail", "from_prev": "movies"})
        if cond.get("region"):
            steps.append({"tool": "search_theaters", "args": {"region": cond["region"], "limit": 5}})

    state["tool_plan"] = steps
    _record_trace(
        state,
        "plan",
        "node_exit",
        f"작업 계획 수립 완료 ({len(steps)}단계)",
        {"tool_plan": steps, "replan_count": replan_count},
        is_replan=is_replan,
    )
    return state


def route_after_plan(state: AgentState) -> Literal["execute", "respond"]:
    if not state.get("tool_plan"):
        return "respond"
    return "execute"


# ── 노드 3: Tool 호출 및 결과 통합 (F3007, F3009, F3012) ─────
def execute_node(state: AgentState) -> AgentState:
    replan_count = state.get("replan_count", 0)
    is_replan = replan_count > 0
    _record_trace(state, "execute", "node_enter", "Tool 실행 단계 시작", is_replan=is_replan)

    boxoffice_cache = state.setdefault("boxoffice_cache", {})
    detail_cache = state.setdefault("detail_cache", {})
    theaters_cache = state.setdefault("theaters_cache", {})

    movies_list: list[dict[str, Any]] = []
    slice_range = (0, 3)

    for step_spec in state.get("tool_plan", []):
        tool_name = step_spec["tool"]
        tool_obj = TOOLS.get(tool_name)
        if not tool_obj:
            continue

        if tool_name == "search_boxoffice":
            target_date = step_spec.get("args", {}).get("target_date")
            slice_range = tuple(step_spec.get("slice", (0, 3)))
            cache_key = str(target_date or "DEFAULT")

            _record_trace(
                state,
                "execute",
                "tool_request",
                f"search_boxoffice 호출 요청 (target_date={target_date})",
                {"tool": tool_name, "input": {"target_date": target_date}, "cached": cache_key in boxoffice_cache},
                is_replan=is_replan,
            )

            if cache_key in boxoffice_cache:
                res = boxoffice_cache[cache_key]
                elapsed = 0
            else:
                t0 = time.perf_counter()
                res = tool_obj.run(target_date=target_date)
                elapsed = int((time.perf_counter() - t0) * 1000)
                boxoffice_cache[cache_key] = res

            _record_trace(
                state,
                "execute",
                "tool_response",
                f"search_boxoffice 응답 ({'성공' if res['ok'] else res['error']['code']})",
                {"tool": tool_name, "ok": res["ok"], "error": res.get("error")},
                is_replan=is_replan,
                ok=res["ok"],
                duration_ms=elapsed,
            )

            if res["ok"]:
                movies_list = res["data"]["movies"]
                if res["data"].get("is_estimated"):
                    state["estimate_notice"] = res["data"].get("estimate_notice")
            else:
                state.setdefault("warnings", []).append(res["error"])

        elif tool_name == "get_movie_detail":
            batch = movies_list[slice_range[0] : slice_range[1]]
            for m in batch:
                cd = m["movie_cd"]
                _record_trace(
                    state,
                    "execute",
                    "tool_request",
                    f"get_movie_detail 호출 요청 ({m['movie_nm']}, movie_cd={cd})",
                    {"tool": tool_name, "input": {"movie_cd": cd}, "cached": cd in detail_cache},
                    is_replan=is_replan,
                )
                if cd in detail_cache:
                    res = detail_cache[cd]
                    elapsed = 0
                else:
                    t0 = time.perf_counter()
                    res = tool_obj.run(movie_cd=cd)
                    elapsed = int((time.perf_counter() - t0) * 1000)
                    detail_cache[cd] = res

                _record_trace(
                    state,
                    "execute",
                    "tool_response",
                    f"get_movie_detail ({m['movie_nm']}) 응답 → {'성공' if res['ok'] else res['error']['code']}",
                    {"tool": tool_name, "movie_cd": cd, "ok": res["ok"], "error": res.get("error")},
                    is_replan=is_replan,
                    ok=res["ok"],
                    duration_ms=elapsed,
                )

        elif tool_name == "search_theaters":
            region = step_spec.get("args", {}).get("region", "")
            limit = step_spec.get("args", {}).get("limit", 5)
            _record_trace(
                state,
                "execute",
                "tool_request",
                f"search_theaters 호출 요청 (region={region})",
                {"tool": tool_name, "input": {"region": region}, "cached": region in theaters_cache},
                is_replan=is_replan,
            )
            if region in theaters_cache:
                res = theaters_cache[region]
                elapsed = 0
            else:
                t0 = time.perf_counter()
                res = tool_obj.run(region=region, limit=limit)
                elapsed = int((time.perf_counter() - t0) * 1000)
                theaters_cache[region] = res

            _record_trace(
                state,
                "execute",
                "tool_response",
                f"search_theaters ({region}) 응답 → {'성공' if res['ok'] else res['error']['code']}",
                {"tool": tool_name, "region": region, "ok": res["ok"], "error": res.get("error")},
                is_replan=is_replan,
                ok=res["ok"],
                duration_ms=elapsed,
            )

            if res["ok"]:
                state["theaters"] = res["data"]["theaters"]
            else:
                state.setdefault("warnings", []).append(res["error"])

    _record_trace(state, "execute", "node_exit", "Tool 실행 단계 완료", is_replan=is_replan)
    return state


# ── 노드 4: 제약 적합성 판단 및 재계획 결정 (F3008, F3009) ────
def evaluate_node(state: AgentState) -> AgentState:
    replan_count = state.get("replan_count", 0)
    max_replan = state.get("max_replan_count", DEFAULT_MAX_REPLAN)
    is_replan = replan_count > 0
    _record_trace(state, "evaluate", "node_enter", "제약 조건 적합성 판단 시작", is_replan=is_replan)

    cond = state.get("conditions", {})
    start_min = _hhmm_to_min(cond.get("start_after"))
    end_min = _hhmm_to_min(cond.get("end_before"))
    genre_pref = (cond.get("genre_pref") or "").strip()
    exclude_cds = set(cond.get("exclude_movie_cds") or [])

    rank_map: dict[str, dict[str, Any]] = {}
    total_boxoffice_count = 0
    for bo_res in state.get("boxoffice_cache", {}).values():
        if bo_res.get("ok"):
            movies = bo_res["data"]["movies"]
            total_boxoffice_count = max(total_boxoffice_count, len(movies))
            for m in movies:
                rank_map[m["movie_cd"]] = m

    valid: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []

    for cd, dt_res in state.get("detail_cache", {}).items():
        base = rank_map.get(cd, {"movie_cd": cd, "movie_nm": cd, "rank": None})
        if not dt_res.get("ok"):
            excluded.append(
                {
                    "movie_cd": cd,
                    "movie_nm": base.get("movie_nm", cd),
                    "reason": dt_res["error"]["message"],
                }
            )
            continue

        info = dt_res["data"]
        if cd in exclude_cds:
            excluded.append(
                {
                    "movie_cd": cd,
                    "movie_nm": info["movie_nm"],
                    "reason": "이전 요청에서 이미 추천되어 제외된 영화",
                }
            )
            continue

        show_tm = info["show_tm"]
        required_minutes = show_tm + DEFAULT_AD_BUFFER

        if genre_pref and info.get("genres"):
            if not any(genre_pref in g for g in info["genres"]):
                excluded.append(
                    {
                        "movie_cd": cd,
                        "movie_nm": info["movie_nm"],
                        "reason": f"선호 장르('{genre_pref}')와 불일치 (장르: {', '.join(info['genres'])})",
                    }
                )
                continue

        latest_start_str: str | None = None
        estimated_end_str: str | None = None

        if start_min is not None and end_min is not None:
            available = end_min - start_min
            if required_minutes > available:
                excluded.append(
                    {
                        "movie_cd": cd,
                        "movie_nm": info["movie_nm"],
                        "reason": (
                            f"필요 시간 {required_minutes}분(러닝타임 {show_tm}분 + 여유 {DEFAULT_AD_BUFFER}분)이 "
                            f"가용 시간 {available}분({cond['start_after']}~{cond['end_before']})을 초과함"
                        ),
                    }
                )
                continue
            latest_start_m = end_min - required_minutes
            latest_start_str = _min_to_hhmm(latest_start_m)
            estimated_end_str = _min_to_hhmm(start_min + required_minutes)
            reason_text = (
                f"러닝타임 {show_tm}분 + 광고·입장 여유 {DEFAULT_AD_BUFFER}분 = 총 {required_minutes}분 소요. "
                f"{cond['end_before']} 전 종료를 위해 늦어도 {latest_start_str} 상영 회차에 시작해야 합니다."
            )
        elif start_min is not None:
            estimated_end_str = _min_to_hhmm(start_min + required_minutes)
            reason_text = (
                f"러닝타임 {show_tm}분 + 여유 {DEFAULT_AD_BUFFER}분 = 총 {required_minutes}분 소요 "
                f"({cond['start_after']} 시작 시 약 {estimated_end_str} 종료 예상)."
            )
        elif end_min is not None:
            latest_start_str = _min_to_hhmm(end_min - required_minutes)
            reason_text = (
                f"{cond['end_before']} 전 종료를 위해 늦어도 {latest_start_str}에는 시작해야 합니다 "
                f"(총 {required_minutes}분 소요)."
            )
        else:
            reason_text = f"러닝타임 {show_tm}분 (여유 시간 포함 총 {required_minutes}분 소요)."

        valid.append(
            {
                "rank": base.get("rank"),
                "movie_cd": cd,
                "movie_nm": info["movie_nm"],
                "show_tm": show_tm,
                "required_minutes": required_minutes,
                "watch_grade_nm": info.get("watch_grade_nm"),
                "genres": info.get("genres", []),
                "latest_start_time": latest_start_str,
                "estimated_end_time": estimated_end_str,
                "reason": reason_text,
            }
        )

    valid.sort(key=lambda x: (x["rank"] is None, x["rank"] or 999))
    state["valid_candidates"] = valid
    state["excluded_candidates"] = excluded

    has_fatal_key_error = any(w.get("code") == "INVALID_KEY" for w in state.get("warnings", []))

    if (
        state.get("intent") == "plan_movie"
        and len(valid) == 0
        and not has_fatal_key_error
        and total_boxoffice_count > 0
    ):
        if replan_count < max_replan:
            next_replan = replan_count + 1
            state["replan_count"] = next_replan
            _record_trace(
                state,
                "evaluate",
                "replan",
                f"제약 조건을 충족하는 후보가 없어 재계획 수행 ({next_replan}/{max_replan}회)",
                {
                    "replan_count": next_replan,
                    "max_replan_count": max_replan,
                    "excluded_count": len(excluded),
                },
                is_replan=True,
                ok=False,
            )
            return state
        else:
            state["replan_limit_reached"] = True
            _record_trace(
                state,
                "evaluate",
                "node_exit",
                f"재계획 상한({max_replan}회) 도달로 탐색 종료",
                {"replan_count": replan_count, "valid_count": 0},
                is_replan=True,
                ok=False,
            )
            return state

    _record_trace(
        state,
        "evaluate",
        "node_exit",
        f"제약 판단 완료 (적합 후보 {len(valid)}건, 제외 {len(excluded)}건)",
        {"valid_count": len(valid), "excluded_count": len(excluded)},
        is_replan=is_replan,
        ok=True,
    )
    return state


def route_after_evaluate(state: AgentState) -> Literal["plan", "respond"]:
    if (
        state.get("intent") == "plan_movie"
        and len(state.get("valid_candidates", [])) == 0
        and not state.get("replan_limit_reached", False)
        and state.get("replan_count", 0) > 0
        and not any(w.get("code") == "INVALID_KEY" for w in state.get("warnings", []))
        and any(v.get("ok") for v in state.get("boxoffice_cache", {}).values())
    ):
        return "plan"
    return "respond"


# ── 노드 5: 최종 응답 생성 및 대화 맥락 갱신 (F3010, F3011) ───
def respond_node(state: AgentState) -> AgentState:
    _record_trace(state, "respond", "node_enter", "최종 응답 생성 시작")
    session_id = state["session_id"]
    intent = state.get("intent", "plan_movie")
    cond = state.get("conditions", {})
    valid = state.get("valid_candidates", [])
    excluded = state.get("excluded_candidates", [])
    theaters = state.get("theaters", [])
    warnings = state.get("warnings", [])

    if intent == "missing_key":
        reply = (
            "LLM API 키가 설정되지 않아 요청을 처리할 수 없습니다.\n"
            "프로젝트 루트의 `.env` 파일에 `GMS_API_KEY`(또는 `OPENAI_API_KEY`)를 입력해 주세요."
        )
    elif intent == "llm_error":
        reply = (
            "AI 모델 호출 중 오류가 발생했습니다. 서버 터미널의 `[LLM ERROR]` 로그와 `.env` 설정을 확인해 주세요."
        )
    elif state.get("needs_clarification"):
        reply = state["clarification_question"]
    elif intent == "smalltalk":
        try:
            reply = _invoke_llm(
                "당신은 영화 관람 플래너 AI입니다. 외부 API 호출 없이 답할 수 있는 인사나 "
                "사용법 질문에 친절하고 간결하게 답하세요. "
                "예시 질문으로 '토요일 오후 3시 이후 강남에서 영화 보고 7시 전에 끝내고 싶어'를 안내하세요.",
                state["user_message"],
            )
        except Exception:
            reply = (
                "안녕하세요! 영화 관람 플래너입니다. 날짜, 희망 시작 시각, 종료 제약 시각, 지역을 말씀해 주시면 "
                "박스오피스와 러닝타임을 계산해 알맞은 영화와 주변 영화관을 추천해 드립니다."
            )
    elif intent == "confirm_plan":
        reply = (
            "추천된 영화 카드의 **[이 영화 계획에 저장]** 버튼을 누르거나, 상단의 **[관람 계획 관리]** 탭에서 "
            "영화명·관람 날짜·시작/종료 시각을 입력해 바로 저장할 수 있습니다."
        )
    else:
        lines: list[str] = []
        if state.get("estimate_notice"):
            lines.append(f"※ {state['estimate_notice']}\n")

        if any(w.get("code") == "INVALID_KEY" for w in warnings):
            key_msgs = [w["message"] for w in warnings if w.get("code") == "INVALID_KEY"]
            lines.append("⚠️ **외부 API 키 확인 필요**: " + " / ".join(key_msgs))
            lines.append("`.env` 파일에 `KOBIS_API_KEY`와 `KAKAO_REST_API_KEY`를 설정한 뒤 다시 요청해 주세요.")
        elif valid:
            lines.append(f"조건에 맞는 영화 **{len(valid)}편**을 찾았습니다.\n")
            for idx, item in enumerate(valid[:5], start=1):
                rank_tag = f"[박스오피스 {item['rank']}위] " if item.get("rank") else ""
                grade = f" · {item['watch_grade_nm']}" if item.get("watch_grade_nm") else ""
                genres = f" ({', '.join(item['genres'])})" if item.get("genres") else ""
                lines.append(f"**{idx}. {rank_tag}{item['movie_nm']}**{genres}{grade}")
                lines.append(f"- 판단 근거: {item['reason']}")
        elif intent == "fact_query" and any(v.get("ok") for v in state.get("boxoffice_cache", {}).values()):
            for bo_res in state.get("boxoffice_cache", {}).values():
                if bo_res.get("ok"):
                    lines.append(f"**박스오피스 순위 ({bo_res['data']['queried_date']} 기준)**")
                    for m in bo_res["data"]["movies"][:10]:
                        lines.append(f"- {m['rank']}위: {m['movie_nm']} (개봉일: {m.get('open_dt') or '미정'})")
        elif not valid and not theaters:
            if state.get("replan_limit_reached"):
                lines.append(
                    f"재계획 상한(**{state.get('max_replan_count', DEFAULT_MAX_REPLAN)}회**)까지 대안을 탐색했으나, "
                    "지정하신 시간 제약 조건을 충족하는 영화를 찾지 못했습니다."
                )
            else:
                lines.append("요청하신 조건에 맞는 영화를 찾지 못했습니다.")
            lines.append("관람 시작 희망 시각을 앞당기거나 종료 제약 시각을 조금 늦춰서 다시 요청해 보세요.")

        if excluded:
            lines.append("\n**제외된 후보 및 사유**")
            for ex in excluded[:6]:
                lines.append(f"- {ex['movie_nm']}: {ex['reason']}")

        if theaters:
            lines.append(f"\n**{cond.get('region', '')} 주변 영화관 (카카오 로컬 검색 결과)**")
            for th in theaters[:5]:
                addr = th.get("address") or "주소 정보 없음"
                link = f" — {th['url']}" if th.get("url") else ""
                lines.append(f"- {th['name']} ({addr}){link}")
            lines.append("※ 실제 회차별 상영 시간표는 각 영화관 예매 페이지에서 확인해 주세요.")

        reply = "\n".join(lines)

    prev_rec_cds = SESSION_MEMORY.get(session_id, {}).get("recommended_movie_cds", [])
    SESSION_MEMORY[session_id] = {
        "conditions": cond,
        "recommended_movie_cds": [v["movie_cd"] for v in valid[:5]] if valid else prev_rec_cds,
        "awaiting_clarification": bool(state.get("needs_clarification", False)),
        "last_updated": datetime.now().isoformat(timespec="seconds"),
    }

    state["reply"] = reply
    _record_trace(state, "respond", "node_exit", "최종 응답 생성 완료", ok=True)
    return state


def build_agent_graph():
    builder = StateGraph(AgentState)
    builder.add_node("analyze", analyze_node)
    builder.add_node("plan", plan_node)
    builder.add_node("execute", execute_node)
    builder.add_node("evaluate", evaluate_node)
    builder.add_node("respond", respond_node)

    builder.add_edge(START, "analyze")
    builder.add_edge("analyze", "plan")
    builder.add_conditional_edges(
        "plan",
        route_after_plan,
        {"execute": "execute", "respond": "respond"},
    )
    builder.add_edge("execute", "evaluate")
    builder.add_conditional_edges(
        "evaluate",
        route_after_evaluate,
        {"plan": "plan", "respond": "respond"},
    )
    builder.add_edge("respond", END)
    return builder.compile()


AGENT_GRAPH = build_agent_graph()


def run_movie_agent(session_id: str, user_message: str) -> dict[str, Any]:
    initial_state: AgentState = {
        "session_id": session_id,
        "user_message": user_message,
        "replan_count": 0,
        "max_replan_count": DEFAULT_MAX_REPLAN,
        "replan_limit_reached": False,
        "boxoffice_cache": {},
        "detail_cache": {},
        "theaters_cache": {},
        "valid_candidates": [],
        "excluded_candidates": [],
        "theaters": [],
        "warnings": [],
        "trace": [],
    }
    final_state = AGENT_GRAPH.invoke(initial_state)
    return {
        "session_id": session_id,
        "reply": final_state.get("reply", ""),
        "intent": final_state.get("intent", "unknown"),
        "extracted_conditions": final_state.get("conditions", {}),
        "plan_steps": [s["tool"] for s in final_state.get("tool_plan", [])],
        "replan_count": final_state.get("replan_count", 0),
        "recommendations": final_state.get("valid_candidates", [])[:5],
        "theaters": final_state.get("theaters", []),
        "execution_trace": final_state.get("trace", []),
        "warnings": final_state.get("warnings", []),
    }