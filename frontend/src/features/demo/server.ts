import { AxiosError, type AxiosAdapter, type AxiosResponse } from "axios";

import type { AuthUser } from "@/features/auth/types";
import type { Issue, IssueCreateInput, IssuePriority } from "@/features/issues/types";
import type { ProjectCreateInput } from "@/features/projects/types";

import { createDemoDatabase, type DemoDatabase, type DemoWorkspace } from "./data";

/**
 * Faz o papel da API só na demonstração (ADR-078): responde em memória, no
 * formato de `docs/04-api-design.md`, e nunca abre uma conexão. O que não está
 * em `routes` cai em 403 com `DISABLED_MESSAGE`, então uma rota nova da API
 * nasce desligada aqui em vez de escapar para o servidor real.
 */
const DISABLED_MESSAGE = "Isso fica desligado na demonstração. Crie uma conta para usar.";

class DemoError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

type Body = Record<string, unknown>;

interface DemoRequest {
  db: DemoDatabase;
  /** Só existe em rota sob `/workspaces/:id`; as demais não devem usá-lo. */
  ws: DemoWorkspace;
  ids: string[];
  params: Record<string, string | undefined>;
  body: Body;
}

type Handler = (request: DemoRequest) => unknown;

const PRIORITY_ORDER: Record<IssuePriority, number> = {
  NO_PRIORITY: 0,
  LOW: 1,
  MEDIUM: 2,
  HIGH: 3,
  URGENT: 4,
};

let sequence = 0;
const nextId = () => `demo-${++sequence}`;
const now = () => new Date().toISOString();

function find<T extends { id: string }>(items: T[], id: string | undefined): T {
  const item = items.find((candidate) => candidate.id === id);
  if (!item) throw new DemoError(404, "Não encontrado.");
  return item;
}

function remove<T extends { id: string }>(items: T[], id: string | undefined): void {
  items.splice(items.indexOf(find(items, id)), 1);
}

function paginate<T>(items: T[], params: DemoRequest["params"]) {
  const page = Number(params.page ?? 1);
  const perPage = Number(params.per_page ?? 20);
  return {
    data: items.slice((page - 1) * perPage, page * perPage),
    meta: {
      page,
      per_page: perPage,
      total: items.length,
      total_pages: Math.ceil(items.length / perPage),
    },
  };
}

/** Vazio sempre por último, nas duas direções, como `NULLS LAST` no backend. */
function sortBy<T>(items: T[], sort: string, valueOf: (item: T, field: string) => unknown): T[] {
  const field = sort.replace(/^-/, "");
  const direction = sort.startsWith("-") ? -1 : 1;
  return [...items].sort((a, b) => {
    const left = valueOf(a, field);
    const right = valueOf(b, field);
    if (left === right) return 0;
    if (left === null || left === undefined) return 1;
    if (right === null || right === undefined) return -1;
    if (typeof left === "number" && typeof right === "number") return (left - right) * direction;
    return String(left).localeCompare(String(right), "pt-BR") * direction;
  });
}

const matches = (text: string | null, query: string) =>
  (text ?? "").toLocaleLowerCase("pt-BR").includes(query.toLocaleLowerCase("pt-BR"));

function viewProject(ws: DemoWorkspace, id: string | undefined) {
  const project = find(ws.projects, id);
  const issues = ws.issues.filter((issue) => issue.project_id === id);
  const done = new Set(ws.states.filter((s) => s.category === "COMPLETED").map((s) => s.id));
  return {
    ...project,
    issue_count: issues.length,
    done_issue_count: issues.filter((issue) => done.has(issue.status_id)).length,
  };
}

function viewLabel(ws: DemoWorkspace, id: string | undefined) {
  const label = find(ws.labels, id);
  const count = [...ws.issueLabels.values()].filter((ids) => ids.includes(label.id)).length;
  return { ...label, issue_count: count };
}

function viewStates(ws: DemoWorkspace) {
  return [...ws.states]
    .sort((a, b) => a.position - b.position)
    .map((state) => ({
      ...state,
      issue_count: ws.issues.filter((issue) => issue.status_id === state.id).length,
    }));
}

function viewState(ws: DemoWorkspace, id: string | undefined) {
  return find(viewStates(ws), id);
}

function record(
  { db, ws }: DemoRequest,
  issue: Issue,
  action: string,
  field: string | null = null,
  oldValue: string | null = null,
  newValue: string | null = null,
) {
  ws.activity.push({
    id: nextId(),
    issue_id: issue.id,
    actor_id: db.user.id,
    actor_source: "USER",
    action,
    field,
    old_value: oldValue,
    new_value: newValue,
    created_at: now(),
  });
}

const ACTIONS: Partial<Record<keyof Issue, [action: string, field: string]>> = {
  status_id: ["issue.status_changed", "status"],
  priority: ["issue.priority_changed", "priority"],
  assignee_id: ["issue.assignee_changed", "responsável"],
};

function describe(ws: DemoWorkspace, key: string, value: unknown): string | null {
  if (value === null || value === undefined || value === "") return null;
  switch (key) {
    case "status_id":
      return ws.states.find((state) => state.id === value)?.name ?? null;
    case "assignee_id":
      return ws.members.find((member) => member.user.id === value)?.user.name ?? null;
    case "project_id":
      return ws.projects.find((project) => project.id === value)?.name ?? null;
    case "parent_id":
      return ws.issues.find((issue) => issue.id === value)?.identifier ?? null;
    default:
      return String(value);
  }
}

const listIssues: Handler = ({ ws, params }) => {
  const filters = ["status_id", "priority", "project_id", "parent_id", "assignee_id", "creator_id"];
  const query = params.q?.trim();
  const found = ws.issues.filter(
    (issue) =>
      filters.every((key) => !params[key] || issue[key as keyof Issue] === params[key]) &&
      (!query ||
        matches(issue.title, query) ||
        matches(issue.description, query) ||
        matches(issue.identifier, query)),
  );
  const sorted = sortBy(found, params.sort ?? "-created_at", (issue, field) =>
    field === "priority" ? PRIORITY_ORDER[issue.priority] : issue[field as keyof Issue],
  );
  return paginate(sorted, params);
};

const createIssue: Handler = (request) => {
  const { db, ws, body } = request;
  const input = body as unknown as IssueCreateInput;
  const number = Math.max(0, ...ws.issues.map((issue) => issue.number)) + 1;
  const defaultState = ws.states.find((state) => state.is_default) ?? ws.states[0];
  const issue: Issue = {
    id: nextId(),
    workspace_id: ws.workspace.id,
    project_id: input.project_id ?? null,
    parent_id: input.parent_id ?? null,
    identifier: `FD-${number}`,
    number,
    title: input.title,
    description: input.description ?? null,
    status_id: input.status_id ?? defaultState?.id ?? "",
    priority: input.priority ?? "NO_PRIORITY",
    assignee_id: input.assignee_id ?? null,
    creator_id: db.user.id,
    estimate: input.estimate ?? null,
    due_date: input.due_date ?? null,
    version: 1,
    created_at: now(),
    updated_at: now(),
  };
  ws.issues.push(issue);
  ws.issueLabels.set(issue.id, input.label_ids ?? []);
  record(request, issue, "issue.created");
  return { data: issue };
};

const updateIssue: Handler = (request) => {
  const { ws, ids, body } = request;
  const issue = find(ws.issues, ids[0]);
  for (const [key, value] of Object.entries(body)) {
    const previous = issue[key as keyof Issue];
    if (value === undefined || value === previous) continue;
    const [action, field] = ACTIONS[key as keyof Issue] ?? ["issue.updated", null];
    record(
      request,
      issue,
      action,
      field,
      field && describe(ws, key, previous),
      field && describe(ws, key, value),
    );
    Object.assign(issue, { [key]: value });
  }
  issue.version += 1;
  issue.updated_at = now();
  return { data: issue };
};

const deleteIssue: Handler = ({ ws, ids }) => {
  remove(ws.issues, ids[0]);
  for (const issue of ws.issues) if (issue.parent_id === ids[0]) issue.parent_id = null;
};

const createProject: Handler = ({ db, ws, body }) => {
  const input = body as unknown as ProjectCreateInput;
  const key = input.key ?? input.name.replace(/[^a-z]/gi, "").slice(0, 3);
  const id = nextId();
  ws.projects.push({
    id,
    workspace_id: ws.workspace.id,
    name: input.name,
    slug: input.slug ?? id,
    key: key.toUpperCase(),
    description: input.description ?? null,
    icon: input.icon ?? null,
    color: input.color ?? null,
    status: "ACTIVE",
    target_date: input.target_date ?? null,
    lead_id: input.lead_id ?? null,
    created_by: db.user.id,
    member_ids: [db.user.id],
    created_at: now(),
    updated_at: now(),
  });
  return { data: viewProject(ws, id) };
};

function updateProject(ws: DemoWorkspace, id: string | undefined, changes: Body) {
  Object.assign(find(ws.projects, id), changes, { updated_at: now() });
  return { data: viewProject(ws, id) };
}

const deleteState: Handler = ({ ws, ids, params }) => {
  const state = viewState(ws, ids[0]);
  if (ws.states.length === 1)
    throw new DemoError(409, "O workspace precisa de ao menos um status.");
  if (state.issue_count > 0) {
    if (!params.reassign_to_id) throw new DemoError(409, "Escolha para onde mover as issues.");
    const target = find(ws.states, params.reassign_to_id);
    for (const issue of ws.issues) if (issue.status_id === state.id) issue.status_id = target.id;
  }
  remove(ws.states, state.id);
};

function clearDefaultState(ws: DemoWorkspace) {
  for (const state of ws.states) state.is_default = false;
}

const setPermission: Handler = ({ ws, body }) => {
  const entry = ws.permissions.find(
    (candidate) => candidate.role === body.role && candidate.permission === body.permission,
  );
  if (!entry) throw new DemoError(404, "Não encontrado.");
  entry.effective = Boolean(body.granted);
  entry.is_override = entry.effective !== entry.default;
  return { data: ws.permissions };
};

const routes: [method: string, pattern: string, handler: Handler][] = [
  ["GET", "/users/me", ({ db }) => ({ data: { ...db.user, workspaces: db.memberships } })],
  ["POST", "/auth/logout", () => undefined],
  [
    "GET",
    "/notifications",
    ({ db, params }) =>
      paginate(
        db.notifications.filter(
          (item) => params.read === undefined || String(item.read_at !== null) === params.read,
        ),
        params,
      ),
  ],
  [
    "POST",
    "/notifications/mark-all-read",
    ({ db }) => {
      for (const item of db.notifications) item.read_at ??= now();
    },
  ],
  [
    "PATCH",
    "/notifications/:id",
    ({ db, ids }) => {
      const item = find(db.notifications, ids[0]);
      item.read_at ??= now();
      return { data: item };
    },
  ],

  ["GET", "/workspaces/:ws", ({ ws }) => ({ data: ws.workspace })],
  [
    "GET",
    "/workspaces/:ws/members",
    ({ ws, params }) =>
      paginate(
        ws.members.filter((member) => !params.role || member.role === params.role),
        params,
      ),
  ],
  [
    "PATCH",
    "/workspaces/:ws/members/:id",
    ({ ws, ids, body }) => ({ data: Object.assign(find(ws.members, ids[0]), body) }),
  ],
  ["GET", "/workspaces/:ws/invitations", ({ params }) => paginate([], params)],
  ["GET", "/workspaces/:ws/permission-overrides", ({ ws }) => ({ data: ws.permissions })],
  ["PUT", "/workspaces/:ws/permission-overrides", setPermission],
  [
    "GET",
    "/workspaces/:ws/integrations/github",
    () => ({ data: { configured: false, installations: [] } }),
  ],
  ["GET", "/workspaces/:ws/integrations/github/automations", () => ({ data: [] })],

  ["GET", "/workspaces/:ws/issues", listIssues],
  ["POST", "/workspaces/:ws/issues", createIssue],
  ["GET", "/workspaces/:ws/issues/:id", ({ ws, ids }) => ({ data: find(ws.issues, ids[0]) })],
  ["PATCH", "/workspaces/:ws/issues/:id", updateIssue],
  ["DELETE", "/workspaces/:ws/issues/:id", deleteIssue],
  [
    "GET",
    "/workspaces/:ws/issues/:id/activity",
    ({ ws, ids }) => ({
      data: sortBy(
        ws.activity.filter((entry) => entry.issue_id === ids[0]),
        "-created_at",
        (entry) => entry.created_at,
      ),
    }),
  ],
  [
    "GET",
    "/workspaces/:ws/issues/:id/github-links",
    ({ ws, ids }) => ({ data: ws.pullRequests.get(ids[0] ?? "") ?? [] }),
  ],
  ["GET", "/workspaces/:ws/issues/:id/attachments", () => ({ data: [] })],
  [
    "GET",
    "/workspaces/:ws/issues/:id/comments",
    ({ ws, ids, params }) =>
      paginate(
        ws.comments.filter((comment) => comment.issue_id === ids[0]),
        params,
      ),
  ],
  [
    "POST",
    "/workspaces/:ws/issues/:id/comments",
    ({ db, ws, ids, body }) => {
      const comment = {
        id: nextId(),
        workspace_id: ws.workspace.id,
        issue_id: find(ws.issues, ids[0]).id,
        author_id: db.user.id,
        body: String(body.body),
        mentioned_user_ids: [],
        created_at: now(),
        updated_at: now(),
      };
      ws.comments.push(comment);
      return { data: comment };
    },
  ],
  [
    "PATCH",
    "/workspaces/:ws/comments/:id",
    ({ ws, ids, body }) => ({
      data: Object.assign(find(ws.comments, ids[0]), {
        body: String(body.body),
        updated_at: now(),
      }),
    }),
  ],
  ["DELETE", "/workspaces/:ws/comments/:id", ({ ws, ids }) => remove(ws.comments, ids[0])],
  [
    "GET",
    "/workspaces/:ws/issues/:id/labels",
    ({ ws, ids }) => ({
      data: (ws.issueLabels.get(ids[0] ?? "") ?? []).map((id) => viewLabel(ws, id)),
    }),
  ],
  [
    "POST",
    "/workspaces/:ws/issues/:id/labels",
    ({ ws, ids, body }) => {
      const issue = find(ws.issues, ids[0]);
      const label = find(ws.labels, String(body.label_id));
      const current = ws.issueLabels.get(issue.id) ?? [];
      if (!current.includes(label.id)) ws.issueLabels.set(issue.id, [...current, label.id]);
      return { data: viewLabel(ws, label.id) };
    },
  ],
  [
    "DELETE",
    "/workspaces/:ws/issues/:id/labels/:label",
    ({ ws, ids: [issueId = "", labelId] }) => {
      const current = ws.issueLabels.get(issueId) ?? [];
      ws.issueLabels.set(
        issueId,
        current.filter((id) => id !== labelId),
      );
    },
  ],

  [
    "GET",
    "/workspaces/:ws/projects",
    ({ ws, params }) => {
      const found = ws.projects.filter(
        (project) =>
          (!params.status || project.status === params.status) &&
          (!params.search || matches(project.name, params.search)),
      );
      const sorted = sortBy(
        found,
        params.sort ?? "-created_at",
        (project, field) => project[field as keyof typeof project],
      );
      return paginate(
        sorted.map((project) => viewProject(ws, project.id)),
        params,
      );
    },
  ],
  ["POST", "/workspaces/:ws/projects", createProject],
  ["GET", "/workspaces/:ws/projects/:id", ({ ws, ids }) => ({ data: viewProject(ws, ids[0]) })],
  ["PATCH", "/workspaces/:ws/projects/:id", ({ ws, ids, body }) => updateProject(ws, ids[0], body)],
  [
    "POST",
    "/workspaces/:ws/projects/:id/archive",
    ({ ws, ids }) => updateProject(ws, ids[0], { status: "ARCHIVED" }),
  ],
  [
    "POST",
    "/workspaces/:ws/projects/:id/restore",
    ({ ws, ids }) => updateProject(ws, ids[0], { status: "ACTIVE" }),
  ],
  [
    "DELETE",
    "/workspaces/:ws/projects/:id",
    ({ ws, ids }) => {
      remove(ws.projects, ids[0]);
      for (const issue of ws.issues) if (issue.project_id === ids[0]) issue.project_id = null;
    },
  ],

  [
    "GET",
    "/workspaces/:ws/labels",
    ({ ws }) => ({ data: ws.labels.map((label) => viewLabel(ws, label.id)) }),
  ],
  [
    "POST",
    "/workspaces/:ws/labels",
    ({ ws, body }) => {
      const id = nextId();
      ws.labels.push({
        id,
        workspace_id: ws.workspace.id,
        name: String(body.name),
        color: String(body.color),
        description: body.description ? String(body.description) : null,
        created_at: now(),
        updated_at: now(),
      });
      return { data: viewLabel(ws, id) };
    },
  ],
  [
    "PATCH",
    "/workspaces/:ws/labels/:id",
    ({ ws, ids, body }) => {
      Object.assign(find(ws.labels, ids[0]), body, { updated_at: now() });
      return { data: viewLabel(ws, ids[0]) };
    },
  ],
  [
    "DELETE",
    "/workspaces/:ws/labels/:id",
    ({ ws, ids }) => {
      remove(ws.labels, ids[0]);
      for (const [issueId, labels] of ws.issueLabels) {
        ws.issueLabels.set(
          issueId,
          labels.filter((id) => id !== ids[0]),
        );
      }
    },
  ],

  ["GET", "/workspaces/:ws/workflow-states", ({ ws }) => ({ data: viewStates(ws) })],
  [
    "POST",
    "/workspaces/:ws/workflow-states",
    ({ ws, body }) => {
      const id = nextId();
      if (body.is_default) clearDefaultState(ws);
      ws.states.push({
        id,
        workspace_id: ws.workspace.id,
        name: String(body.name),
        category: body.category as DemoWorkspace["states"][number]["category"],
        position: Math.max(...ws.states.map((state) => state.position)) + 1,
        is_default: Boolean(body.is_default),
        created_at: now(),
        updated_at: now(),
      });
      return { data: viewState(ws, id) };
    },
  ],
  [
    "POST",
    "/workspaces/:ws/workflow-states/reorder",
    ({ ws, body }) => {
      (body.ordered_ids as string[]).forEach((id, position) => {
        find(ws.states, id).position = position;
      });
      return { data: viewStates(ws) };
    },
  ],
  [
    "PATCH",
    "/workspaces/:ws/workflow-states/:id",
    ({ ws, ids, body }) => {
      if (body.is_default) clearDefaultState(ws);
      Object.assign(find(ws.states, ids[0]), body, { updated_at: now() });
      return { data: viewState(ws, ids[0]) };
    },
  ],
  ["DELETE", "/workspaces/:ws/workflow-states/:id", deleteState],
];

const compiled = routes.map(([method, pattern, handler]) => ({
  method,
  handler,
  scoped: pattern.startsWith("/workspaces/:ws"),
  regex: new RegExp(`^${pattern.replace(/:\w+/g, "([^/]+)")}$`),
}));

function handle(db: DemoDatabase, method: string, path: string, params: Body, body: Body) {
  for (const route of compiled) {
    const match = route.method === method ? route.regex.exec(path) : null;
    if (!match) continue;
    const ids = match.slice(1);
    const ws = route.scoped ? db.workspaces.get(ids.shift() ?? "") : undefined;
    if (route.scoped && !ws) throw new DemoError(404, "Workspace não encontrado.");
    const query = Object.fromEntries(
      Object.entries(params)
        .filter(([, value]) => value !== undefined && value !== null)
        .map(([key, value]) => [key, String(value)]),
    );
    return route.handler({ db, ws: ws as DemoWorkspace, ids, params: query, body });
  }
  throw new DemoError(403, DISABLED_MESSAGE);
}

function parseBody(data: unknown): Body {
  return typeof data === "string" && data ? (JSON.parse(data) as Body) : {};
}

export function createDemoServer(): { adapter: AxiosAdapter; user: AuthUser } {
  const db = createDemoDatabase();

  const adapter: AxiosAdapter = async (config) => {
    const respond = (status: number, data: unknown): AxiosResponse => ({
      data,
      status,
      statusText: "",
      headers: {},
      config,
    });

    try {
      const method = (config.method ?? "get").toUpperCase();
      const result = handle(
        db,
        method,
        config.url ?? "",
        (config.params ?? {}) as Body,
        parseBody(config.data),
      );
      // Cópia, como numa resposta de rede: sem ela o cache do TanStack Query
      // guardaria os mesmos objetos que a próxima mutação altera, e a tela não
      // perceberia a mudança.
      return result === undefined ? respond(204, null) : respond(200, structuredClone(result));
    } catch (error) {
      if (!(error instanceof DemoError)) throw error;
      const response = respond(error.status, {
        error: { code: "DEMO", message: error.message, details: null },
      });
      throw new AxiosError(error.message, AxiosError.ERR_BAD_REQUEST, config, undefined, response);
    }
  };

  return { adapter, user: db.user };
}
