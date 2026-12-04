# Movie Planner — Agent 기반 영화 관람 플래너 서비스

사용자 요청에서 날짜·희망 시작 시각·종료 제약 시각·선호 지역을 추출하고, 외부 API Tool을 조합해 상영 가능 영화를 역산·추천하는 **LangGraph 기반 도메인 플래너 서비스**입니다.  
제약 조건을 충족하는 후보가 없으면 기존 Tool 호출 결과를 재사용하며 대안을 자동 재탐색(최대 3회)하고, 메인 Agent와 분리된 **로깅 서브 Agent**가 실행 과정을 이벤트로 구독해 세션 단위로 기록합니다.

---

## 1. 프로젝트 디렉토리 및 모듈 분리 구조 (`NF3006`)

프론트엔드(`index.html`)와 백엔드(`app/`)를 분리하고, 백엔드 내부에서도 **API 라우터 · 메인 Agent · Tool · 이벤트 버스 · 로깅 서브 Agent · 저장소**를 독립된 모듈로 분리했습니다.

```text
movie_planner/
├── .env.example              # 환경변수 및 API 키 설정 템플릿 (.env는 Git 제외)
├── .gitignore                # .env, *.db, 가상환경 커밋 방지
├── requirements.txt          # 필수 Python 라이브러리 명세
├── README.md                 # 프로젝트 개요, 실행 방법, API 출처 및 산출물 안내
├── index.html                # 프론트엔드 화면 (대화·실행과정 추적 / 관람계획 CRUD / 로그조회)
├── app/
│   ├── main.py               # FastAPI 앱 진입점, 라우터 등록 및 로깅 서브 Agent 연결
│   ├── schemas.py            # Pydantic 요청/응답 모델 (계획·겹침경고·대화·실행로그)
│   ├── store.py              # SQLite 영구 저장소(계획·실행로그) 및 세션 대화 메모리
│   ├── tools.py              # 외부 API Tool 3종 정의 및 레지스트리 (F3001~F3004)
│   ├── events.py             # 실행 이벤트 발행·구독 버스 (Pub/Sub, F3012)
│   ├── logging_agent.py      # LLM 미사용 로깅 서브 Agent (F3013)
│   ├── agent.py              # LangGraph 메인 Agent 실행 흐름 및 재계획 루프 (F3005~F3011)
│   └── api/
│       ├── chat.py           # 대화 요청(/api/chat), Tool/그래프 조회 API
│       ├── plans.py          # 관람 계획 CRUD API (/api/plans, F3015~F3016)
│       └── logs.py           # 실행 로그 목록/상세 조회 및 삭제 API (/api/logs, F3014)
└── docs/                     # 최종 제출 산출물 및 증빙 자료 폴더
    ├── 01_요구사항정의서.md
    ├── 02_Agent설계문서.md
    ├── 03_Tool정의서.md
    ├── 04_API명세서.md
    ├── 05_검증결과.md
    ├── 06_셀프체크리스트.md
    ├── samples/
    │   ├── sample_normal_log.json
    │   └── sample_replan_log.json
    └── screenshots/
```

---

## 2. API 키 발급 및 환경 설정 절차 (`NF3001`)

### 2.1 외부 API 키 발급 요약
1. **LLM API (`GMS_API_KEY` 또는 `OPENAI_API_KEY`)**
   * [SSAFY GMS](https://gms.ssafy.io/web/) 또는 OpenAI 플랫폼에서 API 키를 발급받습니다.
   * SSAFY GMS Anthropic 프록시 사용 시 `OPENAI_BASE_URL=https://gms.ssafy.io/gmsapi/api.anthropic.com/v1`, `OPENAI_MODEL=claude-haiku-5-5`로 설정합니다.
2. **영화진흥위원회 KOBIS 오픈 API (`KOBIS_API_KEY`)**
   * [KOBIS 오픈API](https://www.kobis.or.kr/kobisopenapi/homepg/main/main.do) 회원가입 후 **[키 발급/관리] → [키 발급받기]**에서 단일 인증키를 발급받습니다.
3. **카카오 로컬 REST API (`KAKAO_REST_API_KEY`)**
   * [Kakao Developers](https://developers.kakao.com) 로그인 후 **[내 애플리케이션] → [애플리케이션 추가하기]**에서 **`REST API 키`**를 복사하고, **[카카오맵] 사용 설정을 `ON`**으로 활성화합니다.

### 2.2 설치 및 실행 방법

```bash
# 1. 가상환경 생성 및 활성화
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# 2. 필수 패키지 설치
pip install -r requirements.txt

# 3. 환경변수 파일 생성 후 발급받은 API 키 입력
cp .env.example .env             # Windows CMD: copy .env.example .env
```

`.env` 파일 예시:

```env
GMS_API_KEY=your_gms_or_openai_api_key
OPENAI_BASE_URL=[https://gms.ssafy.io/gmsapi/api.anthropic.com/v1](https://gms.ssafy.io/gmsapi/api.anthropic.com/v1)
OPENAI_MODEL=claude-haiku-5-5

KOBIS_API_KEY=your_kobis_api_key
KAKAO_REST_API_KEY=your_kakao_rest_api_key

MAX_REPLAN_COUNT=3
AD_BUFFER_MINUTES=15
```

```bash
# 4. 외부 API Tool 3종 단독 동작 검증 (F3001~F3004)
python -m app.tools

# 5. FastAPI 백엔드 서버 실행
uvicorn app.main:app --reload
```

* **프론트엔드 웹 화면**: `http://localhost:8000`
* **Swagger API 명세서**: `http://localhost:8000/docs`

---

## 3. 사용한 외부 API 출처 및 이용 조건 (`NF3007`)

| 구분 | 제공 기관 / 출처 | 활용 엔드포인트 | 호출 한도 | 이용 약관 및 준수 사항 |
| :--- | :--- | :--- | :--- | :--- |
| **일별 박스오피스 API** | 영화진흥위원회 (KOBIS)<br>https://www.kobis.or.kr/kobisopenapi | `/boxoffice/searchDailyBoxOfficeList.json` | 일일 **3,000회** | 응답 데이터 출처(영화진흥위원회) 명시, 미래 날짜 미제공으로 최근 확정 집계일 추정 사실 고지 |
| **영화 상세정보 API** | 영화진흥위원회 (KOBIS)<br>https://www.kobis.or.kr/kobisopenapi | `/movie/searchMovieInfo.json` | 일일 **3,000회**<br>(키 단위 합산) | 러닝타임(`showTm`) 누락 시 임의 값으로 보정하지 않고 `NO_RUNTIME`으로 제외 처리 |
| **로컬 키워드 검색 API** | 카카오 (Kakao Developers)<br>https://developers.kakao.com | `/v2/local/search/keyword.json` | 일일 **100,000건**<br>(월 3,000,000건) | 카카오 로컬 API 이용약관 준수, 상영 시간표 미제공에 따라 위치 보조 정보로만 활용 |

---

## 4. 구현 기능 명세

### 4.1 필수 기능 (`F3001` ~ `F3019`)

| 분류 | 번호 | 기능명 | 구현 내용 요약 |
| :--- | :---: | :--- | :--- |
| **Tool** | `F3001` | Tool 명세 정의 및 등록 | `external_api` / `local_server_api` 구분, 입출력 스키마 등록, `ok`/`fail` 표준 응답 및 실패 코드(`BAD_ARGUMENT`, `INVALID_KEY`, `NOT_FOUND`, `NO_DATA`, `NO_RUNTIME`, `UPSTREAM_ERROR`) 격리 |
| **Tool** | `F3002` | 후보 조회 Tool | `search_boxoffice`: 기준일 미입력 시 전일 확정 집계일 적용, 미래 날짜 요청 시 추정 안내(`is_estimated`) 반환 |
| **Tool** | `F3003` | 상세정보 조회 Tool | `get_movie_detail`: `movie_cd`로 러닝타임·관람등급·장르 조회, 러닝타임 누락 시 `NO_RUNTIME` 반환 |
| **Tool** | `F3004` | 보조 정보 검색 Tool | `search_theaters`: 선호 지역 주변 영화관 이름·도로명 주소·카카오맵 링크 반환, 결과 부재 시 `NO_DATA` 반환 |
| **Agent** | `F3005` | 사용자 요청 분석 | 기준(날짜·희망 시각), 선호(지역·장르), 제약(종료 시각) 추출. 미지정 조건은 `null` 유지, 시작 시각 누락 시 되묻기 수행 |
| **Agent** | `F3006` | 작업 계획 수립 | 요청 의도에 따라 필요한 Tool 호출 순서(`tool_plan`) 구성, 인사·사용법(`smalltalk`) 요청 시 Tool 계획 생략 |
| **Agent** | `F3007` | Tool 호출 및 결과 통합 | 앞선 `search_boxoffice`의 `movie_cd`를 `get_movie_detail`에 전달, 개별 영화 조회 실패 시 사유 기록 후 계속 진행 |
| **Agent** | `F3008` | 제약 적합성 판단 | 필요 시간(`러닝타임 + 여유 15분`) 계산, 상영 시간표를 지어내지 않고 **늦어도 시작해야 할 시각(`종료 제약 - 필요 시간`)** 역산 제시 |
| **Agent** | `F3009` | 재계획 및 캐시 재사용 | 적합 후보 0건일 때 다음 박스오피스 순위 구간으로 계획 재구성(`MAX_REPLAN_COUNT=3`), 이미 조회한 Tool 결과 캐시 재사용 |
| **Agent** | `F3010` | 대화 맥락 유지 | 세션별 요약 조건·추천 이력만 `SESSION_MEMORY`에 보관, 후속 변경 요청 시 변경된 조건만 갱신 |
| **Agent** | `F3011` | 최종 응답 생성 | 추천 영화·역산 시작 시각·제외 후보별 제외 사유·주변 영화관 보조 정보를 근거와 함께 제시 |
| **로깅** | `F3012` | 실행 이벤트 발행 | 단계 진입/종료, Tool 요청/응답·소요 시간(`duration_ms`), LLM 의도 판단 근거를 구독자 비의존 `EventBus`로 발행 |
| **로깅** | `F3013` | 실행 로그 저장 | `LoggingSubAgent`가 LLM 호출 없이 원시 이벤트를 세션 단위로 SQLite에 저장 (저장 실패 시에도 메인 대화 정상 동작) |
| **로깅** | `F3014` | 실행 로그 조회 및 삭제 | `/api/logs`에서 세션 목록·순서별 상세 조회·삭제 제공 (**수정 API 미제공으로 기록 무결성 보장**) |
| **계획** | `F3015` | 계획 저장 및 조회 | `/api/plans`에 관람 계획 및 생성 일시 저장, **같은 날짜 시간 겹침 시 저장은 허용하되 `overlap_warnings`로 즉시 알림** |
| **계획** | `F3016` | 계획 수정 및 삭제 | 관람 계획 날짜·시각·영화관 수정(`PUT`) 및 삭제(`DELETE`) 후 화면 목록 즉시 반영 |
| **UI/API** | `F3017`~`F3019` | 백엔드/프론트엔드 및 상태 표시 | 경로 분리 API 제공, 실행 단계·Tool 이력·재계획 배지 강조·로딩 표시·API 키/Tool 실패 안내 구현 |

---

## 5. 대표 검증 시나리오 및 실행 로그 샘플 요약

| 시나리오 유형 | 대표 입력 예시 | 기대 및 실제 동작 검증 결과 |
| :--- | :--- | :--- |
| **1. 한 번에 충족** | `"이번 주 토요일 오후 3시 이후 강남에서 영화 보고 7시 전에 끝내고 싶어"` | 조건 추출 후 1회차 탐색에서 적합 영화 추천, 역산 마지노선 시각 및 강남 영화관 링크 출력 |
| **2. 재계획 발생** | `"이번 주 토요일 오후 3시 이후 강남에서 영화 보고 4시 40분 전에 끝내고 싶어"` | 상위권 장편 영화 제외 후 `[재계획]` 실행, 기존 박스오피스·영화관 캐시(`0ms`) 재사용 후 대안 탐색 |
| **3. 재계획 상한 도달** | `"이번 주 토요일 오후 3시 이후 강남에서 영화 보고 4시 전에 끝내고 싶어"` | 가용 시간(60분) 부족으로 재계획 상한 **3회** 도달 후 무한 반복 없이 종료 및 조건 조정 안내 |
| **4. Tool 부분 실패** | `KAKAO_REST_API_KEY` 비움 상태로 추천 요청 | `search_theaters`만 `INVALID_KEY` 실패 기록 후 중단 없이 영화 추천 완료 (`NF3003`) |
| **5. Tool 불필요 요청** | `"안녕, 이 서비스는 어떻게 사용해?"` | `plan` 단계에서 외부 Tool 호출 생략(`0회`) 후 사용법 안내 응답 |

---

## 6. 제출 산출물 및 증빙 체크리스트

* [x] **요구사항 정의서** (`docs/01_요구사항정의서.md`): 도메인 선정 근거, 필수/심화 요구사항 표, 기획 검증 결과
* [x] **Agent 설계 문서** (`docs/02_Agent설계문서.md`): 5단계 LangGraph 입출력, 재계획 조건/상한, 로깅 서브 Agent 이벤트 흐름, Memory 갱신 규칙
* [x] **Tool 정의서** (`docs/03_Tool정의서.md`): 외부 API Tool 3종 입출력 스키마, 실패 코드 규약, 확장 방법
* [x] **API 명세서** (`docs/04_API명세서.md` 및 `/docs` Swagger 캡처): `/api/chat`, `/api/plans`, `/api/logs` 요청·응답 스키마
* [x] **검증 결과 및 실행 로그 샘플** (`docs/05_검증결과.md`, `docs/samples/`, `docs/screenshots/`): 대표 요청 5종 검증 기록, 정상/재계획 JSON 로그 샘플, 항목별 증빙 스크린샷
* [x] **셀프 체크리스트** (`docs/06_셀프체크리스트.md`): 필수 기능(`F3001`~`F3019`), 심화 기능, 비기능 요구사항(`NF3001`~`NF3007`) 점검 결과
* [x] **구현 소스코드 및 `README.md`**: 백엔드·프론트엔드·Tool 분리 코드 및 실행 가이드