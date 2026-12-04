"""대화 요청 및 Agent 메타정보 API 라우터 (F3017)."""
from fastapi import APIRouter

from ..agent import AGENT_GRAPH, run_movie_agent
from ..schemas import ChatRequest, ChatResponse
from ..tools import catalog

router = APIRouter(prefix="/api", tags=["chat"])


@router.post("/chat", response_model=ChatResponse)
def chat_with_agent(req: ChatRequest):
    return run_movie_agent(session_id=req.session_id, user_message=req.message)


@router.get("/tools")
def get_registered_tools():
    """등록된 Tool 명세 목록 반환 (검증 4.1)."""
    return {"tools": catalog()}


@router.get("/agent/graph")
def get_agent_graph_structure():
    """LangGraph 노드·엣지 구조 반환 (검증 4.2)."""
    graph_repr = AGENT_GRAPH.get_graph()
    return {
        "nodes": list(graph_repr.nodes.keys()),
        "mermaid": graph_repr.draw_mermaid(),
    }