"""메인 Agent 실행 이벤트 발행·구독 버스 (F3012).

발행자는 구독자(로깅 서브 Agent)의 존재나 실패 여부에 의존하지 않는다.
"""
from datetime import datetime
from typing import Any, Callable


class EventBus:
    def __init__(self) -> None:
        self._subscribers: list[Callable[[dict[str, Any]], None]] = []

    def subscribe(self, handler: Callable[[dict[str, Any]], None]) -> None:
        if handler not in self._subscribers:
            self._subscribers.append(handler)

    def unsubscribe(self, handler: Callable[[dict[str, Any]], None]) -> None:
        if handler in self._subscribers:
            self._subscribers.remove(handler)

    def publish(
        self,
        session_id: str,
        event_type: str,
        step: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        event = {
            "session_id": session_id,
            "event_type": event_type,
            "step": step,
            "payload": payload or {},
            "created_at": datetime.now().isoformat(timespec="milliseconds"),
        }
        for handler in list(self._subscribers):
            try:
                handler(event)
            except Exception:
                # F3013: 로깅 저장에 실패하더라도 메인 Agent 실행은 중단되지 않는다.
                pass
        return event


event_bus = EventBus()