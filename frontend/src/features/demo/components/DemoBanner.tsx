import { Button } from "@/shared/components/ui/button";

import { endDemo } from "../session";

export function DemoBanner() {
  function handleExit() {
    endDemo();
    // Carga nova da página, como no logout: nada da demonstração fica em memória.
    window.location.assign("/login");
  }

  return (
    <div
      role="note"
      className="flex shrink-0 items-center justify-between gap-3 border-b bg-sunken px-4 py-1.5 text-xs text-t2"
    >
      <p>
        <span className="font-semibold text-foreground">Demonstração com dados inventados.</span>{" "}
        <span className="hidden sm:inline">
          Mexa à vontade: o que você mudar some ao recarregar a página.
        </span>
      </p>
      <Button
        variant="outline"
        size="sm"
        className="h-auto shrink-0 px-2 py-1 text-xs"
        onClick={handleExit}
      >
        Entrar ou criar conta
      </Button>
    </div>
  );
}
