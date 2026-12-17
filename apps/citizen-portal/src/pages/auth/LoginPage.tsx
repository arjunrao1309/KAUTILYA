import { useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ArrowLeft, ArrowRight, CircleAlert, LockKeyhole, ShieldCheck } from "lucide-react";
import { loginCitizen } from "@/lib/api";
import { useSession } from "@/auth/SessionContext";

const fieldClass =
  "mt-2 block w-full rounded-sm border border-zinc-300 bg-white px-4 py-3.5 text-[14px] text-zinc-900 outline-none transition placeholder:text-zinc-400 focus:border-zinc-900 focus:ring-2 focus:ring-zinc-900/5";

const labelClass =
  "text-[11px] font-semibold uppercase tracking-[0.12em] text-zinc-600";

export default function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { refresh } = useSession();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const redirectTo =
    (location.state as { from?: string } | null)?.from ?? "/dashboard";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setLoading(true);

    try {
      await loginCitizen(email.trim(), password);
      await refresh();
      navigate(redirectTo, { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="min-h-screen bg-[#f7f7f5] px-5 py-8 sm:px-8 sm:py-12">
      <div className="mx-auto max-w-[520px]">
        <div className="mb-9 flex items-center justify-between">
          <Link
            to="/"
            className="inline-flex items-center gap-2 text-xs text-zinc-500 transition hover:text-zinc-950"
          >
            <ArrowLeft size={15} />
            Back
          </Link>

          <div className="flex items-center gap-2 text-xs text-zinc-500">
            <LockKeyhole size={13} />
            Secure connection
          </div>
        </div>

        <div className="rounded-sm border border-zinc-200 bg-white px-6 py-8 shadow-[0_8px_35px_rgba(0,0,0,0.035)] sm:px-10 sm:py-10">
          {error && (
            <div
              role="alert"
              className="mb-7 flex items-start gap-3 border border-red-200 bg-red-50 p-4 text-sm leading-6 text-red-800"
            >
              <CircleAlert size={17} className="mt-0.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          <div className="mb-8">
            <div className="mb-5 flex h-11 w-11 items-center justify-center rounded-full bg-zinc-100">
              <ShieldCheck size={22} className="text-zinc-800" />
            </div>
            <h1 className="text-[30px] font-semibold tracking-tight text-zinc-950">
              Sign in
            </h1>
            <p className="mt-2 text-sm leading-6 text-zinc-500">
              Access your citizen account to file reports and track submissions.
            </p>
          </div>

          <form onSubmit={submit} className="space-y-5">
            <label className="block">
              <span className={labelClass}>Email address</span>
              <input
                className={fieldClass}
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                placeholder="name@example.com"
                autoComplete="email"
                required
              />
            </label>

            <label className="block">
              <span className={labelClass}>Password</span>
              <input
                className={fieldClass}
                type="password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                placeholder="Your password"
                autoComplete="current-password"
                required
              />
            </label>

            <button
              type="submit"
              disabled={loading}
              className="flex w-full items-center justify-center gap-2 rounded-sm bg-zinc-950 px-5 py-4 text-sm font-medium text-white transition hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {loading ? "Signing in..." : "Sign in"}
              {!loading && <ArrowRight size={16} />}
            </button>
          </form>

          <p className="mt-7 text-center text-sm text-zinc-500">
            New to KAUTILYA?{" "}
            <Link
              to="/register"
              className="font-semibold text-zinc-900 underline underline-offset-4"
            >
              Create an account
            </Link>
          </p>
        </div>

        <p className="mt-6 text-center text-[11px] text-zinc-400">
          Your information is processed through the connected account services.
        </p>
      </div>
    </main>
  );
}
