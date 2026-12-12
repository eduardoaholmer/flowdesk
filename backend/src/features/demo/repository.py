import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from sqlalchemy import Delete, column, delete, func, select, table
from sqlalchemy.ext.asyncio import AsyncSession

from src.features.auth.models import User
from src.features.demo.seed import DemoSandbox
from src.features.workspaces.models import Workspace, WorkspaceMember

# Ordem da purga física de um sandbox expirado (ADR-078, Decisão 6): filhos antes dos
# pais, porque toda FK do schema é `RESTRICT`. Cada passo é `(tabela, coluna filtrada,
# via)`; com `via = (tabela-pai, coluna)`, a coluna filtrada aponta para o `id` da
# tabela-pai, e é a tabela-pai que está escopada ao workspace (ou ao usuário).
# Auto-referências (`issues.parent_id`, `refresh_tokens.replaced_by_id`) saem num
# único DELETE: o Postgres confere FK no fim do statement.
#
# Lista explícita, não derivada do metadata em tempo de execução: a purga apaga dado
# de verdade, então cada tabela entra aqui por decisão de quem a criou.
# `tests/unit/features/demo/test_purge_plan.py` falha se uma tabela nova que aponta
# para workspaces/usuários ficar de fora ou vier depois de uma tabela que ela referencia.
_PurgeStep = tuple[str, str, tuple[str, str] | None]

WORKSPACE_PURGE_STEPS: tuple[_PurgeStep, ...] = (
    ("comment_mentions", "comment_id", ("comments", "workspace_id")),
    ("attachments", "workspace_id", None),
    ("issue_github_links", "workspace_id", None),
    ("activity_logs", "workspace_id", None),
    ("comments", "workspace_id", None),
    ("issue_labels", "issue_id", ("issues", "workspace_id")),
    ("issues", "workspace_id", None),
    ("github_status_automations", "workspace_id", None),
    ("github_webhook_deliveries", "workspace_id", None),
    ("github_installations", "workspace_id", None),
    ("label_activity_logs", "workspace_id", None),
    ("labels", "workspace_id", None),
    ("project_activity_logs", "workspace_id", None),
    ("project_members", "workspace_id", None),
    ("projects", "workspace_id", None),
    ("workflow_states", "workspace_id", None),
    ("team_members", "team_id", ("teams", "workspace_id")),
    ("team_issue_counters", "team_id", ("teams", "workspace_id")),
    ("teams", "workspace_id", None),
    ("workspace_issue_counters", "workspace_id", None),
    ("permission_overrides", "workspace_id", None),
    ("invitations", "workspace_id", None),
    ("notifications", "workspace_id", None),
    ("workspace_activity_logs", "workspace_id", None),
    ("workspace_members", "workspace_id", None),
    ("workspaces", "id", None),
)

# Depois dos workspaces: o que sobra de um usuário demo fora do sandbox é só o que
# não tem `workspace_id` (sessão, tokens). Usuário demo não entra em outro workspace
# (`require_full_account`), então nenhuma outra linha aponta para ele.
USER_PURGE_STEPS: tuple[_PurgeStep, ...] = (
    ("refresh_tokens", "session_id", ("sessions", "user_id")),
    ("sessions", "user_id", None),
    ("password_reset_tokens", "user_id", None),
    ("oauth_identities", "user_id", None),
    ("users", "id", None),
)


class DemoRepositoryProtocol(Protocol):
    async def insert_sandbox(self, sandbox: DemoSandbox) -> None: ...
    async def count_active(self, now: datetime) -> int: ...
    async def claim_expired(self, now: datetime, *, limit: int) -> list[uuid.UUID]: ...
    async def purge(self, workspace_ids: Sequence[uuid.UUID]) -> None: ...


class DemoRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def insert_sandbox(self, sandbox: DemoSandbox) -> None:
        """Em etapas, cada uma com seu flush: o unit of work do SQLAlchemy só ordena
        INSERTs entre tabelas ligadas por `relationship()`, e boa parte destas FKs
        não tem uma. Sub-issues vêm numa etapa própria, depois das issues-pai."""
        stages: list[Sequence[object]] = [
            sandbox.users,
            [sandbox.workspace],
            [
                *sandbox.members,
                *sandbox.workflow_states,
                *sandbox.labels,
                *sandbox.projects,
                *sandbox.workspace_activity_logs,
                *([sandbox.issue_counter] if sandbox.issue_counter is not None else []),
            ],
            [
                *sandbox.project_members,
                *sandbox.project_activity_logs,
                *sandbox.label_activity_logs,
                *(issue for issue in sandbox.issues if issue.parent_id is None),
            ],
            [issue for issue in sandbox.issues if issue.parent_id is not None],
            [
                *sandbox.issue_labels,
                *sandbox.comments,
                *sandbox.activity_logs,
                *sandbox.notifications,
            ],
            sandbox.comment_mentions,
        ]
        for stage in stages:
            self._session.add_all(stage)
            await self._session.flush()

    async def count_active(self, now: datetime) -> int:
        stmt = (
            select(func.count())
            .select_from(Workspace)
            .where(Workspace.demo_expires_at.is_not(None), Workspace.demo_expires_at > now)
        )
        count: int = await self._session.scalar(stmt) or 0
        return count

    async def claim_expired(self, now: datetime, *, limit: int) -> list[uuid.UUID]:
        """`SKIP LOCKED`: duas criações simultâneas nunca disputam o mesmo sandbox
        expirado; cada uma purga um lote diferente (ou nenhum)."""
        stmt = (
            select(Workspace.id)
            .where(Workspace.demo_expires_at.is_not(None), Workspace.demo_expires_at <= now)
            .order_by(Workspace.demo_expires_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list(await self._session.scalars(stmt))

    async def purge(self, workspace_ids: Sequence[uuid.UUID]) -> None:
        if not workspace_ids:
            return
        # Coletados antes de apagar `workspace_members`, que é o que liga o usuário ao
        # sandbox. Inclui membros já removidos (soft delete) pelo visitante.
        user_ids = list(
            await self._session.scalars(
                select(User.id)
                .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                .where(
                    WorkspaceMember.workspace_id.in_(workspace_ids),
                    User.demo_expires_at.is_not(None),
                )
                .distinct()
            )
        )
        for step in WORKSPACE_PURGE_STEPS:
            await self._session.execute(_delete_statement(step, workspace_ids))
        if user_ids:
            for step in USER_PURGE_STEPS:
                await self._session.execute(_delete_statement(step, user_ids))


def _delete_statement(step: _PurgeStep, ids: Sequence[uuid.UUID]) -> Delete:
    table_name, column_name, via = step
    target = table(table_name, column(column_name))
    if via is None:
        return delete(target).where(target.c[column_name].in_(ids))
    parent_name, parent_column = via
    parent = table(parent_name, column("id"), column(parent_column))
    parent_ids = select(parent.c.id).where(parent.c[parent_column].in_(ids))
    return delete(target).where(target.c[column_name].in_(parent_ids))
