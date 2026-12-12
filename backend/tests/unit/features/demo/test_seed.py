from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from src.features.comments.service import MENTION_RE
from src.features.demo import seed_data
from src.features.demo.seed import DemoSandbox, build_sandbox, demo_email
from src.features.issues.models import ActivityLog
from src.features.notifications.models import NotificationType
from src.features.workflow_states.service import DEFAULT_WORKFLOW_STATES
from src.features.workspaces.models import WorkspaceRole

NOW = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
EXPIRES_AT = NOW + timedelta(hours=24)
TOKEN = "3fa9c1d2"


@pytest.fixture
def sandbox() -> DemoSandbox:
    return build_sandbox(now=NOW, token=TOKEN, expires_at=EXPIRES_AT)


class TestSeedData:
    """Os dados são escritos à mão; estes testes pegam a referência quebrada ou a data
    impossível antes de virarem um sandbox incoerente (ou um erro de FK no insert)."""

    def test_refs_are_unique_per_kind(self) -> None:
        for refs in (
            [person.ref for person in seed_data.PEOPLE],
            [label.ref for label in seed_data.LABELS],
            [project.ref for project in seed_data.PROJECTS],
            [issue.ref for issue in seed_data.ISSUES],
        ):
            assert len(refs) == len(set(refs))

    def test_every_reference_points_to_an_existing_record(self) -> None:
        people = {person.ref for person in seed_data.PEOPLE}
        labels = {label.ref for label in seed_data.LABELS}
        projects = {project.ref for project in seed_data.PROJECTS}
        issues = {issue.ref for issue in seed_data.ISSUES}

        for project in seed_data.PROJECTS:
            assert project.lead in people
            assert set(project.members) <= people
        for issue in seed_data.ISSUES:
            assert issue.creator in people
            assert issue.assignee is None or issue.assignee in people
            assert issue.moved_by is None or issue.moved_by in people
            assert issue.project is None or issue.project in projects
            assert issue.parent is None or issue.parent in issues
            assert set(issue.labels) <= labels
        for comment in seed_data.COMMENTS:
            assert comment.issue in issues
            assert comment.author in people

    def test_visitor_is_the_only_owner(self) -> None:
        owners = [person for person in seed_data.PEOPLE if person.role == WorkspaceRole.OWNER]

        assert [owner.ref for owner in owners] == [seed_data.VISITOR_REF]

    def test_statuses_are_default_workflow_states(self) -> None:
        state_names = {name for name, _, _ in DEFAULT_WORKFLOW_STATES}

        assert {issue.status for issue in seed_data.ISSUES} <= state_names

    def test_backlog_issues_never_moved_and_the_others_did(self) -> None:
        for issue in seed_data.ISSUES:
            if issue.status == "Backlog":
                assert issue.last_change_days_ago is None, issue.ref
                assert issue.moved_by is None, issue.ref
            else:
                assert issue.last_change_days_ago is not None, issue.ref

    def test_dates_follow_cause_and_effect(self) -> None:
        issues = {issue.ref: issue for issue in seed_data.ISSUES}
        for issue in seed_data.ISSUES:
            assert issue.created_days_ago < seed_data.WORKSPACE_CREATED_DAYS_AGO
            if issue.last_change_days_ago is not None:
                assert issue.last_change_days_ago <= issue.created_days_ago, issue.ref
            if issue.parent is not None:
                assert issues[issue.parent].created_days_ago >= issue.created_days_ago, issue.ref
        for comment in seed_data.COMMENTS:
            assert comment.days_ago <= issues[comment.issue].created_days_ago

    def test_sub_issues_are_one_level_deep(self) -> None:
        """Mesma regra de `IssueService._validate_parent_link` (ADR-059)."""
        parents = {issue.parent for issue in seed_data.ISSUES if issue.parent is not None}
        for issue in seed_data.ISSUES:
            if issue.parent is not None:
                assert issue.ref not in parents

    def test_every_mention_resolves_to_a_teammate(self) -> None:
        """Um `@handle.` no fim da frase capturaria o ponto (`MENTION_RE` aceita `.`)
        e a menção sumiria em silêncio."""
        handles = {person.handle for person in seed_data.PEOPLE}
        for comment in seed_data.COMMENTS:
            for match in MENTION_RE.finditer(comment.body):
                assert match.group(1).lower() in handles, comment.body

    def test_project_keys_and_colors_follow_api_rules(self) -> None:
        for project in seed_data.PROJECTS:
            assert 2 <= len(project.key) <= 4 and project.key.isupper()
            assert len(project.icon) <= 64
        hex_colors = [label.color for label in seed_data.LABELS] + [
            project.color for project in seed_data.PROJECTS
        ]
        for color in hex_colors:
            assert len(color) == 7 and color.startswith("#")
            int(color[1:], 16)


class TestBuildSandbox:
    def test_every_user_and_the_workspace_expire_together(self, sandbox: DemoSandbox) -> None:
        assert sandbox.workspace.demo_expires_at == EXPIRES_AT
        assert {user.demo_expires_at for user in sandbox.users} == {EXPIRES_AT}

    def test_emails_are_unique_and_undeliverable(self, sandbox: DemoSandbox) -> None:
        emails = [user.email for user in sandbox.users]

        assert len(emails) == len(set(emails))
        assert all(email.endswith(f"@demo-{TOKEN}.flowdesk.invalid") for email in emails)
        assert sandbox.visitor.email == demo_email("visitante", TOKEN)
        assert all(user.password_hash is None for user in sandbox.users)

    def test_visitor_owns_the_workspace(self, sandbox: DemoSandbox) -> None:
        roles = {member.user_id: member.role for member in sandbox.members}

        assert sandbox.workspace.owner_id == sandbox.visitor.id
        assert roles[sandbox.visitor.id] == WorkspaceRole.OWNER
        assert sandbox.workspace.slug == f"pulso-{TOKEN}"

    def test_issue_numbers_follow_creation_order(self, sandbox: DemoSandbox) -> None:
        by_number = sorted(sandbox.issues, key=lambda issue: issue.number)

        assert [issue.number for issue in by_number] == list(range(1, len(sandbox.issues) + 1))
        assert [issue.created_at for issue in by_number] == sorted(
            issue.created_at for issue in by_number
        )
        assert sandbox.issue_counter is not None
        assert sandbox.issue_counter.next_number == len(sandbox.issues) + 1

    def test_parents_come_before_their_sub_issues(self, sandbox: DemoSandbox) -> None:
        seen: set[object] = set()
        for issue in sandbox.issues:
            assert issue.parent_id is None or issue.parent_id in seen
            seen.add(issue.id)

    def test_status_history_matches_the_current_status(self, sandbox: DemoSandbox) -> None:
        states = {state.id: state.name for state in sandbox.workflow_states}
        changes: dict[object, list[ActivityLog]] = {}
        for log in sandbox.activity_logs:
            if log.action == "issue.status_changed":
                changes.setdefault(log.issue_id, []).append(log)

        for issue in sandbox.issues:
            trail = changes.get(issue.id, [])
            assert issue.version == 1 + len(trail)
            if trail:
                assert trail[0].old_value == "Backlog"
                assert trail[-1].new_value == states[issue.status_id]
                assert trail[-1].created_at == issue.updated_at
            else:
                assert states[issue.status_id] == "Backlog"

    def test_every_issue_has_its_creation_and_label_events(self, sandbox: DemoSandbox) -> None:
        created = Counter(
            log.issue_id for log in sandbox.activity_logs if log.action == "issue.created"
        )
        labels_added = Counter(
            log.issue_id for log in sandbox.activity_logs if log.action == "label.added"
        )
        label_links = Counter(link.issue_id for link in sandbox.issue_labels)

        assert all(created[issue.id] == 1 for issue in sandbox.issues)
        assert labels_added == label_links

    def test_visitor_has_issues_and_an_overdue_urgent_one(self, sandbox: DemoSandbox) -> None:
        mine = [issue for issue in sandbox.issues if issue.assignee_id == sandbox.visitor.id]

        assert len(mine) >= 5
        assert any(
            issue.priority.value == "URGENT"
            and issue.due_date is not None
            and issue.due_date < NOW.date()
            for issue in mine
        )

    def test_notifications_follow_the_real_rules(self, sandbox: DemoSandbox) -> None:
        """Ninguém é notificado de uma ação própria (`CommentService._notify_mentions`,
        `IssueService._notify_status_change`)."""
        names = {user.id: user.name for user in sandbox.users}
        for notification in sandbox.notifications:
            assert notification.payload["actor_name"] != names[notification.user_id]

        visitor_notifications = [
            notification
            for notification in sandbox.notifications
            if notification.user_id == sandbox.visitor.id
        ]
        types = {notification.type for notification in visitor_notifications}
        assert types == {NotificationType.MENTION, NotificationType.STATUS_CHANGE}
        assert any(notification.read_at is None for notification in visitor_notifications)
        assert any(notification.read_at is not None for notification in visitor_notifications)

    def test_mentions_are_recorded_for_each_mentioned_teammate(self, sandbox: DemoSandbox) -> None:
        mentioned = {mention.mentioned_user_id for mention in sandbox.comment_mentions}
        mention_notifications = [
            n for n in sandbox.notifications if n.type == NotificationType.MENTION
        ]

        assert sandbox.visitor.id in mentioned
        assert len(mention_notifications) == len(sandbox.comment_mentions)

    def test_nothing_happens_in_the_future(self, sandbox: DemoSandbox) -> None:
        timestamps = [
            *(issue.created_at for issue in sandbox.issues),
            *(issue.updated_at for issue in sandbox.issues),
            *(comment.created_at for comment in sandbox.comments),
            *(log.created_at for log in sandbox.activity_logs),
            *(notification.created_at for notification in sandbox.notifications),
        ]

        assert max(timestamps) <= NOW

    def test_each_build_gets_fresh_ids(self) -> None:
        first = build_sandbox(now=NOW, token=TOKEN, expires_at=EXPIRES_AT)
        second = build_sandbox(now=NOW, token="0badc0de", expires_at=EXPIRES_AT)

        assert first.workspace.id != second.workspace.id
        assert {user.id for user in first.users}.isdisjoint(user.id for user in second.users)
