import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app/App";
import { router } from "@/app/router";
import { endDemo, isDemoActive, shouldResumeDemo, startDemo } from "@/features/demo/session";
import { listComments, createComment } from "@/features/comments/api";
import * as issuesApi from "@/features/issues/api";
import { setPermissionOverride } from "@/features/permissions/api";
import { listProjects } from "@/features/projects/api";
import { listWorkflowStates } from "@/features/workflow-states/api";
import { createWorkspace } from "@/features/workspaces/api";
import { getApiErrorMessage } from "@/shared/lib/errors";
import { httpClient } from "@/shared/lib/httpClient";
import { useAuthStore } from "@/shared/stores/authStore";

const LIST = { page: 1, per_page: 100 };

/**
 * `tests/setup.ts` sobe o MSW com `onUnhandledRequest: "error"`: qualquer chamada
 * que escapasse da demonstração para a rede quebraria estes testes.
 */
afterEach(() => {
  endDemo();
});

describe("demo server", () => {
  beforeEach(() => startDemo());

  it("creates an issue in the default status and moves it, recording the activity", async () => {
    const [backlog, todo] = await listWorkflowStates("studio");
    const created = await issuesApi.createIssue("studio", { title: "Avisar vaga na agenda" });
    expect(created.status_id).toBe(backlog?.id);

    await issuesApi.updateIssue("studio", created.id, { status_id: todo?.id });

    const activity = await issuesApi.listIssueActivity("studio", created.id);
    expect(activity).toContainEqual(
      expect.objectContaining({
        action: "issue.status_changed",
        old_value: backlog?.name,
        new_value: todo?.name,
      }),
    );
  });

  it("filters, searches and sorts issues like the API", async () => {
    const urgent = await issuesApi.listIssues("studio", { ...LIST, priority: "URGENT" });
    expect(urgent.meta.total).toBe(2);

    const found = await issuesApi.listIssues("studio", { ...LIST, q: "fd-1" });
    expect(found.data.map((issue) => issue.identifier)).toContain("FD-1");

    const byDueDate = await issuesApi.listIssues("studio", { ...LIST, sort: "-due_date" });
    expect(byDueDate.data[0]?.due_date).not.toBeNull();
    expect(byDueDate.data.at(-1)?.due_date).toBeNull();
  });

  it("keeps the two workspaces apart", async () => {
    const studio = await listProjects("studio", LIST);
    const bakery = await listProjects("bakery", LIST);
    expect(studio.data.every((project) => project.workspace_id === "studio")).toBe(true);
    expect(bakery.data.every((project) => project.workspace_id === "bakery")).toBe(true);

    const [issue] = (await issuesApi.listIssues("studio", LIST)).data;
    await expect(issuesApi.getIssue("bakery", issue?.id ?? "")).rejects.toMatchObject({
      response: { status: 404 },
    });
  });

  it("returns copies, so a later change does not alter what was already read", async () => {
    const before = await listComments("studio", "studio-i1", LIST);
    await createComment("studio", "studio-i1", { body: "Testado." });
    expect(before.data).toHaveLength(2);
    expect((await listComments("studio", "studio-i1", LIST)).data).toHaveLength(3);
  });

  it("marks a permission as customized only while it differs from the default", async () => {
    const input = { role: "MEMBER", permission: "project.create" } as const;
    const find = (matrix: Awaited<ReturnType<typeof setPermissionOverride>>) =>
      matrix.find((e) => e.role === input.role && e.permission === input.permission);

    const on = find(await setPermissionOverride("studio", { ...input, granted: true }));
    expect(on).toMatchObject({ effective: true, is_override: true });
    const off = find(await setPermissionOverride("studio", { ...input, granted: false }));
    expect(off).toMatchObject({ effective: false, is_override: false });
  });

  it("refuses what is not part of the demo with a readable message", async () => {
    const error = await createWorkspace("Outro").catch((reason: unknown) => reason);
    expect(getApiErrorMessage(error)).toBe(
      "Isso fica desligado na demonstração. Crie uma conta para usar.",
    );
  });
});

describe("demo session", () => {
  it("restores the real client and forgets the session when it ends", async () => {
    const realAdapter = httpClient.defaults.adapter;
    await startDemo();
    expect(httpClient.defaults.adapter).not.toBe(realAdapter);

    endDemo();

    expect(httpClient.defaults.adapter).toBe(realAdapter);
    expect(isDemoActive()).toBe(false);
    expect(useAuthStore.getState().accessToken).toBeNull();
    expect(shouldResumeDemo("/w/estudio-aurora")).toBe(false);
  });

  it("resumes after a reload only on workspace pages", async () => {
    await startDemo();
    expect(shouldResumeDemo("/w/estudio-aurora/board")).toBe(true);
    expect(shouldResumeDemo("/login")).toBe(false);
    expect(shouldResumeDemo("/invitations/abc/accept")).toBe(false);
    expect(shouldResumeDemo("/oauth/callback")).toBe(false);
  });

  it("opens from the login page without an account", async () => {
    const user = userEvent.setup();
    await router.navigate("/login");
    render(<App />);

    await user.click(await screen.findByRole("link", { name: "Ver demonstração" }));

    expect(await screen.findByText("Demonstração com dados inventados.")).toBeInTheDocument();
    expect(await screen.findByText("Lembrete de consulta por WhatsApp")).toBeInTheDocument();
  });
});
