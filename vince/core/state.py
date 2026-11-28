"""Çekirdek durum makinesi."""
from __future__ import annotations

from enum import Enum

from vince.config import get_logger

logger = get_logger(__name__)


class AssistantState(str, Enum):
    SLEEPING = "SLEEPING"
    AWAKE = "AWAKE"
    SPEAKING = "SPEAKING"
    ALARM = "ALARM"


class StateMachine:
    def __init__(self) -> None:
        self.state = AssistantState.SLEEPING

    def set(self, new_state: AssistantState) -> None:
        if self.state != new_state:
            logger.debug("Durum: %s -> %s", self.state.value, new_state.value)
            self.state = new_state


state_machine = StateMachine()
