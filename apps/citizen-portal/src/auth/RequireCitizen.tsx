import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useSession } from "@/auth/SessionContext";

export default function RequireCitizen({ children }: { children: ReactNode }) {
  const { citizen, ready } = useSession();
  const location = useLocation();

  if (!ready) {
    return (
      <main className="mx-auto flex min-h-[60vh] max-w-6xl items-center px-6">
        <p className="font-mono text-xs uppercase tracking-[0.2em] text-fg-muted">
          Establishing secure session…
        </p>
      </main>
    );
  }

  if (citizen === null) {
    return (
      <Navigate
        to="/login"
        replace
        state={{ from: `${location.pathname}${location.search}` }}
      />
    );
  }

  return <>{children}</>;
}
