import type { AuthUser, UserProfile } from "@/features/auth/types";
import type { Comment } from "@/features/comments/types";
import type { GitHubPullRequestLink } from "@/features/github/types";
import type { Issue, IssueActivityLogEntry, IssuePriority } from "@/features/issues/types";
import type { Label } from "@/features/labels/types";
import type { Notification } from "@/features/notifications/types";
import type { OverridableRole, PermissionMatrixEntry } from "@/features/permissions/types";
import type { Project } from "@/features/projects/types";
import type { WorkflowState } from "@/features/workflow-states/types";
import type { Workspace, WorkspaceMember, WorkspaceRole } from "@/features/workspaces/types";

/** Tudo aqui é inventado. As datas são relativas a hoje para a demonstração
 * nunca parecer abandonada. */
export type DemoProject = Omit<Project, "issue_count" | "done_issue_count">;

export interface DemoWorkspace {
  workspace: Workspace;
  members: WorkspaceMember[];
  states: Omit<WorkflowState, "issue_count">[];
  labels: Omit<Label, "issue_count">[];
  projects: DemoProject[];
  issues: Issue[];
  issueLabels: Map<string, string[]>;
  comments: Comment[];
  activity: IssueActivityLogEntry[];
  pullRequests: Map<string, GitHubPullRequestLink[]>;
  permissions: PermissionMatrixEntry[];
}

export interface DemoDatabase {
  user: AuthUser;
  memberships: UserProfile["workspaces"];
  workspaces: Map<string, DemoWorkspace>;
  notifications: Notification[];
}

const HOUR = 3_600_000;
const DAY = 24 * HOUR;

function ago(ms: number): string {
  return new Date(Date.now() - ms).toISOString();
}

function dueIn(days: number): string {
  const date = new Date(Date.now() + days * DAY);
  const month = String(date.getMonth() + 1).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${String(date.getDate()).padStart(2, "0")}`;
}

function person(id: string, name: string, email: string): AuthUser {
  return { id, name, email, avatar_url: null, created_at: ago(120 * DAY) };
}

const ANA = person("u-ana", "Ana Duarte", "ana@example.com");
const MARINA = person("u-marina", "Marina Prado", "marina@example.com");
const CAIO = person("u-caio", "Caio Nunes", "caio@example.com");
const LIA = person("u-lia", "Lia Teixeira", "lia@example.com");
const RUI = person("u-rui", "Rui Campos", "rui@example.com");

const STATES: [string, WorkflowState["category"]][] = [
  ["Backlog", "BACKLOG"],
  ["A fazer", "UNSTARTED"],
  ["Em andamento", "STARTED"],
  ["Em revisão", "STARTED"],
  ["Concluído", "COMPLETED"],
];

const ALL_PERMISSIONS = [
  "workspace.view",
  "workspace.update",
  "workspace.invite",
  "workspace.manage_integrations",
  "member.remove",
  "member.update_role",
  "project.create",
  "project.read",
  "project.update",
  "project.delete",
  "issue.create",
  "issue.read",
  "issue.update",
  "issue.delete",
  "issue.assign",
  "issue.change_status",
  "comment.create",
  "comment.update",
  "comment.delete",
  "label.create",
  "label.read",
  "label.update",
  "label.delete",
  "attachment.create",
  "attachment.delete",
  "workflow_state.read",
  "workflow_state.manage",
];

const GUEST_PERMISSIONS = [
  "workspace.view",
  "project.read",
  "issue.read",
  "comment.create",
  "label.read",
  "workflow_state.read",
  "attachment.create",
];

/** Mesmo padrão de `ROLE_PERMISSIONS` em `backend/src/core/authorization.py`. */
const DEFAULT_PERMISSIONS: Record<OverridableRole, string[]> = {
  ADMIN: ALL_PERMISSIONS,
  MEMBER: [
    ...GUEST_PERMISSIONS,
    "issue.create",
    "issue.update",
    "issue.assign",
    "issue.change_status",
    "label.create",
  ],
  GUEST: GUEST_PERMISSIONS,
};

function permissionMatrix(): PermissionMatrixEntry[] {
  const roles: OverridableRole[] = ["ADMIN", "MEMBER", "GUEST"];
  return ALL_PERMISSIONS.flatMap((permission) =>
    roles.map((role) => {
      const granted = DEFAULT_PERMISSIONS[role].includes(permission);
      return { permission, role, default: granted, effective: granted, is_override: false };
    }),
  );
}

interface ProjectSeed {
  key: string;
  name: string;
  description: string;
  color: string;
  due: number;
  lead: AuthUser;
}

interface IssueSeed {
  title: string;
  state: number;
  priority: IssuePriority;
  project: number;
  assignee?: AuthUser;
  due?: number;
  labels?: number[];
  description?: string;
  /** Número (a partir de 1) da issue pai dentro do mesmo workspace. */
  parent?: number;
  estimate?: number;
}

interface WorkspaceSeed {
  id: string;
  name: string;
  slug: string;
  description: string;
  members: [AuthUser, WorkspaceRole][];
  labels: [string, string][];
  projects: ProjectSeed[];
  issues: IssueSeed[];
}

function buildWorkspace(seed: WorkspaceSeed): DemoWorkspace {
  const { id } = seed;
  const created = ago(90 * DAY);
  const stateId = (index: number) => `${id}-s${index}`;
  const issueId = (number: number) => `${id}-i${number}`;
  const issueLabels = new Map<string, string[]>();

  const issues = seed.issues.map((issue, index): Issue => {
    const number = index + 1;
    issueLabels.set(
      issueId(number),
      (issue.labels ?? []).map((label) => `${id}-l${label}`),
    );
    return {
      id: issueId(number),
      workspace_id: id,
      project_id: `${id}-p${issue.project}`,
      parent_id: issue.parent ? issueId(issue.parent) : null,
      identifier: `FD-${number}`,
      number,
      title: issue.title,
      description: issue.description ?? null,
      status_id: stateId(issue.state),
      priority: issue.priority,
      assignee_id: issue.assignee?.id ?? null,
      creator_id: ANA.id,
      estimate: issue.estimate ?? null,
      due_date: issue.due === undefined ? null : dueIn(issue.due),
      version: 1,
      created_at: ago(20 * DAY - number * 8 * HOUR),
      updated_at: ago(number * 5 * HOUR),
    };
  });

  return {
    workspace: {
      id,
      name: seed.name,
      slug: seed.slug,
      description: seed.description,
      owner_id: ANA.id,
      created_at: created,
      updated_at: created,
    },
    members: seed.members.map(([user, role], index) => ({
      id: `${id}-m${index}`,
      workspace_id: id,
      role,
      status: "ACTIVE",
      joined_at: ago((90 - index * 12) * DAY),
      user: { id: user.id, name: user.name, email: user.email, avatar_url: null },
    })),
    states: STATES.map(([name, category], position) => ({
      id: stateId(position),
      workspace_id: id,
      name,
      category,
      position,
      is_default: position === 0,
      created_at: created,
      updated_at: created,
    })),
    labels: seed.labels.map(([name, color], index) => ({
      id: `${id}-l${index}`,
      workspace_id: id,
      name,
      color,
      description: null,
      created_at: created,
      updated_at: created,
    })),
    projects: seed.projects.map((project, index) => ({
      id: `${id}-p${index}`,
      workspace_id: id,
      name: project.name,
      slug: project.key.toLowerCase(),
      key: project.key,
      description: project.description,
      icon: null,
      color: project.color,
      status: "ACTIVE",
      target_date: dueIn(project.due),
      lead_id: project.lead.id,
      created_by: ANA.id,
      member_ids: seed.members.slice(0, 3).map(([user]) => user.id),
      created_at: ago((60 - index * 9) * DAY),
      updated_at: ago((index + 1) * DAY),
    })),
    issues,
    issueLabels,
    comments: [],
    activity: issues.map((issue) => ({
      id: `${issue.id}-created`,
      issue_id: issue.id,
      actor_id: ANA.id,
      actor_source: "USER",
      action: "issue.created",
      field: null,
      old_value: null,
      new_value: null,
      created_at: issue.created_at,
    })),
    pullRequests: new Map(),
    permissions: permissionMatrix(),
  };
}

function buildStudio(): DemoWorkspace {
  const studio = buildWorkspace({
    id: "studio",
    name: "Estúdio Aurora",
    slug: "estudio-aurora",
    description: "Sistemas para clínicas e consultórios.",
    members: [
      [ANA, "OWNER"],
      [MARINA, "ADMIN"],
      [CAIO, "MEMBER"],
      [LIA, "GUEST"],
    ],
    labels: [
      ["front-end", "#7AA2F7"],
      ["back-end", "#9ECE6A"],
      ["segurança", "#F7768E"],
      ["design", "#E0AF68"],
    ],
    projects: [
      {
        key: "AGE",
        name: "App de Agendamentos",
        description: "Consultas, lembretes e agenda da recepção.",
        color: "#E0AF68",
        due: 18,
        lead: ANA,
      },
      {
        key: "POR",
        name: "Portal do Paciente",
        description: "Área do paciente, com exames e documentos.",
        color: "#7AA2F7",
        due: 41,
        lead: MARINA,
      },
      {
        key: "SIT",
        name: "Site da Clínica",
        description: "Página pública com equipe e horários.",
        color: "#9ECE6A",
        due: 9,
        lead: CAIO,
      },
    ],
    issues: [
      {
        title: "Lembrete de consulta por WhatsApp",
        state: 2,
        priority: "HIGH",
        project: 0,
        assignee: ANA,
        due: 3,
        labels: [1],
        estimate: 5,
        description:
          "Enviar a mensagem 24 horas antes, com os botões Confirmar e Remarcar.\n\nSe a pessoa não responder em 6 horas, avisar a recepção.",
      },
      {
        title: "Agenda semanal com arrastar e soltar",
        state: 2,
        priority: "URGENT",
        project: 0,
        assignee: MARINA,
        due: 1,
        labels: [0],
      },
      {
        title: "Corrigir fuso nos horários livres",
        state: 3,
        priority: "URGENT",
        project: 0,
        assignee: CAIO,
        due: 0,
        labels: [1],
      },
      {
        title: "Login de pacientes",
        state: 4,
        priority: "HIGH",
        project: 1,
        assignee: ANA,
        due: -4,
        labels: [2],
      },
      {
        title: "Cadastro de profissionais",
        state: 4,
        priority: "MEDIUM",
        project: 0,
        assignee: CAIO,
        due: -6,
        labels: [0],
      },
      {
        title: "Integração com Google Agenda",
        state: 1,
        priority: "MEDIUM",
        project: 0,
        assignee: CAIO,
        due: 9,
        labels: [1],
      },
      {
        title: "Termo de consentimento LGPD",
        state: 1,
        priority: "HIGH",
        project: 1,
        assignee: ANA,
        due: 5,
        labels: [2],
      },
      { title: "Relatório mensal de faltas", state: 1, priority: "LOW", project: 0, labels: [1] },
      {
        title: "Página pública da clínica",
        state: 0,
        priority: "MEDIUM",
        project: 2,
        labels: [3],
      },
      { title: "Pagamento do sinal por Pix", state: 0, priority: "LOW", project: 0, labels: [1] },
      {
        title: "Resultado de exames no portal",
        state: 3,
        priority: "MEDIUM",
        project: 1,
        assignee: ANA,
        due: 6,
        labels: [0],
      },
      {
        title: "Fotos da equipe no site",
        state: 4,
        priority: "LOW",
        project: 2,
        assignee: MARINA,
        due: -2,
        labels: [3],
      },
      {
        title: "Modelo da mensagem",
        state: 4,
        priority: "MEDIUM",
        project: 0,
        assignee: MARINA,
        parent: 1,
      },
      {
        title: "Fila de envio",
        state: 4,
        priority: "HIGH",
        project: 0,
        assignee: CAIO,
        parent: 1,
      },
      {
        title: "Teste com número real",
        state: 2,
        priority: "MEDIUM",
        project: 0,
        assignee: CAIO,
        due: 2,
        parent: 1,
      },
      {
        title: "Lista de espera por médico",
        state: 0,
        priority: "HIGH",
        project: 0,
        assignee: MARINA,
        labels: [0],
      },
      {
        title: "Histórico de consultas",
        state: 1,
        priority: "MEDIUM",
        project: 1,
        assignee: MARINA,
        due: 14,
        labels: [0],
      },
    ],
  });

  const comment = (index: number, author: AuthUser, hours: number, body: string): Comment => ({
    id: `studio-c${index}`,
    workspace_id: "studio",
    issue_id: "studio-i1",
    author_id: author.id,
    body,
    mentioned_user_ids: [],
    created_at: ago(hours * HOUR),
    updated_at: ago(hours * HOUR),
  });
  studio.comments.push(
    comment(1, MARINA, 26, "Texto da mensagem aprovado com a recepção."),
    comment(2, CAIO, 4, "Fila de envio pronta. Falta testar com número real."),
  );
  studio.activity.push({
    id: "studio-i1-started",
    issue_id: "studio-i1",
    actor_id: null,
    actor_source: "GITHUB",
    action: "issue.status_changed",
    field: "status",
    old_value: "A fazer",
    new_value: "Em andamento",
    created_at: ago(50 * HOUR),
  });
  studio.pullRequests.set("studio-i1", [
    {
      id: "studio-pr1",
      repository_full_name: "estudio-aurora/agendamentos",
      pr_number: 48,
      pr_url: "https://example.com/",
      pr_title: "FD-1: fila de lembretes",
      pr_state: "OPEN",
      author_login: "caio-nunes",
      head_branch: "fd-1-fila-de-lembretes",
      pr_updated_at: ago(3 * HOUR),
    },
  ]);
  return studio;
}

function buildBakery(): DemoWorkspace {
  return buildWorkspace({
    id: "bakery",
    name: "Padaria Tordo",
    slug: "padaria-tordo",
    description: "Loja, encomendas e entregas.",
    members: [
      [ANA, "OWNER"],
      [RUI, "MEMBER"],
    ],
    labels: [
      ["loja", "#E0AF68"],
      ["entrega", "#7AA2F7"],
    ],
    projects: [
      {
        key: "ENC",
        name: "Encomendas pelo site",
        description: "Pedidos com retirada ou entrega marcada.",
        color: "#E0AF68",
        due: 25,
        lead: RUI,
      },
    ],
    issues: [
      {
        title: "Escolher horário de retirada",
        state: 2,
        priority: "HIGH",
        project: 0,
        assignee: RUI,
        due: 4,
        labels: [0],
      },
      {
        title: "Taxa de entrega por bairro",
        state: 1,
        priority: "MEDIUM",
        project: 0,
        assignee: ANA,
        due: 8,
        labels: [1],
      },
      { title: "Cardápio com fotos", state: 0, priority: "LOW", project: 0, labels: [0] },
      {
        title: "Aviso de pedido pronto",
        state: 4,
        priority: "MEDIUM",
        project: 0,
        assignee: RUI,
        due: -3,
        labels: [1],
      },
    ],
  });
}

export function createDemoDatabase(): DemoDatabase {
  const workspaces = [buildStudio(), buildBakery()];
  return {
    user: ANA,
    memberships: workspaces.map(({ workspace }) => ({
      id: workspace.id,
      name: workspace.name,
      slug: workspace.slug,
      role: "OWNER",
    })),
    workspaces: new Map(workspaces.map((entry) => [entry.workspace.id, entry])),
    notifications: [
      {
        id: "n1",
        workspace_id: "studio",
        type: "MENTION",
        payload: {
          issue_id: "studio-i1",
          issue_identifier: "FD-1",
          comment_id: "studio-c2",
          actor_name: CAIO.name,
          preview: "Fila de envio pronta. Falta testar com número real.",
        },
        read_at: null,
        created_at: ago(4 * HOUR),
      },
      {
        id: "n2",
        workspace_id: "studio",
        type: "STATUS_CHANGE",
        payload: {
          issue_id: "studio-i11",
          issue_identifier: "FD-11",
          actor_name: MARINA.name,
          old_status: "Em andamento",
          new_status: "Em revisão",
        },
        read_at: null,
        created_at: ago(9 * HOUR),
      },
      {
        id: "n3",
        workspace_id: "studio",
        type: "ASSIGNMENT",
        payload: {
          issue_id: "studio-i7",
          issue_identifier: "FD-7",
          actor_name: MARINA.name,
        },
        read_at: ago(20 * HOUR),
        created_at: ago(30 * HOUR),
      },
    ],
  };
}
