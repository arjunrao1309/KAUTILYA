import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Menu, X } from "lucide-react";
import { NAV_LINKS } from "@/utils/constants";
import { useSession } from "@/auth/SessionContext";

export default function TopBar() {
  const [open, setOpen] = useState(false);
  const { citizen, signOut } = useSession();
  const location = useLocation();
  const navigate = useNavigate();

  const onHome = location.pathname === "/";
  const resolve = (href: string) => (onHome ? href : `/${href}`);

  async function handleSignOut() {
    setOpen(false);
    await signOut();
    navigate("/", { replace: true });
  }

  return (
    <header className="sticky top-0 z-40 border-b border-ink-800 bg-ink-950 text-ink-50">
      <div className="relative flex h-16 w-full items-center justify-center px-6">
        <nav className="hidden items-center gap-10 md:flex" aria-label="Primary">
          {NAV_LINKS.map((l) => (
            <a
              key={l.href}
              href={resolve(l.href)}
              className="font-mono text-xs uppercase tracking-[0.16em] text-ink-300 transition hover:text-white"
            >
              {l.label}
            </a>
          ))}
        </nav>

        <div className="absolute right-6 hidden items-center gap-5 md:flex">
          {citizen ? (
            <>
              <Link
                to="/dashboard"
                className="font-mono text-xs uppercase tracking-[0.14em] text-ink-200 transition hover:text-white"
              >
                Console
              </Link>
              <button
                type="button"
                onClick={handleSignOut}
                className="border border-saffron-400 bg-saffron-400 px-4 py-2 font-mono text-xs font-semibold uppercase tracking-[0.14em] text-ink-950 transition hover:bg-saffron-300"
              >
                Sign out
              </button>
            </>
          ) : (
            <>
              <Link
                to="/login"
                className="font-mono text-xs uppercase tracking-[0.14em] text-ink-200 transition hover:text-white"
              >
                Log in
              </Link>
              <Link
                to="/register"
                className="border border-saffron-400 bg-saffron-400 px-4 py-2 font-mono text-xs font-semibold uppercase tracking-[0.14em] text-ink-950 transition hover:bg-saffron-300"
              >
                Register
              </Link>
            </>
          )}
        </div>

        <button
          type="button"
          className="ml-auto md:hidden"
          aria-label="Toggle menu"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {open ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
        </button>
      </div>

      {open && (
        <nav className="border-t border-ink-800 bg-ink-950 px-6 pb-6 md:hidden" aria-label="Mobile">
          <ul className="divide-y divide-ink-800 pt-2">
            {NAV_LINKS.map((l) => (
              <li key={l.href}>
                <a
                  href={resolve(l.href)}
                  onClick={() => setOpen(false)}
                  className="block py-3 font-mono text-xs uppercase tracking-[0.16em] text-ink-200 hover:text-white"
                >
                  {l.label}
                </a>
              </li>
            ))}
          </ul>
          <div className="mt-4 grid grid-cols-2 gap-3">
            {citizen ? (
              <>
                <Link
                  to="/dashboard"
                  onClick={() => setOpen(false)}
                  className="border border-ink-700 py-2.5 text-center font-mono text-xs uppercase tracking-widest text-white"
                >
                  Console
                </Link>
                <button
                  type="button"
                  onClick={handleSignOut}
                  className="bg-saffron-400 py-2.5 text-center font-mono text-xs font-semibold uppercase tracking-widest text-ink-950"
                >
                  Sign out
                </button>
              </>
            ) : (
              <>
                <Link
                  to="/login"
                  onClick={() => setOpen(false)}
                  className="border border-ink-700 py-2.5 text-center font-mono text-xs uppercase tracking-widest text-white"
                >
                  Log in
                </Link>
                <Link
                  to="/register"
                  onClick={() => setOpen(false)}
                  className="bg-saffron-400 py-2.5 text-center font-mono text-xs font-semibold uppercase tracking-widest text-ink-950"
                >
                  Register
                </Link>
              </>
            )}
          </div>
        </nav>
      )}
    </header>
  );
}
