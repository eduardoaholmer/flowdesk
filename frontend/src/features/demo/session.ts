import { httpClient } from "@/shared/lib/httpClient";
import { queryClient } from "@/shared/lib/queryClient";
import { useAuthStore } from "@/shared/stores/authStore";

/** `sessionStorage`: a demonstração vale para esta aba e sobrevive a um reload,
 * sem afetar outra aba em que a pessoa esteja com a conta de verdade. */
const DEMO_KEY = "flowdesk:demo";

function readFlag(): boolean {
  try {
    return window.sessionStorage.getItem(DEMO_KEY) === "1";
  } catch {
    return false;
  }
}

function writeFlag(active: boolean): void {
  try {
    if (active) window.sessionStorage.setItem(DEMO_KEY, "1");
    else window.sessionStorage.removeItem(DEMO_KEY);
  } catch {
    // Storage indisponível (modo privado) — a demonstração só não sobrevive ao reload.
  }
}

const realAdapter = httpClient.defaults.adapter;
let active = false;

export function isDemoActive(): boolean {
  return active;
}

/** Só as telas de workspace retomam a demonstração depois de um reload. Um link
 * de convite, de senha ou a volta do login social precisa do servidor real. */
export function shouldResumeDemo(pathname: string): boolean {
  return readFlag() && pathname.startsWith("/w/");
}

export async function startDemo(): Promise<void> {
  if (active) return;
  const { createDemoServer } = await import("./server");
  if (active) return;
  active = true;
  const { adapter, user } = createDemoServer();
  queryClient.clear();
  httpClient.defaults.adapter = adapter;
  writeFlag(true);
  // Só marca a sessão como iniciada: enquanto a demonstração está ativa nenhuma
  // requisição sai do navegador, então este valor nunca chega a um servidor.
  useAuthStore.getState().setAuth("demo", user);
}

export function endDemo(): void {
  writeFlag(false);
  if (!active) return;
  active = false;
  httpClient.defaults.adapter = realAdapter;
  useAuthStore.getState().clear();
  queryClient.clear();
}
