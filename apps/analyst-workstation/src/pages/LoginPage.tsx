import { useState, type FormEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Eye, EyeOff, Fingerprint, Loader2, LockKeyhole, ShieldAlert } from "lucide-react";
import { loginAnalyst } from "@/lib/api";
import { useSession } from "@/auth/SessionContext";

export default function LoginPage() {
  const { refresh } = useSession();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? "/";

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await loginAnalyst(username, password);
      await refresh();
      navigate(from, { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign in failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-ink-950 px-4 py-10">
      <div className="w-full max-w-md">
        <div className="mb-6 flex items-center gap-3">
          <ShieldAlert className="h-8 w-8 text-saffron-400" />
          <div>
            <p className="font-display text-2xl font-bold leading-none tracking-tight text-ink-50">
              KAUTILYA
            </p>
            <p className="mt-1.5 font-mono text-[10px] uppercase tracking-[0.24em] text-ink-500">
              ATOIU · Analyst Workstation
            </p>
          </div>
        </div>

        <form
          onSubmit={handleSubmit}
          className="border border-ink-800 bg-ink-900 p-6"
        >
          <div className="mb-5 flex items-center gap-2 border-b border-ink-800 pb-4">
            <LockKeyhole className="h-4 w-4 text-saffron-400" />
            <h1 className="font-mono text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-400">
              Officer authentication
            </h1>
          </div>

          <label className="block">
            <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
              Username
            </span>
            <input
              type="text"
              autoComplete="off"
              required
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="mt-1.5 w-full border border-ink-700 bg-ink-950 px-3 py-2.5 font-mono text-sm text-ink-100 placeholder:text-ink-600 focus:border-saffron-500 focus:outline-none"
              placeholder="analyst"
            />
          </label>

          <label className="mt-4 block">
            <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
              Password
            </span>
            <div className="relative mt-1.5">
              <input
                type={showPassword ? "text" : "password"}
                autoComplete="off"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full border border-ink-700 bg-ink-950 px-3 py-2.5 pr-10 font-mono text-sm text-ink-100 placeholder:text-ink-600 focus:border-saffron-500 focus:outline-none"
                placeholder="••••••••"
              />
              <button
                type="button"
                onClick={() => setShowPassword((visible) => !visible)}
                aria-label={showPassword ? "Hide password" : "Show password"}
                title={showPassword ? "Hide password" : "Show password"}
                className="absolute inset-y-0 right-0 flex w-10 items-center justify-center text-ink-500 transition hover:text-saffron-300"
              >
                {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </button>
            </div>
          </label>

          {error && (
            <div className="mt-4 flex items-start gap-2 border border-red-500/60 bg-red-500/10 px-3 py-2.5">
              <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
              <p className="font-mono text-[11px] leading-relaxed text-red-300">{error}</p>
            </div>
          )}

          <button
            type="submit"
            disabled={busy}
            className="mt-5 flex w-full items-center justify-center gap-2 bg-saffron-400 px-4 py-2.5 font-mono text-xs font-semibold uppercase tracking-[0.14em] text-ink-950 transition hover:bg-saffron-300 disabled:opacity-60"
          >
            {busy ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Fingerprint className="h-4 w-4" />
            )}
            {busy ? "Authenticating…" : "Sign in"}
          </button>

          <p className="mt-5 border-t border-ink-800 pt-4 text-center font-mono text-[10px] uppercase tracking-[0.14em] text-ink-600">
            Authorised personnel only. All activity is logged.
          </p>
        </form>

        <div className="mt-4 border border-ink-800 bg-ink-900/60 px-4 py-3">
          <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
            Development credentials
          </p>
          <p className="mt-1.5 text-xs leading-relaxed text-ink-400">
            The officer account is created when the backend starts. Its values
            are set by the{" "}
            <code className="font-mono text-[11px] text-saffron-300">
              ANALYST_SEED_USERNAME
            </code>{" "}
            and{" "}
            <code className="font-mono text-[11px] text-saffron-300">
              ANALYST_SEED_PASSWORD
            </code>{" "}
            settings in{" "}
            <code className="font-mono text-[11px] text-saffron-300">infra/.env</code>{" "}
            — type those settings&rsquo; <strong>values</strong>, not the setting
            names. The seeded username is{" "}
            <code className="font-mono text-[11px] text-saffron-300">analyst</code>.
            No password is stored in this client.
          </p>
        </div>
      </div>
    </div>
  );
}
