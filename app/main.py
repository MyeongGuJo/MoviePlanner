"""FastAPI 애플리케이션 진입점 (F3012, F3013, F3017).

실행:
    uvicorn app.main:app --reload
"""
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .api import chat, logs, plans
from .events import event_bus
from .logging_agent import LoggingSubAgent

app = FastAPI(title="Movie Planner API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# 로깅 서브 Agent를 이벤트 버스에 구독 연결 (메인 Agent와 분리, F3013)
logging_agent = LoggingSubAgent(event_bus)
logging_agent.start()

app.include_router(chat.router)
app.include_router(plans.router)
app.include_router(logs.router)

INDEX_FILE = Path(__file__).resolve().parent.parent / "index.html"


@app.get("/", include_in_schema=False)
def serve_frontend():
    if INDEX_FILE.exists():
        return FileResponse(INDEX_FILE)
    return {"message": "Movie Planner API is running. Visit /docs for API documentation."}