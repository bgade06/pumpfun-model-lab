"""Provider health counters published through durable ingestion heartbeats."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Optional


@dataclass
class FeedHealth:
    connected: bool = False
    started_at: Optional[datetime] = None
    connected_at: Optional[datetime] = None
    last_event_at: Optional[datetime] = None
    last_error_at: Optional[datetime] = None
    last_error: Optional[str] = None
    events_received: int = 0
    events_stored: int = 0
    events_rejected: int = 0
    reconnects: int = 0
    bytes_received: int = 0
    watched_tokens: int = 0

    def mark_started(self) -> None:
        self.started_at = datetime.now(timezone.utc)

    def mark_connected(self) -> None:
        self.connected = True
        self.connected_at = datetime.now(timezone.utc)
        self.last_error = None

    def mark_disconnected(self, error: Optional[Exception] = None) -> None:
        self.connected = False
        if error:
            self.last_error_at = datetime.now(timezone.utc)
            self.last_error = f"{type(error).__name__}: {error}"

    def record_received(self) -> None:
        self.events_received += 1
        self.last_event_at = datetime.now(timezone.utc)

    def snapshot(self) -> dict[str, object]:
        return asdict(self)
