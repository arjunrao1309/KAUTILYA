import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Loader2, Plus, Save, ShieldAlert, ShieldCheck, UserCog, X } from "lucide-react";
import {
  createAccount,
  listAccounts,
  updateAccount,
  formatDateTime,
  type Account,
  type AccountUpdate,
} from "@/lib/api";
import { EmptyState, Label, Panel } from "@/components/ui";

const ROLES = ["analyst", "senior_analyst", "administrator", "auditor"];

const EMPTY_CREATE = {
  username: "",
  display_name: "",
  password: "",
  role: "analyst",
  clearance: 3,
  jurisdiction: "",
};

export default function AdminAccountsPage() {
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [form, setForm] = useState({ ...EMPTY_CREATE });
  const [creating, setCreating] = useState(false);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [edit, setEdit] = useState<AccountUpdate & { jurisdiction?: string | null }>({});
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await listAccounts();
      setAccounts(data.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load accounts.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleCreate(event: FormEvent) {
    event.preventDefault();
    setCreating(true);
    setError(null);
    setNotice(null);
    try {
      await createAccount({
        username: form.username.trim(),
        display_name: form.display_name.trim(),
        password: form.password,
        role: form.role,
        clearance: Number(form.clearance),
        jurisdiction: form.jurisdiction.trim() || null,
      });
      setNotice(`Account '${form.username.trim()}' created.`);
      setForm({ ...EMPTY_CREATE });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the account.");
    } finally {
      setCreating(false);
    }
  }

  function startEdit(account: Account) {
    setEditingId(account.id);
    setEdit({
      display_name: account.display_name,
      role: account.role,
      clearance: account.clearance,
      jurisdiction: account.jurisdiction,
      is_active: account.is_active,
      password: "",
    });
    setError(null);
    setNotice(null);
  }

  async function saveEdit(accountId: string) {
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const payload: AccountUpdate = {
        display_name: edit.display_name,
        role: edit.role,
        clearance: edit.clearance,
        jurisdiction: edit.jurisdiction || null,
        is_active: edit.is_active,
      };
      if (edit.password) payload.password = edit.password;
      await updateAccount(accountId, payload);
      setNotice("Account updated.");
      setEditingId(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update the account.");
    } finally {
      setSaving(false);
    }
  }

  async function toggleActive(account: Account) {
    setError(null);
    setNotice(null);
    try {
      await updateAccount(account.id, { is_active: !account.is_active });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not change account state.");
    }
  }

  const fieldClass =
    "w-full border border-ink-700 bg-ink-950 px-2.5 py-2 font-mono text-xs text-ink-100 placeholder:text-ink-600 focus:border-saffron-500 focus:outline-none";

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-ink-800 pb-4">
        <div>
          <p className="font-mono text-[10px] uppercase tracking-[0.24em] text-ink-500">
            ATOIU · Administration
          </p>
          <h1 className="mt-1.5 font-display text-2xl font-bold text-ink-50">Account Management</h1>
        </div>
        <span className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
          <UserCog className="h-3.5 w-3.5" />
          {accounts.length} accounts
        </span>
      </header>

      {error && (
        <div className="flex items-start gap-2 border border-red-500/60 bg-red-500/10 px-3 py-2.5">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
          <p className="font-mono text-[11px] leading-relaxed text-red-300">{error}</p>
        </div>
      )}
      {notice && (
        <div className="flex items-start gap-2 border border-green-500/50 bg-green-500/10 px-3 py-2.5">
          <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-green-400" />
          <p className="font-mono text-[11px] leading-relaxed text-green-300">{notice}</p>
        </div>
      )}

      <Panel title="Create officer account" bodyClassName="p-5">
        <form onSubmit={handleCreate} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <label className="block">
            <Label>Username</Label>
            <input
              required
              value={form.username}
              onChange={(e) => setForm({ ...form, username: e.target.value })}
              className={`mt-1 ${fieldClass}`}
              placeholder="j.doe"
            />
          </label>
          <label className="block">
            <Label>Display name</Label>
            <input
              required
              value={form.display_name}
              onChange={(e) => setForm({ ...form, display_name: e.target.value })}
              className={`mt-1 ${fieldClass}`}
              placeholder="J. Doe"
            />
          </label>
          <label className="block">
            <Label>Temporary password</Label>
            <input
              required
              type="password"
              minLength={8}
              value={form.password}
              onChange={(e) => setForm({ ...form, password: e.target.value })}
              className={`mt-1 ${fieldClass}`}
              placeholder="min 8 characters"
            />
          </label>
          <label className="block">
            <Label>Role</Label>
            <select
              value={form.role}
              onChange={(e) => setForm({ ...form, role: e.target.value })}
              className={`mt-1 ${fieldClass}`}
            >
              {ROLES.map((role) => (
                <option key={role} value={role}>
                  {role}
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <Label>Clearance (0–5)</Label>
            <input
              type="number"
              min={0}
              max={5}
              value={form.clearance}
              onChange={(e) => setForm({ ...form, clearance: Number(e.target.value) })}
              className={`mt-1 ${fieldClass}`}
            />
          </label>
          <label className="block">
            <Label>Jurisdiction</Label>
            <input
              value={form.jurisdiction}
              onChange={(e) => setForm({ ...form, jurisdiction: e.target.value })}
              className={`mt-1 ${fieldClass}`}
              placeholder="optional"
            />
          </label>
          <div className="sm:col-span-2 lg:col-span-3">
            <button
              type="submit"
              disabled={creating}
              className="flex items-center gap-1.5 bg-saffron-400 px-4 py-2 font-mono text-xs font-semibold uppercase tracking-[0.14em] text-ink-950 transition hover:bg-saffron-300 disabled:opacity-60"
            >
              {creating ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}
              Create account
            </button>
          </div>
        </form>
      </Panel>

      <Panel title="Officer accounts" bodyClassName="p-0">
        {loading ? (
          <div className="flex items-center gap-3 p-5 text-ink-400">
            <Loader2 className="h-4 w-4 animate-spin text-saffron-400" />
            <span className="font-mono text-[11px] uppercase tracking-[0.16em]">Loading accounts…</span>
          </div>
        ) : accounts.length === 0 ? (
          <div className="p-5">
            <EmptyState message="No officer accounts exist yet." />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[48rem] border-collapse text-left">
              <thead>
                <tr className="border-b border-ink-800">
                  {["Username", "Display name", "Role", "Clearance", "Jurisdiction", "State", "Created", ""].map(
                    (h) => (
                      <th
                        key={h}
                        className="px-5 py-2.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-500"
                      >
                        {h}
                      </th>
                    ),
                  )}
                </tr>
              </thead>
              <tbody>
                {accounts.map((account) =>
                  editingId === account.id ? (
                    <tr key={account.id} className="border-b border-ink-800 bg-ink-950/40">
                      <td className="px-5 py-3 font-mono text-xs text-saffron-300">{account.username}</td>
                      <td className="px-5 py-3">
                        <input
                          value={edit.display_name ?? ""}
                          onChange={(e) => setEdit({ ...edit, display_name: e.target.value })}
                          className={fieldClass}
                        />
                      </td>
                      <td className="px-5 py-3">
                        <select
                          value={edit.role ?? ""}
                          onChange={(e) => setEdit({ ...edit, role: e.target.value })}
                          className={fieldClass}
                        >
                          {ROLES.map((role) => (
                            <option key={role} value={role}>
                              {role}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="px-5 py-3">
                        <input
                          type="number"
                          min={0}
                          max={5}
                          value={edit.clearance ?? 0}
                          onChange={(e) => setEdit({ ...edit, clearance: Number(e.target.value) })}
                          className={fieldClass}
                        />
                      </td>
                      <td className="px-5 py-3">
                        <input
                          value={edit.jurisdiction ?? ""}
                          onChange={(e) => setEdit({ ...edit, jurisdiction: e.target.value })}
                          className={fieldClass}
                        />
                      </td>
                      <td className="px-5 py-3">
                        <select
                          value={edit.is_active ? "active" : "inactive"}
                          onChange={(e) => setEdit({ ...edit, is_active: e.target.value === "active" })}
                          className={fieldClass}
                        >
                          <option value="active">active</option>
                          <option value="inactive">inactive</option>
                        </select>
                      </td>
                      <td className="px-5 py-3">
                        <input
                          type="password"
                          value={edit.password ?? ""}
                          onChange={(e) => setEdit({ ...edit, password: e.target.value })}
                          placeholder="reset password"
                          className={fieldClass}
                        />
                      </td>
                      <td className="px-5 py-3">
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            disabled={saving}
                            onClick={() => saveEdit(account.id)}
                            className="flex items-center gap-1.5 border border-green-500/60 px-2.5 py-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-green-400 transition hover:bg-green-500/10 disabled:opacity-60"
                          >
                            {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                            Save
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditingId(null)}
                            className="border border-ink-700 px-2.5 py-1.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-300 transition hover:border-ink-500"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  ) : (
                    <tr key={account.id} className="border-b border-ink-800 last:border-b-0">
                      <td className="px-5 py-3 font-mono text-xs text-saffron-300">{account.username}</td>
                      <td className="px-5 py-3 text-sm text-ink-100">{account.display_name}</td>
                      <td className="px-5 py-3 font-mono text-[11px] text-ink-400">{account.role}</td>
                      <td className="px-5 py-3 font-mono text-[11px] text-ink-400">{account.clearance}</td>
                      <td className="px-5 py-3 font-mono text-[11px] text-ink-400">
                        {account.jurisdiction ?? "—"}
                      </td>
                      <td className="px-5 py-3">
                        <span
                          className={`inline-flex items-center rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] ${
                            account.is_active
                              ? "border-green-500/60 bg-green-500/10 text-green-300"
                              : "border-red-500/60 bg-red-500/10 text-red-300"
                          }`}
                        >
                          {account.is_active ? "active" : "inactive"}
                        </span>
                      </td>
                      <td className="px-5 py-3 font-mono text-[11px] text-ink-500">
                        {formatDateTime(account.created_at)}
                      </td>
                      <td className="px-5 py-3">
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => startEdit(account)}
                            className="border border-ink-700 px-2.5 py-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-300 transition hover:border-saffron-500 hover:text-saffron-300"
                          >
                            Edit
                          </button>
                          <button
                            type="button"
                            onClick={() => toggleActive(account)}
                            className={`border px-2.5 py-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] transition ${
                              account.is_active
                                ? "border-red-500/60 text-red-400 hover:bg-red-500/10"
                                : "border-green-500/60 text-green-400 hover:bg-green-500/10"
                            }`}
                          >
                            {account.is_active ? "Disable" : "Enable"}
                          </button>
                        </div>
                      </td>
                    </tr>
                  ),
                )}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  );
}
