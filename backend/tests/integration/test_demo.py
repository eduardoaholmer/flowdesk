import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import column, func, select, table
from sqlalchemy.ext.asyncio import AsyncSession
from src.core.security import hash_refresh_token
from src.features.auth.models import PasswordResetToken, RefreshToken, Session
from src.features.demo.repository import WORKSPACE_PURGE_STEPS, DemoRepository
from src.features.demo.seed import DemoSandbox, build_sandbox
from src.features.issues.repository import IssueRepository

# Datas no passado distante: nenhum sandbox de verdade no banco de teste expira antes
# disso, então `claim_expired` só enxerga o que o próprio teste criou.
EPOCH = datetime(2000, 1, 1, tzinfo=UTC)


@pytest.fixture
def demo_repo(db_session: AsyncSession) -> DemoRepository:
    return DemoRepository(db_session)


def _sandbox(expires_at: datetime) -> DemoSandbox:
    return build_sandbox(
        now=expires_at - timedelta(hours=24), token=uuid.uuid4().hex[:8], expires_at=expires_at
    )


async def _count(
    session: AsyncSession, table_name: str, column_name: str, ids: list[uuid.UUID]
) -> int:
    target = table(table_name, column(column_name))
    stmt = select(func.count()).select_from(target).where(target.c[column_name].in_(ids))
    return await session.scalar(stmt) or 0


async def test_insert_sandbox_persists_the_whole_graph(
    db_session: AsyncSession, demo_repo: DemoRepository
) -> None:
    sandbox = _sandbox(EPOCH + timedelta(days=1))

    await demo_repo.insert_sandbox(sandbox)

    workspace_id = sandbox.workspace.id
    issue_repo = IssueRepository(db_session)
    assert await issue_repo.count_by_workspace(workspace_id) == len(sandbox.issues)
    assert await issue_repo.next_number(workspace_id) == len(sandbox.issues) + 1
    for table_name, expected in (
        ("workspace_members", len(sandbox.members)),
        ("workflow_states", len(sandbox.workflow_states)),
        ("labels", len(sandbox.labels)),
        ("projects", len(sandbox.projects)),
        ("comments", len(sandbox.comments)),
        ("activity_logs", len(sandbox.activity_logs)),
        ("notifications", len(sandbox.notifications)),
    ):
        assert await _count(db_session, table_name, "workspace_id", [workspace_id]) == expected


async def test_count_active_ignores_expired_sandboxes(
    db_session: AsyncSession, demo_repo: DemoRepository
) -> None:
    now = EPOCH + timedelta(days=2)
    before = await demo_repo.count_active(now)

    await demo_repo.insert_sandbox(_sandbox(now - timedelta(minutes=1)))
    await demo_repo.insert_sandbox(_sandbox(now + timedelta(minutes=1)))

    assert await demo_repo.count_active(now) == before + 1


async def test_claim_expired_returns_oldest_first_up_to_the_limit(
    demo_repo: DemoRepository,
) -> None:
    oldest = _sandbox(EPOCH)
    older = _sandbox(EPOCH + timedelta(hours=1))
    active = _sandbox(EPOCH + timedelta(days=3))
    for sandbox in (older, active, oldest):
        await demo_repo.insert_sandbox(sandbox)

    claimed = await demo_repo.claim_expired(EPOCH + timedelta(days=1), limit=10)
    claimed_one = await demo_repo.claim_expired(EPOCH + timedelta(days=1), limit=1)

    assert claimed == [oldest.workspace.id, older.workspace.id]
    assert claimed_one == [oldest.workspace.id]


async def test_purge_removes_every_row_of_the_sandbox_and_its_users(
    db_session: AsyncSession, demo_repo: DemoRepository
) -> None:
    doomed = _sandbox(EPOCH)
    survivor = _sandbox(EPOCH + timedelta(days=3))
    await demo_repo.insert_sandbox(doomed)
    await demo_repo.insert_sandbox(survivor)
    # O que o visitante acumula fora do grafo do seed: sessão, refresh tokens rotacionados
    # (auto-referência `replaced_by_id`) e um pedido de redefinição de senha.
    session = Session(user_id=doomed.visitor.id, user_agent="pytest")
    db_session.add(session)
    await db_session.flush()
    rotated = RefreshToken(
        session_id=session.id,
        token_hash=hash_refresh_token(uuid.uuid4().hex),
        expires_at=EPOCH + timedelta(days=30),
    )
    db_session.add(rotated)
    await db_session.flush()
    current = RefreshToken(
        session_id=session.id,
        token_hash=hash_refresh_token(uuid.uuid4().hex),
        expires_at=EPOCH + timedelta(days=30),
    )
    db_session.add(current)
    await db_session.flush()
    rotated.replaced_by_id = current.id
    db_session.add(
        PasswordResetToken(
            user_id=doomed.visitor.id,
            token_hash=hash_refresh_token(uuid.uuid4().hex),
            expires_at=EPOCH + timedelta(hours=1),
        )
    )
    await db_session.flush()
    # Membro removido pelo visitante continua ligado ao sandbox por soft delete.
    doomed.members[-1].deleted_at = EPOCH
    await db_session.flush()

    await demo_repo.purge([doomed.workspace.id])

    for table_name, column_name, via in WORKSPACE_PURGE_STEPS:
        if via is None:
            assert await _count(db_session, table_name, column_name, [doomed.workspace.id]) == 0
    doomed_users = [user.id for user in doomed.users]
    assert await _count(db_session, "users", "id", doomed_users) == 0
    assert await _count(db_session, "sessions", "user_id", doomed_users) == 0
    assert await _count(db_session, "refresh_tokens", "session_id", [session.id]) == 0
    assert await _count(db_session, "password_reset_tokens", "user_id", doomed_users) == 0
    assert await _count(db_session, "issues", "workspace_id", [survivor.workspace.id]) == len(
        survivor.issues
    )
    assert await _count(db_session, "users", "id", [u.id for u in survivor.users]) == len(
        survivor.users
    )


async def test_purge_with_no_ids_is_a_no_op(demo_repo: DemoRepository) -> None:
    await demo_repo.purge([])
