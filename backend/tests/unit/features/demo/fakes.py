import uuid
from collections.abc import Sequence
from datetime import datetime

from src.features.demo.seed import DemoSandbox


class FakeDemoRepository:
    def __init__(self) -> None:
        self.sandboxes: dict[uuid.UUID, DemoSandbox] = {}
        self.purged: list[uuid.UUID] = []
        self.calls: list[str] = []

    async def insert_sandbox(self, sandbox: DemoSandbox) -> None:
        self.calls.append("insert_sandbox")
        self.sandboxes[sandbox.workspace.id] = sandbox

    async def count_active(self, now: datetime) -> int:
        self.calls.append("count_active")
        return sum(1 for expires_at in self._expirations() if expires_at > now)

    async def claim_expired(self, now: datetime, *, limit: int) -> list[uuid.UUID]:
        self.calls.append("claim_expired")
        expired = sorted(
            (sandbox.workspace.demo_expires_at, workspace_id)
            for workspace_id, sandbox in self.sandboxes.items()
            if sandbox.workspace.demo_expires_at is not None
            and sandbox.workspace.demo_expires_at <= now
        )
        return [workspace_id for _, workspace_id in expired[:limit]]

    async def purge(self, workspace_ids: Sequence[uuid.UUID]) -> None:
        self.calls.append("purge")
        for workspace_id in workspace_ids:
            del self.sandboxes[workspace_id]
            self.purged.append(workspace_id)

    def _expirations(self) -> list[datetime]:
        return [
            sandbox.workspace.demo_expires_at
            for sandbox in self.sandboxes.values()
            if sandbox.workspace.demo_expires_at is not None
        ]
