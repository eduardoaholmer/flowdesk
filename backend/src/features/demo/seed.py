"""Monta em memória, sem I/O, o grafo de models de um sandbox da demo pública
(ADR-078, Decisão 8) a partir de `seed_data.py`.

O sandbox deve parecer usado por um time real, então cada registro sai com as mesmas
regras que o app aplicaria se as ações tivessem acontecido pela API: número de issue
na ordem de criação, `issue.created`/`label.added`/`issue.status_changed` na timeline,
`version` subindo a cada mudança de status, menções resolvidas pelo handle do e-mail e
notificações de menção e de mudança de status só para quem as receberia de fato.
Quem persiste o resultado é `DemoRepository.insert_sandbox`.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from uuid6 import uuid7

from src.core.slug import slugify
from src.features.auth.models import User
from src.features.comments.models import Comment, CommentMention
from src.features.comments.service import MENTION_RE, comment_preview
from src.features.demo import seed_data
from src.features.demo.seed_data import SeedIssue
from src.features.issues.models import ActivityLog, Issue, IssueLabel, WorkspaceIssueCounter
from src.features.labels.models import Label, LabelActivityLog
from src.features.notifications.models import Notification, NotificationType
from src.features.projects.models import Project, ProjectActivityLog, ProjectMember, ProjectStatus
from src.features.workflow_states.models import WorkflowState
from src.features.workflow_states.service import DEFAULT_WORKFLOW_STATES
from src.features.workspaces.models import Workspace, WorkspaceActivityLog, WorkspaceMember

# Caminho de uma issue pelo board até o status final. Cancelada sai direto do Backlog:
# ninguém leva uma issue até "In Review" para depois cancelar.
_BOARD_PATH = ("Backlog", "Todo", "In Progress", "In Review", "Done")
_CANCELED_PATH = ("Backlog", "Canceled")
_PROJECTS_CREATED_DAYS_AGO = 28


def demo_email(handle: str, token: str) -> str:
    """`.invalid` é reservado (RFC 2606): nenhum e-mail do sandbox chega a ninguém, e o
    token isola os usuários de um sandbox dos de outro (ADR-078, Decisão 4)."""
    return f"{handle}@demo-{token}.flowdesk.invalid"


@dataclass
class DemoSandbox:
    """Um sandbox inteiro, na ordem em que precisa ser inserido. `issues` já vem com
    as issues-pai antes das sub-issues."""

    workspace: Workspace
    visitor: User
    users: list[User] = field(default_factory=list)
    members: list[WorkspaceMember] = field(default_factory=list)
    workflow_states: list[WorkflowState] = field(default_factory=list)
    labels: list[Label] = field(default_factory=list)
    projects: list[Project] = field(default_factory=list)
    project_members: list[ProjectMember] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    issue_labels: list[IssueLabel] = field(default_factory=list)
    comments: list[Comment] = field(default_factory=list)
    comment_mentions: list[CommentMention] = field(default_factory=list)
    activity_logs: list[ActivityLog] = field(default_factory=list)
    notifications: list[Notification] = field(default_factory=list)
    workspace_activity_logs: list[WorkspaceActivityLog] = field(default_factory=list)
    project_activity_logs: list[ProjectActivityLog] = field(default_factory=list)
    label_activity_logs: list[LabelActivityLog] = field(default_factory=list)
    issue_counter: WorkspaceIssueCounter | None = None


def build_sandbox(*, now: datetime, token: str, expires_at: datetime) -> DemoSandbox:
    return _SandboxBuilder(now=now, token=token, expires_at=expires_at).build()


class _SandboxBuilder:
    def __init__(self, *, now: datetime, token: str, expires_at: datetime) -> None:
        self._now = now
        self._token = token
        self._expires_at = expires_at
        self._users: dict[str, User] = {}
        self._users_by_handle: dict[str, User] = {}
        self._states: dict[str, WorkflowState] = {}
        self._labels: dict[str, Label] = {}
        self._projects: dict[str, Project] = {}
        self._issues: dict[str, Issue] = {}

    def build(self) -> DemoSandbox:
        workspace_created_at = self._ago(seed_data.WORKSPACE_CREATED_DAYS_AGO)
        self._build_users(workspace_created_at)
        visitor = self._users[seed_data.VISITOR_REF]
        workspace = Workspace(
            id=uuid7(),
            name=seed_data.WORKSPACE_NAME,
            slug=f"{slugify(seed_data.WORKSPACE_NAME)}-{self._token}",
            description=seed_data.WORKSPACE_DESCRIPTION,
            owner_id=visitor.id,
            demo_expires_at=self._expires_at,
            created_at=workspace_created_at,
            updated_at=workspace_created_at,
        )
        sandbox = DemoSandbox(workspace=workspace, visitor=visitor)
        sandbox.users.extend(self._users.values())
        sandbox.workspace_activity_logs.append(
            WorkspaceActivityLog(
                workspace_id=workspace.id,
                actor_id=visitor.id,
                action="workspace.created",
                metadata_={"name": workspace.name},
                created_at=workspace_created_at,
            )
        )
        self._build_members(sandbox, workspace_created_at)
        self._build_workflow_states(sandbox, workspace_created_at)
        self._build_labels(sandbox, workspace_created_at)
        self._build_projects(sandbox)
        self._build_issues(sandbox)
        self._build_comments(sandbox)
        sandbox.issue_counter = WorkspaceIssueCounter(
            workspace_id=workspace.id,
            next_number=len(sandbox.issues) + 1,
            created_at=workspace_created_at,
            updated_at=self._now,
        )
        return sandbox

    def _build_users(self, created_at: datetime) -> None:
        for person in seed_data.PEOPLE:
            user = User(
                id=uuid7(),
                name=person.name,
                email=demo_email(person.handle, self._token),
                password_hash=None,
                demo_expires_at=self._expires_at,
                created_at=created_at,
                updated_at=created_at,
            )
            self._users[person.ref] = user
            self._users_by_handle[person.handle.lower()] = user

    def _build_members(self, sandbox: DemoSandbox, created_at: datetime) -> None:
        for person in seed_data.PEOPLE:
            sandbox.members.append(
                WorkspaceMember(
                    id=uuid7(),
                    workspace_id=sandbox.workspace.id,
                    user_id=self._users[person.ref].id,
                    role=person.role,
                    created_at=created_at,
                    updated_at=created_at,
                )
            )

    def _build_workflow_states(self, sandbox: DemoSandbox, created_at: datetime) -> None:
        for position, (name, category, is_default) in enumerate(DEFAULT_WORKFLOW_STATES):
            state = WorkflowState(
                id=uuid7(),
                workspace_id=sandbox.workspace.id,
                name=name,
                category=category,
                position=position,
                is_default=is_default,
                created_at=created_at,
                updated_at=created_at,
            )
            self._states[name] = state
            sandbox.workflow_states.append(state)

    def _build_labels(self, sandbox: DemoSandbox, created_at: datetime) -> None:
        creator = self._users[seed_data.VISITOR_REF]
        for seed_label in seed_data.LABELS:
            label = Label(
                id=uuid7(),
                workspace_id=sandbox.workspace.id,
                name=seed_label.name,
                color=seed_label.color,
                description=seed_label.description,
                created_at=created_at,
                updated_at=created_at,
            )
            self._labels[seed_label.ref] = label
            sandbox.labels.append(label)
            sandbox.label_activity_logs.append(
                LabelActivityLog(
                    workspace_id=sandbox.workspace.id,
                    label_id=label.id,
                    actor_id=creator.id,
                    action="label.created",
                    metadata_={"name": label.name},
                    created_at=created_at,
                )
            )

    def _build_projects(self, sandbox: DemoSandbox) -> None:
        created_at = self._ago(_PROJECTS_CREATED_DAYS_AGO)
        for seed_project in seed_data.PROJECTS:
            lead = self._users[seed_project.lead]
            target_date = (
                (self._now + timedelta(days=seed_project.target_in_days)).date()
                if seed_project.target_in_days is not None
                else None
            )
            project = Project(
                id=uuid7(),
                workspace_id=sandbox.workspace.id,
                name=seed_project.name,
                slug=slugify(seed_project.name),
                key=seed_project.key,
                description=seed_project.description,
                icon=seed_project.icon,
                color=seed_project.color,
                status=ProjectStatus.ACTIVE,
                target_date=target_date,
                lead_id=lead.id,
                created_by=lead.id,
                created_at=created_at,
                updated_at=created_at,
            )
            self._projects[seed_project.ref] = project
            sandbox.projects.append(project)
            sandbox.project_activity_logs.append(
                ProjectActivityLog(
                    workspace_id=sandbox.workspace.id,
                    project_id=project.id,
                    actor_id=lead.id,
                    action="project.created",
                    metadata_={"name": project.name},
                    created_at=created_at,
                )
            )
            for member_ref in seed_project.members:
                sandbox.project_members.append(
                    ProjectMember(
                        workspace_id=sandbox.workspace.id,
                        project_id=project.id,
                        user_id=self._users[member_ref].id,
                        created_at=created_at,
                    )
                )

    def _build_issues(self, sandbox: DemoSandbox) -> None:
        # Numeração na ordem de criação, como `IssueRepository.next_number` faria;
        # `sorted` é estável, então empates mantêm a ordem do arquivo.
        by_creation = sorted(seed_data.ISSUES, key=lambda item: -item.created_days_ago)
        numbers = {seed.ref: number for number, seed in enumerate(by_creation, start=1)}
        roots = [seed for seed in seed_data.ISSUES if seed.parent is None]
        children = [seed for seed in seed_data.ISSUES if seed.parent is not None]
        for seed in [*roots, *children]:
            self._build_issue(sandbox, seed, numbers[seed.ref])

    def _build_issue(self, sandbox: DemoSandbox, seed: SeedIssue, number: int) -> None:
        workspace_id = sandbox.workspace.id
        creator = self._users[seed.creator]
        assignee = self._users[seed.assignee] if seed.assignee is not None else None
        created_at = self._ago(seed.created_days_ago)
        path = _CANCELED_PATH if seed.status == "Canceled" else _BOARD_PATH
        trail = path[: path.index(seed.status) + 1]
        transitions = list(zip(trail, trail[1:], strict=False))
        last_change_at = (
            self._ago(seed.last_change_days_ago)
            if seed.last_change_days_ago is not None
            else created_at
        )

        issue = Issue(
            id=uuid7(),
            workspace_id=workspace_id,
            project_id=self._projects[seed.project].id if seed.project is not None else None,
            parent_id=self._issues[seed.parent].id if seed.parent is not None else None,
            number=number,
            title=seed.title,
            description=seed.description,
            status_id=self._states[seed.status].id,
            priority=seed.priority,
            assignee_id=assignee.id if assignee is not None else None,
            creator_id=creator.id,
            estimate=seed.estimate,
            due_date=(
                (self._now + timedelta(days=seed.due_in_days)).date()
                if seed.due_in_days is not None
                else None
            ),
            version=1 + len(transitions),
            created_at=created_at,
            updated_at=last_change_at,
        )
        self._issues[seed.ref] = issue
        sandbox.issues.append(issue)

        sandbox.activity_logs.append(
            self._activity(issue, creator, "issue.created", created_at, new_value=issue.identifier)
        )
        for label_ref in seed.labels:
            label = self._labels[label_ref]
            sandbox.issue_labels.append(
                IssueLabel(issue_id=issue.id, label_id=label.id, created_at=created_at)
            )
            sandbox.activity_logs.append(
                self._activity(issue, creator, "label.added", created_at, new_value=label.name)
            )

        # Quem anda com a issue pelo board é o responsável (ou, sem responsável, quem a
        # criou); `moved_by` só troca o autor da última mudança.
        usual_mover = assignee if assignee is not None else creator
        step = (last_change_at - created_at) / max(len(transitions), 1)
        for index, (old_status, new_status) in enumerate(transitions, start=1):
            is_last = index == len(transitions)
            actor = self._users[seed.moved_by] if is_last and seed.moved_by else usual_mover
            changed_at = last_change_at if is_last else created_at + step * index
            sandbox.activity_logs.append(
                self._activity(
                    issue,
                    actor,
                    "issue.status_changed",
                    changed_at,
                    field="status",
                    old_value=old_status,
                    new_value=new_status,
                )
            )
            # Mesma regra de `IssueService._notify_status_change`.
            if assignee is not None and assignee.id != actor.id:
                sandbox.notifications.append(
                    self._notification(
                        sandbox,
                        assignee,
                        NotificationType.STATUS_CHANGE,
                        changed_at,
                        {
                            "issue_id": str(issue.id),
                            "issue_identifier": issue.identifier,
                            "actor_name": actor.name,
                            "old_status": old_status,
                            "new_status": new_status,
                        },
                    )
                )

    def _build_comments(self, sandbox: DemoSandbox) -> None:
        for seed in sorted(seed_data.COMMENTS, key=lambda item: -item.days_ago):
            issue = self._issues[seed.issue]
            author = self._users[seed.author]
            created_at = self._ago(seed.days_ago)
            comment = Comment(
                id=uuid7(),
                workspace_id=sandbox.workspace.id,
                issue_id=issue.id,
                author_id=author.id,
                body=seed.body,
                created_at=created_at,
                updated_at=created_at,
            )
            sandbox.comments.append(comment)
            sandbox.activity_logs.append(
                self._activity(
                    issue,
                    author,
                    "comment.created",
                    created_at,
                    new_value=comment_preview(comment.body),
                )
            )
            # Mesmas regras de `CommentService`: a menção é registrada mesmo quando é
            # auto-menção, só a notificação é pulada.
            for mentioned in self._resolve_mentions(seed.body):
                sandbox.comment_mentions.append(
                    CommentMention(
                        comment_id=comment.id,
                        mentioned_user_id=mentioned.id,
                        created_at=created_at,
                    )
                )
                if mentioned.id == author.id:
                    continue
                sandbox.notifications.append(
                    self._notification(
                        sandbox,
                        mentioned,
                        NotificationType.MENTION,
                        created_at,
                        {
                            "issue_id": str(issue.id),
                            "issue_identifier": issue.identifier,
                            "comment_id": str(comment.id),
                            "actor_name": author.name,
                            "preview": comment_preview(comment.body),
                        },
                    )
                )

    def _resolve_mentions(self, body: str) -> list[User]:
        handles = dict.fromkeys(match.group(1).lower() for match in MENTION_RE.finditer(body))
        known = self._users_by_handle
        return [known[handle] for handle in handles if handle in known]

    def _activity(
        self,
        issue: Issue,
        actor: User,
        action: str,
        created_at: datetime,
        *,
        field: str | None = None,
        old_value: str | None = None,
        new_value: str | None = None,
    ) -> ActivityLog:
        return ActivityLog(
            id=uuid7(),
            workspace_id=issue.workspace_id,
            issue_id=issue.id,
            actor_id=actor.id,
            action=action,
            field=field,
            old_value=old_value,
            new_value=new_value,
            created_at=created_at,
        )

    def _notification(
        self,
        sandbox: DemoSandbox,
        user: User,
        notification_type: NotificationType,
        created_at: datetime,
        payload: dict[str, object],
    ) -> Notification:
        is_old = self._now - created_at > timedelta(days=seed_data.NOTIFICATION_READ_AFTER_DAYS)
        return Notification(
            id=uuid7(),
            user_id=user.id,
            workspace_id=sandbox.workspace.id,
            type=notification_type,
            payload=payload,
            read_at=created_at + timedelta(hours=1) if is_old else None,
            created_at=created_at,
        )

    def _ago(self, days: float) -> datetime:
        return self._now - timedelta(days=days)
