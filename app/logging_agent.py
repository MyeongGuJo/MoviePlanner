"""로깅 서브 Agent (F3013).

이벤트를 구독하여 세션 단위로 원시 실행 로그를 저장한다.
수집과 저장에는 LLM을 일절 호출하지 않는다.
"""
from typing import Any

from .events import EventBus
from .store import append_execution_log


class LoggingSubAgent:
    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        self._attached = False

    def start(self) -> None:
        if not self._attached:
            self.bus.subscribe(self.on_event)
            self._attached = True

    def stop(self) -> None:
        if self._attached:
            self.bus.unsubscribe(self.on_event)
            self._attached = False

    def on_event(self, event: dict[str, Any]) -> None:
        append_execution_log(
            session_id=event["session_id"],
            event_type=event["event_type"],
            step=event["step"],
            payload=event["payload"],
            created_at=event["created_at"],
        )