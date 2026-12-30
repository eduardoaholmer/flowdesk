import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { startDemo } from "@/features/demo/session";
import { ErrorState } from "@/shared/components/feedback/ErrorState";

/** Endereço direto da demonstração (`/demo`), para poder ser divulgado sem passar
 * pela tela de login. */
export function DemoPage() {
  const navigate = useNavigate();
  const [attempt, setAttempt] = useState(0);
  const [hasFailed, setHasFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    startDemo()
      .then(() => {
        if (!cancelled) navigate("/", { replace: true });
      })
      .catch(() => {
        if (!cancelled) setHasFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [attempt, navigate]);

  return (
    <div className="flex h-screen items-center justify-center p-6 text-sm text-muted-foreground">
      {hasFailed ? (
        <ErrorState
          message="Não foi possível abrir a demonstração. Verifique sua conexão ou tente novamente."
          onRetry={() => {
            setHasFailed(false);
            setAttempt((current) => current + 1);
          }}
        />
      ) : (
        "Abrindo a demonstração…"
      )}
    </div>
  );
}
