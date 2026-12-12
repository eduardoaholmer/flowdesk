import uuid

import pytest
from src.core.authorization import (
    DEMO_RESTRICTED_PERMISSIONS,
    LOCKED_PERMISSIONS,
    OWNERSHIP_OVERRIDE_PERMISSIONS,
    ROLE_PERMISSIONS,
    PermissionService,
    require_full_account,
)
from src.core.exceptions import DemoActionNotAllowedError, PermissionDeniedError
from src.core.permissions import Permission
from src.core.security import CurrentUser
from src.features.workspaces.exceptions import CannotManageOwnerError
from src.features.workspaces.models import WorkspaceMember, WorkspaceRole


def _member(role: WorkspaceRole, *, user_id: uuid.UUID | None = None) -> WorkspaceMember:
    return WorkspaceMember(
        workspace_id=uuid.uuid4(),
        user_id=user_id or uuid.uuid4(),
        role=role,
    )


@pytest.fixture
def permission_service() -> PermissionService:
    return PermissionService()


class TestRolePermissionsMatrix:
    def test_owner_has_every_permission(self) -> None:
        assert ROLE_PERMISSIONS[WorkspaceRole.OWNER] == frozenset(Permission)

    def test_admin_has_every_permission_except_locked_ones(self) -> None:
        """As duas ações irreversíveis/de posse do domínio (Sprint 17.1/M6,
        ADR-037) mais a capacidade de gerenciar overrides de permissão
        (Sprint 9.3/ADR-058) são reservadas ao OWNER — nem ADMIN as tem.
        """
        admin_permissions = ROLE_PERMISSIONS[WorkspaceRole.ADMIN]

        assert Permission.WORKSPACE_DELETE not in admin_permissions
        assert Permission.WORKSPACE_TRANSFER_OWNERSHIP not in admin_permissions
        assert Permission.WORKSPACE_MANAGE_PERMISSIONS not in admin_permissions
        assert admin_permissions == frozenset(Permission) - LOCKED_PERMISSIONS

    def test_locked_permissions_are_owner_exclusive(self) -> None:
        """`LOCKED_PERMISSIONS` nunca deve escapar para nenhum outro papel na
        matriz base — condição necessária para o override (Sprint 9.3) nunca
        conseguir conceder uma delas a ADMIN/MEMBER/GUEST."""
        for role in (WorkspaceRole.ADMIN, WorkspaceRole.MEMBER, WorkspaceRole.GUEST):
            assert ROLE_PERMISSIONS[role].isdisjoint(LOCKED_PERMISSIONS)

    def test_member_cannot_manage_workspace_or_members(self) -> None:
        member_permissions = ROLE_PERMISSIONS[WorkspaceRole.MEMBER]

        assert Permission.WORKSPACE_UPDATE not in member_permissions
        assert Permission.WORKSPACE_DELETE not in member_permissions
        assert Permission.WORKSPACE_INVITE not in member_permissions
        assert Permission.MEMBER_REMOVE not in member_permissions
        assert Permission.MEMBER_UPDATE_ROLE not in member_permissions

    def test_member_can_work_with_issues_and_comments(self) -> None:
        member_permissions = ROLE_PERMISSIONS[WorkspaceRole.MEMBER]

        assert Permission.ISSUE_CREATE in member_permissions
        assert Permission.ISSUE_UPDATE in member_permissions
        assert Permission.COMMENT_CREATE in member_permissions
        assert Permission.LABEL_CREATE in member_permissions

    def test_guest_is_read_only_plus_comment(self) -> None:
        guest_permissions = ROLE_PERMISSIONS[WorkspaceRole.GUEST]

        assert guest_permissions == frozenset(
            {
                Permission.WORKSPACE_VIEW,
                Permission.PROJECT_READ,
                Permission.ISSUE_READ,
                Permission.COMMENT_CREATE,
                Permission.LABEL_READ,
                Permission.WORKFLOW_STATE_READ,
                Permission.ATTACHMENT_CREATE,
            }
        )

    def test_every_role_is_covered(self) -> None:
        assert set(ROLE_PERMISSIONS.keys()) == set(WorkspaceRole)


class TestPermissionServiceCan:
    def test_owner_can_delete_workspace(self, permission_service: PermissionService) -> None:
        member = _member(WorkspaceRole.OWNER)

        assert permission_service.can(member=member, permission=Permission.WORKSPACE_DELETE)

    def test_admin_cannot_delete_workspace(self, permission_service: PermissionService) -> None:
        member = _member(WorkspaceRole.ADMIN)

        assert not permission_service.can(member=member, permission=Permission.WORKSPACE_DELETE)

    def test_member_cannot_update_workspace(self, permission_service: PermissionService) -> None:
        member = _member(WorkspaceRole.MEMBER)

        assert not permission_service.can(member=member, permission=Permission.WORKSPACE_UPDATE)

    def test_guest_cannot_create_issue(self, permission_service: PermissionService) -> None:
        member = _member(WorkspaceRole.GUEST)

        assert not permission_service.can(member=member, permission=Permission.ISSUE_CREATE)

    @pytest.mark.parametrize("permission", sorted(OWNERSHIP_OVERRIDE_PERMISSIONS, key=str))
    def test_ownership_override_grants_permission_to_resource_owner(
        self, permission_service: PermissionService, permission: Permission
    ) -> None:
        user_id = uuid.uuid4()
        member = _member(WorkspaceRole.GUEST, user_id=user_id)

        assert permission_service.can(
            member=member, permission=permission, resource_owner_id=user_id
        )

    @pytest.mark.parametrize("permission", sorted(OWNERSHIP_OVERRIDE_PERMISSIONS, key=str))
    def test_ownership_override_does_not_grant_to_non_owner(
        self, permission_service: PermissionService, permission: Permission
    ) -> None:
        member = _member(WorkspaceRole.GUEST)

        assert not permission_service.can(
            member=member, permission=permission, resource_owner_id=uuid.uuid4()
        )

    def test_ownership_override_does_not_apply_to_permissions_outside_the_set(
        self, permission_service: PermissionService
    ) -> None:
        user_id = uuid.uuid4()
        member = _member(WorkspaceRole.GUEST, user_id=user_id)

        assert not permission_service.can(
            member=member, permission=Permission.ISSUE_CREATE, resource_owner_id=user_id
        )


class TestPermissionServiceOverrides:
    """Sprint 9.3 (ADR-058): `granted_overrides`/`revoked_overrides` já
    resolvidos para o papel do chamador (ver `PermissionOverrideRepository`),
    passados por `WorkspaceContext`/`require_permission` — aqui testados
    diretamente contra `can()`, sem tocar banco."""

    def test_granted_override_allows_permission_role_would_not_have(
        self, permission_service: PermissionService
    ) -> None:
        member = _member(WorkspaceRole.GUEST)

        assert permission_service.can(
            member=member,
            permission=Permission.ISSUE_CREATE,
            granted_overrides=frozenset({Permission.ISSUE_CREATE}),
        )

    def test_revoked_override_blocks_permission_role_would_have(
        self, permission_service: PermissionService
    ) -> None:
        member = _member(WorkspaceRole.MEMBER)

        assert not permission_service.can(
            member=member,
            permission=Permission.ISSUE_CREATE,
            revoked_overrides=frozenset({Permission.ISSUE_CREATE}),
        )

    def test_revoked_override_blocks_even_the_ownership_fallback(
        self, permission_service: PermissionService
    ) -> None:
        """Revogar `comment.delete` para o papel remove a ação por completo —
        inclusive sobre o próprio recurso, não só sobre o de terceiros."""
        user_id = uuid.uuid4()
        member = _member(WorkspaceRole.MEMBER, user_id=user_id)

        assert not permission_service.can(
            member=member,
            permission=Permission.COMMENT_DELETE,
            resource_owner_id=user_id,
            revoked_overrides=frozenset({Permission.COMMENT_DELETE}),
        )

    def test_no_overrides_falls_back_to_base_matrix(
        self, permission_service: PermissionService
    ) -> None:
        member = _member(WorkspaceRole.MEMBER)

        assert permission_service.can(member=member, permission=Permission.ISSUE_CREATE)


class TestPermissionServiceRequire:
    def test_require_passes_silently_when_allowed(
        self, permission_service: PermissionService
    ) -> None:
        member = _member(WorkspaceRole.OWNER)

        permission_service.require(member=member, permission=Permission.WORKSPACE_DELETE)

    def test_require_raises_permission_denied_when_disallowed(
        self, permission_service: PermissionService
    ) -> None:
        member = _member(WorkspaceRole.MEMBER)

        with pytest.raises(PermissionDeniedError):
            permission_service.require(member=member, permission=Permission.WORKSPACE_DELETE)


class TestCanManageMember:
    @pytest.mark.parametrize(
        "target_role",
        [WorkspaceRole.OWNER, WorkspaceRole.ADMIN, WorkspaceRole.MEMBER, WorkspaceRole.GUEST],
    )
    def test_owner_can_manage_anyone(
        self, permission_service: PermissionService, target_role: WorkspaceRole
    ) -> None:
        assert permission_service.can_manage_member(
            actor_role=WorkspaceRole.OWNER, target_role=target_role
        )

    def test_admin_cannot_manage_owner(self, permission_service: PermissionService) -> None:
        assert not permission_service.can_manage_member(
            actor_role=WorkspaceRole.ADMIN, target_role=WorkspaceRole.OWNER
        )

    @pytest.mark.parametrize(
        "target_role", [WorkspaceRole.ADMIN, WorkspaceRole.MEMBER, WorkspaceRole.GUEST]
    )
    def test_admin_can_manage_non_owner(
        self, permission_service: PermissionService, target_role: WorkspaceRole
    ) -> None:
        assert permission_service.can_manage_member(
            actor_role=WorkspaceRole.ADMIN, target_role=target_role
        )

    @pytest.mark.parametrize("actor_role", [WorkspaceRole.MEMBER, WorkspaceRole.GUEST])
    def test_member_and_guest_cannot_manage_anyone(
        self, permission_service: PermissionService, actor_role: WorkspaceRole
    ) -> None:
        assert not permission_service.can_manage_member(
            actor_role=actor_role, target_role=WorkspaceRole.MEMBER
        )

    def test_require_can_manage_member_raises_cannot_manage_owner(
        self, permission_service: PermissionService
    ) -> None:
        with pytest.raises(CannotManageOwnerError):
            permission_service.require_can_manage_member(
                actor_role=WorkspaceRole.ADMIN, target_role=WorkspaceRole.OWNER
            )


class TestDemoSandboxRestrictions:
    """ADR-078, Decisão 5: no sandbox da demo, um punhado de ações é negado para
    qualquer papel e override; fora dele, nada muda."""

    @pytest.mark.parametrize("permission", sorted(DEMO_RESTRICTED_PERMISSIONS))
    def test_owner_cannot_run_restricted_actions_in_a_demo_workspace(
        self, permission_service: PermissionService, permission: Permission
    ) -> None:
        assert not permission_service.can(
            member=_member(WorkspaceRole.OWNER), permission=permission, is_demo_workspace=True
        )

    def test_granted_override_does_not_lift_a_demo_restriction(
        self, permission_service: PermissionService
    ) -> None:
        assert not permission_service.can(
            member=_member(WorkspaceRole.MEMBER),
            permission=Permission.WORKSPACE_INVITE,
            granted_overrides=frozenset({Permission.WORKSPACE_INVITE}),
            is_demo_workspace=True,
        )

    def test_unrestricted_actions_follow_the_matrix_in_a_demo_workspace(
        self, permission_service: PermissionService
    ) -> None:
        owner = _member(WorkspaceRole.OWNER)

        assert permission_service.can(
            member=owner, permission=Permission.ISSUE_CREATE, is_demo_workspace=True
        )
        assert permission_service.can(
            member=owner,
            permission=Permission.WORKSPACE_TRANSFER_OWNERSHIP,
            is_demo_workspace=True,
        )

    @pytest.mark.parametrize("permission", sorted(DEMO_RESTRICTED_PERMISSIONS))
    def test_restricted_actions_stay_allowed_outside_the_demo(
        self, permission_service: PermissionService, permission: Permission
    ) -> None:
        assert permission_service.can(member=_member(WorkspaceRole.OWNER), permission=permission)

    def test_require_raises_the_demo_specific_error(
        self, permission_service: PermissionService
    ) -> None:
        with pytest.raises(DemoActionNotAllowedError):
            permission_service.require(
                member=_member(WorkspaceRole.OWNER),
                permission=Permission.WORKSPACE_DELETE,
                is_demo_workspace=True,
            )

    def test_require_keeps_the_generic_error_for_a_missing_role_in_a_demo(
        self, permission_service: PermissionService
    ) -> None:
        """Um GUEST que tenta mudar o workspace esbarra no papel, não na demo."""
        with pytest.raises(PermissionDeniedError) as exc_info:
            permission_service.require(
                member=_member(WorkspaceRole.GUEST),
                permission=Permission.WORKSPACE_UPDATE,
                is_demo_workspace=True,
            )
        assert not isinstance(exc_info.value, DemoActionNotAllowedError)


class TestRequireFullAccount:
    async def test_rejects_a_demo_account(self) -> None:
        demo_user = CurrentUser(id=uuid.uuid4(), email="v@demo.invalid", name="V", is_demo=True)

        with pytest.raises(DemoActionNotAllowedError):
            await require_full_account(demo_user)

    async def test_returns_a_regular_account_unchanged(self) -> None:
        user = CurrentUser(id=uuid.uuid4(), email="ada@example.com", name="Ada")

        assert await require_full_account(user) is user
