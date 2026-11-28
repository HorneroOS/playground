"""12-state session lifecycle state machine and validated transition history."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class SessionState(StrEnum):
    """Explicit 12-state lifecycle for HorneroOS Playground VM sessions."""

    REQUESTED = "requested"
    QUEUED = "queued"
    ALLOCATING = "allocating"
    BOOTING = "booting"
    READY = "ready"
    ACTIVE = "active"
    IDLE = "idle"
    RESETTING = "resetting"
    EXPIRED = "expired"
    TERMINATING = "terminating"
    DESTROYED = "destroyed"
    FAILED = "failed"


TERMINAL_STATES: frozenset[SessionState] = frozenset(
    {
        SessionState.EXPIRED,
        SessionState.DESTROYED,
        SessionState.FAILED,
    }
)

ACTIVE_SLOT_STATES: frozenset[SessionState] = frozenset(
    {
        SessionState.ALLOCATING,
        SessionState.BOOTING,
        SessionState.READY,
        SessionState.ACTIVE,
        SessionState.IDLE,
        SessionState.RESETTING,
        SessionState.TERMINATING,
    }
)

ALLOWED_TRANSITIONS: dict[SessionState, frozenset[SessionState]] = {
    SessionState.REQUESTED: frozenset(
        {
            SessionState.QUEUED,
            SessionState.ALLOCATING,
            SessionState.TERMINATING,
            SessionState.FAILED,
        }
    ),
    SessionState.QUEUED: frozenset(
        {
            SessionState.ALLOCATING,
            SessionState.EXPIRED,
            SessionState.TERMINATING,
            SessionState.FAILED,
        }
    ),
    SessionState.ALLOCATING: frozenset(
        {
            SessionState.BOOTING,
            SessionState.TERMINATING,
            SessionState.FAILED,
        }
    ),
    SessionState.BOOTING: frozenset(
        {
            SessionState.READY,
            SessionState.ACTIVE,
            SessionState.EXPIRED,
            SessionState.TERMINATING,
            SessionState.FAILED,
        }
    ),
    SessionState.READY: frozenset(
        {
            SessionState.ACTIVE,
            SessionState.IDLE,
            SessionState.RESETTING,
            SessionState.EXPIRED,
            SessionState.TERMINATING,
            SessionState.FAILED,
        }
    ),
    SessionState.ACTIVE: frozenset(
        {
            SessionState.IDLE,
            SessionState.RESETTING,
            SessionState.EXPIRED,
            SessionState.TERMINATING,
            SessionState.FAILED,
        }
    ),
    SessionState.IDLE: frozenset(
        {
            SessionState.ACTIVE,
            SessionState.RESETTING,
            SessionState.EXPIRED,
            SessionState.TERMINATING,
            SessionState.FAILED,
        }
    ),
    SessionState.RESETTING: frozenset(
        {
            SessionState.READY,
            SessionState.ACTIVE,
            SessionState.EXPIRED,
            SessionState.TERMINATING,
            SessionState.FAILED,
        }
    ),
    SessionState.EXPIRED: frozenset(
        {
            SessionState.TERMINATING,
            SessionState.DESTROYED,
            SessionState.FAILED,
        }
    ),
    SessionState.TERMINATING: frozenset(
        {
            SessionState.DESTROYED,
            SessionState.FAILED,
        }
    ),
    SessionState.DESTROYED: frozenset(),
    SessionState.FAILED: frozenset(
        {
            SessionState.TERMINATING,
            SessionState.DESTROYED,
        }
    ),
}


class InvalidStateTransitionError(ValueError):
    """Raised when attempting an illegal session lifecycle state transition."""

    def __init__(self, current: SessionState, target: SessionState) -> None:
        super().__init__(f"Invalid state transition: {current.value} -> {target.value}")
        self.current = current
        self.target = target


@dataclass(frozen=True, slots=True)
class StateTransition:
    """Immutable timestamped transition entry."""

    from_state: SessionState | None
    to_state: SessionState
    at: float
    monotonic: float
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "from": self.from_state.value if self.from_state is not None else None,
            "to": self.to_state.value,
            "at": round(self.at, 6),
            "monotonic": round(self.monotonic, 6),
            "reason": self.reason,
        }


def validate_transition(current: SessionState, target: SessionState) -> None:
    """Validate that `current -> target` is permitted by `ALLOWED_TRANSITIONS`."""
    allowed = ALLOWED_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise InvalidStateTransitionError(current, target)


class LifecycleTracker:
    """Tracks a session's current state and validated transition history."""

    def __init__(
        self,
        *,
        initial_state: SessionState = SessionState.REQUESTED,
        at: float,
        monotonic: float,
        reason: str = "session requested",
    ) -> None:
        self.state: SessionState = initial_state
        self.history: list[StateTransition] = [
            StateTransition(
                from_state=None,
                to_state=initial_state,
                at=at,
                monotonic=monotonic,
                reason=reason,
            )
        ]

    def transition(
        self,
        target: SessionState,
        *,
        at: float,
        monotonic: float,
        reason: str = "",
    ) -> StateTransition:
        """Transition to `target` after validating against `ALLOWED_TRANSITIONS`."""
        validate_transition(self.state, target)
        entry = StateTransition(
            from_state=self.state,
            to_state=target,
            at=at,
            monotonic=monotonic,
            reason=reason,
        )
        self.state = target
        self.history.append(entry)
        return entry

    def history_dicts(self) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.history]
