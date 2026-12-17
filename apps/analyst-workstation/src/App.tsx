import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { SessionProvider, useSession } from "@/auth/SessionContext";
import RequireAnalyst from "@/auth/RequireAnalyst";
import RequireAdmin from "@/auth/RequireAdmin";
import AppShell from "@/components/AppShell";
import { ADMIN_ROLE } from "@/lib/api";
import LoginPage from "@/pages/LoginPage";
import OverviewPage from "@/pages/OverviewPage";
import DossiersPage from "@/pages/DossiersPage";
import DossierPage from "@/pages/DossierPage";
import FloodAlertsPage from "@/pages/FloodAlertsPage";
import OsintPage from "@/pages/OsintPage";
import AdminAccountsPage from "@/pages/AdminAccountsPage";
import AdminAuditPage from "@/pages/AdminAuditPage";
import AdminConfigPage from "@/pages/AdminConfigPage";

/** Sends administrators to their console and analysts to the situation overview. */
function HomeRoute() {
  const { analyst, ready } = useSession();
  if (!ready) return null;
  if (analyst?.role === ADMIN_ROLE) return <Navigate to="/admin/accounts" replace />;
  return <OverviewPage />;
}

export default function App() {
  return (
    <BrowserRouter>
      <SessionProvider>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route
            element={
              <RequireAnalyst>
                <AppShell />
              </RequireAnalyst>
            }
          >
            <Route path="/" element={<HomeRoute />} />
            <Route path="/dossiers" element={<DossiersPage />} />
            <Route path="/dossiers/:dossierId" element={<DossierPage />} />
            <Route path="/flood" element={<FloodAlertsPage />} />
            <Route path="/osint" element={<OsintPage />} />
            <Route
              path="/admin/accounts"
              element={
                <RequireAdmin>
                  <AdminAccountsPage />
                </RequireAdmin>
              }
            />
            <Route
              path="/admin/audit"
              element={
                <RequireAdmin>
                  <AdminAuditPage />
                </RequireAdmin>
              }
            />
            <Route
              path="/admin/config"
              element={
                <RequireAdmin>
                  <AdminConfigPage />
                </RequireAdmin>
              }
            />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </SessionProvider>
    </BrowserRouter>
  );
}
