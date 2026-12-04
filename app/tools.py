"""영화 도메인 외부 API Tool 3종 (F3001 ~ F3004).

외부 API 출처 및 이용 조건 (NF3007):
1. 영화진흥위원회(KOBIS) 오픈 API — 일일 호출 한도 3,000회
2. 카카오 로컬 REST API — 일일 100,000건 / 월 3,000,000건 한도
"""
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable, Literal

import requests
from dotenv import load_dotenv

load_dotenv()


def ok(data: dict) -> dict:
    return {"ok": True, "data": data}


def fail(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}


@dataclass
class Tool:
    name: str
    tool_type: Literal["external_api", "local_server_api"]  # F3001: 외부 API 툴 / 로컬 서버 툴 구분
    description: str
    parameters: dict
    output_schema: dict
    func: Callable

    def run(self, **kwargs) -> dict:
        try:
            return self.func(**kwargs)
        except TypeError:
            return fail("BAD_ARGUMENT", "입력 인자가 Tool 스키마 규약과 다릅니다.")
        except Exception:
            return fail("UPSTREAM_ERROR", "Tool 실행 중 예기치 않은 오류가 발생했습니다.")


def _yesterday() -> date:
    return date.today() - timedelta(days=1)


def _parse_date(date_str: str) -> date | None:
    cleaned = date_str.strip().replace("-", "")
    if len(cleaned) != 8 or not cleaned.isdigit():
        return None
    try:
        return datetime.strptime(cleaned, "%Y%m%d").date()
    except ValueError:
        return None


def search_boxoffice(target_date: str | None = None) -> dict:
    key = os.getenv("KOBIS_API_KEY", "").strip()
    if not key:
        return fail("INVALID_KEY", "KOBIS_API_KEY가 설정되지 않았습니다.")

    latest_available = _yesterday()
    is_estimated = False
    estimate_notice = None

    if not target_date or not str(target_date).strip():
        requested_date = latest_available
        queried_date = latest_available
        is_estimated = True
        estimate_notice = (
            f"기준 날짜가 지정되지 않아 기본값(최근 확정 집계일: {queried_date.isoformat()})으로 조회했습니다."
        )
    else:
        parsed = _parse_date(str(target_date))
        if parsed is None:
            return fail("BAD_ARGUMENT", "target_date는 YYYY-MM-DD 또는 YYYYMMDD 형식이어야 합니다.")
        requested_date = parsed
        if parsed >= date.today():
            queried_date = latest_available
            is_estimated = True
            estimate_notice = (
                f"요청하신 관람 예정일({requested_date.isoformat()})의 박스오피스는 아직 집계되지 않아 "
                f"가장 최근 확정 집계일({queried_date.isoformat()}) 기준으로 조회한 추정 후보입니다."
            )
        else:
            queried_date = parsed

    url = "http://www.kobis.or.kr/kobisopenapi/webservice/rest/boxoffice/searchDailyBoxOfficeList.json"
    try:
        res = requests.get(
            url,
            params={"key": key, "targetDt": queried_date.strftime("%Y%m%d")},
            timeout=10,
        )
        res.raise_for_status()
        body = res.json()
    except requests.RequestException:
        return fail("UPSTREAM_ERROR", "KOBIS 박스오피스 API 호출에 실패했습니다.")

    if "faultInfo" in body:
        return fail("INVALID_KEY", "KOBIS API 키가 유효하지 않거나 호출 한도를 초과했습니다.")

    raw_list = body.get("boxOfficeResult", {}).get("dailyBoxOfficeList", [])
    if not raw_list:
        return fail("NO_DATA", f"{queried_date.isoformat()} 일자의 박스오피스 결과가 없습니다.")

    movies = [
        {
            "rank": int(item.get("rank", idx + 1)),
            "movie_cd": item.get("movieCd"),
            "movie_nm": item.get("movieNm"),
            "open_dt": item.get("openDt") or None,
            "audi_acc": item.get("audiAcc") or None,
        }
        for idx, item in enumerate(raw_list)
        if item.get("movieCd") and item.get("movieNm")
    ]

    return ok(
        {
            "requested_date": requested_date.isoformat(),
            "queried_date": queried_date.isoformat(),
            "is_estimated": is_estimated,
            "estimate_notice": estimate_notice,
            "movies": movies,
        }
    )


def get_movie_detail(movie_cd: str) -> dict:
    if not movie_cd or not str(movie_cd).strip():
        return fail("BAD_ARGUMENT", "movie_cd는 필수 입력값입니다.")

    key = os.getenv("KOBIS_API_KEY", "").strip()
    if not key:
        return fail("INVALID_KEY", "KOBIS_API_KEY가 설정되지 않았습니다.")

    url = "http://www.kobis.or.kr/kobisopenapi/webservice/rest/movie/searchMovieInfo.json"
    try:
        res = requests.get(
            url,
            params={"key": key, "movieCd": str(movie_cd).strip()},
            timeout=10,
        )
        res.raise_for_status()
        body = res.json()
    except requests.RequestException:
        return fail("UPSTREAM_ERROR", "KOBIS 영화 상세정보 API 호출에 실패했습니다.")

    if "faultInfo" in body:
        return fail("INVALID_KEY", "KOBIS API 키가 유효하지 않거나 호출 한도를 초과했습니다.")

    movie_info = body.get("movieInfoResult", {}).get("movieInfo")
    if not movie_info or not movie_info.get("movieCd"):
        return fail("NOT_FOUND", f"영화 코드 '{movie_cd}'에 해당하는 상세정보를 찾을 수 없습니다.")

    raw_runtime = str(movie_info.get("showTm") or "").strip()
    if not raw_runtime.isdigit() or int(raw_runtime) <= 0:
        return fail(
            "NO_RUNTIME",
            f"영화 '{movie_info.get('movieNm', movie_cd)}'의 러닝타임 정보가 제공되지 않았습니다.",
        )

    audits = movie_info.get("audits") or []
    watch_grade = audits[0].get("watchGradeNm") if audits else None
    genres = [g.get("genreNm") for g in (movie_info.get("genres") or []) if g.get("genreNm")]
    directors = [d.get("peopleNm") for d in (movie_info.get("directors") or []) if d.get("peopleNm")]

    return ok(
        {
            "movie_cd": movie_info.get("movieCd"),
            "movie_nm": movie_info.get("movieNm"),
            "show_tm": int(raw_runtime),
            "watch_grade_nm": watch_grade,
            "genres": genres,
            "open_dt": movie_info.get("openDt") or None,
            "directors": directors,
        }
    )


def search_theaters(region: str, limit: int = 5) -> dict:
    if not region or not str(region).strip():
        return fail("BAD_ARGUMENT", "region(지역명)은 필수 입력값입니다.")

    key = os.getenv("KAKAO_REST_API_KEY", "").strip()
    if not key:
        return fail("INVALID_KEY", "KAKAO_REST_API_KEY가 설정되지 않았습니다.")

    query_text = region.strip()
    if "영화관" not in query_text and "극장" not in query_text:
        query_text = f"{query_text} 영화관"

    url = "https://dapi.kakao.com/v2/local/search/keyword.json"
    try:
        res = requests.get(
            url,
            headers={"Authorization": f"KakaoAK {key}"},
            params={"query": query_text, "size": max(1, min(int(limit), 10))},
            timeout=10,
        )
        if res.status_code in (401, 403):
            return fail("INVALID_KEY", "KAKAO_REST_API_KEY 인증에 실패했습니다.")
        res.raise_for_status()
        body = res.json()
    except requests.RequestException:
        return fail("UPSTREAM_ERROR", "카카오 로컬 영화관 검색 API 호출에 실패했습니다.")

    docs = body.get("documents", [])
    if not docs:
        return fail("NO_DATA", f"'{region}' 주변에서 영화관 검색 결과를 찾지 못했습니다.")

    theaters = [
        {
            "name": d.get("place_name"),
            "address": d.get("road_address_name") or d.get("address_name"),
            "url": d.get("place_url"),
            "phone": d.get("phone") or None,
        }
        for d in docs
        if d.get("place_name")
    ]

    return ok({"region": region.strip(), "theaters": theaters})


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in [
        Tool(
            name="search_boxoffice",
            tool_type="external_api",
            description=(
                "관람 예정일(YYYY-MM-DD)의 일별 박스오피스 순위와 후보 영화 목록(movie_cd, movie_nm)을 "
                "확보할 때 호출한다. 날짜가 없거나 미래 날짜이면 가장 최근 확정 집계일 기준으로 조회한다."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "target_date": {"type": "string", "description": "조회 기준 날짜 (YYYY-MM-DD, 생략 가능)"}
                },
                "required": [],
            },
            output_schema={
                "requested_date": "str",
                "queried_date": "str",
                "is_estimated": "bool",
                "estimate_notice": "str | None",
                "movies": [{"rank": "int", "movie_cd": "str", "movie_nm": "str"}],
            },
            func=search_boxoffice,
        ),
        Tool(
            name="get_movie_detail",
            tool_type="external_api",
            description=(
                "영화 코드(movie_cd)로 러닝타임(분), 관람등급, 장르 등 시간 제약 판단에 필요한 "
                "상세 속성을 확인할 때 호출한다."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "movie_cd": {"type": "string", "description": "search_boxoffice에서 얻은 영화 고유 코드"}
                },
                "required": ["movie_cd"],
            },
            output_schema={
                "movie_cd": "str",
                "movie_nm": "str",
                "show_tm": "int",
                "watch_grade_nm": "str | None",
                "genres": ["str"],
            },
            func=get_movie_detail,
        ),
        Tool(
            name="search_theaters",
            tool_type="external_api",
            description=(
                "사용자가 선호하는 지역(예: 강남, 홍대, 잠실) 주변의 영화관 이름, 주소, 지도 링크 등 "
                "보조 위치 정보를 검색할 때 호출한다."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "region": {"type": "string", "description": "검색할 지역명 (예: 강남, 홍대입구)"},
                    "limit": {"type": "integer", "description": "반환할 최대 영화관 수 (기본값 5)"},
                },
                "required": ["region"],
            },
            output_schema={
                "region": "str",
                "theaters": [{"name": "str", "address": "str", "url": "str"}],
            },
            func=search_theaters,
        ),
    ]
}


def catalog() -> list[dict]:
    """Agent에게 전달하는 Tool 명세 요약 (이름 · 구분 · 설명 · 입출력 스키마)."""
    return [
        {
            "name": t.name,
            "tool_type": t.tool_type,
            "description": t.description,
            "parameters": t.parameters,
            "output_schema": t.output_schema,
        }
        for t in TOOLS.values()
    ]

if __name__ == "__main__":
    print("=== 1. 등록된 Tool 명세 목록 (F3001) ===")
    for item in catalog():
        print(f"- [{item['tool_type']}] {item['name']}: {item['description']}")

    print("\n=== 2. 개별 Tool 정상 / 실패 동작 확인 (4.1 검증) ===")
    # (1) 박스오피스: 기본 날짜 조회 & 잘못된 날짜 실패 처리
    bo_res = TOOLS["search_boxoffice"].run()
    print("[search_boxoffice 기본날짜]", bo_res["ok"], bo_res.get("data", bo_res.get("error")))

    bad_date = TOOLS["search_boxoffice"].run(target_date="내일")
    print("[search_boxoffice 잘못된날짜]", bad_date)

    # (2) 영화 상세정보: 앞선 Tool 결과(movie_cd) 연동 & 없는 코드 실패 처리
    if bo_res["ok"] and bo_res["data"]["movies"]:
        first_cd = bo_res["data"]["movies"][0]["movie_cd"]
        dt_res = TOOLS["get_movie_detail"].run(movie_cd=first_cd)
        print("[get_movie_detail 정상연동]", dt_res["ok"], dt_res.get("data", dt_res.get("error")))

    bad_cd = TOOLS["get_movie_detail"].run(movie_cd="99999999")
    print("[get_movie_detail 없는코드]", bad_cd)

    # (3) 주변 영화관 검색: 정상 조회 & 결과 없음 실패 처리
    th_res = TOOLS["search_theaters"].run(region="강남")
    print("[search_theaters 정상]", th_res["ok"], th_res.get("data", th_res.get("error")))

    no_th = TOOLS["search_theaters"].run(region="존재하지않는외딴섬지역명xyz123")
    print("[search_theaters 결과없음]", no_th)

    # (4) API 키 누락 시 예외 대신 INVALID_KEY 반환 확인
    saved_key = os.environ.pop("KOBIS_API_KEY", "")
    no_key_res = TOOLS["search_boxoffice"].run()
    os.environ["KOBIS_API_KEY"] = saved_key
    print("[search_boxoffice 키누락]", no_key_res)
