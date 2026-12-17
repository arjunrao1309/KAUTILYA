import { useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import {
  Files,
  LayoutDashboard,
  LogOut,
  Menu,
  Radar,
  ScrollText,
  Settings2,
  ShieldAlert,
  UserCog,
  Waves,
  X,
} from "lucide-react";
import { ADMIN_ROLE } from "@/lib/api";
import { useSession } from "@/auth/SessionContext";

const ANALYST_NAV = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/dossiers", label: "Dossiers", icon: Files, end: false },
  { to: "/flood", label: "Flood alerts", icon: Waves, end: false },
  { to: "/osint", label: "OSINT", icon: Radar, end: false },
];

// Administrators manage accounts, audit access and configuration — never the
// intelligence itself, so they get a deliberately different navigation.
const ADMIN_NAV = [
  { to: "/admin/accounts", label: "Accounts", icon: UserCog, end: false },
  { to: "/admin/audit", label: "Audit", icon: ScrollText, end: false },
  { to: "/admin/config", label: "Configuration", icon: Settings2, end: false },
];

function navClass({ isActive }: { isActive: boolean }): string {
  const base =
    "flex items-center gap-3 border-l-2 px-4 py-2.5 font-mono text-[11px] uppercase tracking-[0.14em] transition";
  return isActive
    ? `${base} border-saffron-400 bg-ink-800 text-saffron-300`
    : `${base} border-transparent text-ink-400 hover:border-ink-700 hover:text-ink-100`;
}

export default function AppShell() {
  const { analyst, signOut } = useSession();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);

  const isAdmin = analyst?.role === ADMIN_ROLE;
  const nav = isAdmin ? ADMIN_NAV : ANALYST_NAV;

  async function handleSignOut() {
    setOpen(false);
    await signOut();
    navigate("/login", { replace: true });
  }

  const sidebar = (
    <div className="flex h-full flex-col bg-ink-950">
      <div className="flex items-center gap-2.5 border-b border-ink-800 px-5 py-5">
        <ShieldAlert className="h-6 w-6 shrink-0 text-saffron-400" />
        <div className="min-w-0">
          <p className="font-display text-lg font-bold leading-none tracking-tight text-ink-50">
            KAUTILYA
          </p>
          <p className="mt-1 font-mono text-[9px] uppercase tracking-[0.24em] text-ink-500">
            {isAdmin ? "ATOIU · Administration" : "ATOIU · Analyst Workstation"}
          </p>
        </div>
      </div>

      <nav className="flex-1 overflow-y-auto py-3" aria-label="Primary">
        {nav.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={navClass}
              onClick={() => setOpen(false)}
            >
              <Icon className="h-4 w-4 shrink-0" />
              {item.label}
            </NavLink>
          );
        })}
      </nav>

      <div className="border-t border-ink-800 p-5">
        {analyst && (
          <div className="mb-4">
            <p className="truncate text-sm font-semibold text-ink-100">
              {analyst.display_name}
            </p>
            <p className="mt-1 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
              {analyst.role}
              {" · "}
              CLR {analyst.clearance}
            </p>
          </div>
        )}
        <button
          type="button"
          onClick={handleSignOut}
          className="flex w-full items-center justify-center gap-2 border border-ink-700 px-4 py-2.5 font-mono text-[11px] uppercase tracking-[0.14em] text-ink-200 transition hover:border-ink-500 hover:text-ink-50"
        >
          <LogOut className="h-4 w-4" />
          Sign out
        </button>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-ink-950 text-ink-100">
      {/* Desktop sidebar */}
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-60 border-r border-ink-800 lg:block">
        {sidebar}
      </aside>

      {/* Mobile top bar */}
      <header className="sticky top-0 z-40 flex items-center justify-between border-b border-ink-800 bg-ink-950 px-4 py-3 lg:hidden">
        <div className="flex items-center gap-2.5">
          <ShieldAlert className="h-5 w-5 text-saffron-400" />
          <span className="font-display text-base font-bold tracking-tight text-ink-50">
            KAUTILYA
          </span>
        </div>
        <button
          type="button"
          aria-label="Toggle menu"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
          className="text-ink-300"
        >
          {open ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
        </button>
      </header>

      {open && (
        <div className="fixed inset-0 top-[57px] z-30 lg:hidden">
          <div className="h-full w-72 max-w-[80%] border-r border-ink-800">{sidebar}</div>
        </div>
      )}

      {/* Main */}
      <main className="lg:pl-60">
        <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
          <Outlet />
        </div>
      </main>
    </div>
  );
}
