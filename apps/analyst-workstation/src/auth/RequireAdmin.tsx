import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { LockKeyhole } from "lucide-react";
import { ADMIN_ROLE } from "@/lib/api";
import { useSession } from "@/auth/SessionContext";

/**
 * Guards the administrator console. An analyst who is signed in but is not an
 * administrator is sent back to the workstation rather than shown the console.
 */
export default function RequireAdmin({ children }: { children: ReactNode }) {
  const { analyst, ready } = useSession();
  const location = useLocation();

  if (!ready) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-ink-950">
        <div className="flex items-center gap-3 border border-ink-800 bg-ink-900 px-6 py-4">
          <LockKeyhole className="h-4 w-4 text-saffron-400" />
          <p className="font-mono text-xs uppercase tracking-[0.2em] text-ink-400">
            Establishing secure session…
          </p>
        </div>
      </div>
    );
  }

  if (analyst === null) {
    return (
      <Navigate
        to="/login"
        replace
        state={{ from: `${location.pathname}${location.search}` }}
      />
    );
  }

  if (analyst.role !== ADMIN_ROLE) {
    return <Navigate to="/" replace />;
  }

  return <>{children}</>;
}
