import { BrowserRouter, Navigate, Outlet, Route, Routes } from "react-router-dom";
import PublicLayout from "@/layouts/PublicLayout";
import HomePage from "@/pages/HomePage";
import RegisterPage from "@/pages/auth/RegisterPage";
import LoginPage from "@/pages/auth/LoginPage";
import DashboardPage from "@/pages/report/DashboardPage";
import NewReportPage from "@/pages/report/NewReportPage";
import ReportDetailPage from "@/pages/report/ReportDetailPage";
import { SessionProvider } from "@/auth/SessionContext";
import RequireCitizen from "@/auth/RequireCitizen";

function PublicRoutes() {
  return (
    <PublicLayout>
      <Outlet />
    </PublicLayout>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <SessionProvider>
        <Routes>
          <Route element={<PublicRoutes />}>
            <Route index element={<HomePage />} />

            <Route
              path="dashboard"
              element={
                <RequireCitizen>
                  <DashboardPage />
                </RequireCitizen>
              }
            />
            <Route
              path="reports/new"
              element={
                <RequireCitizen>
                  <NewReportPage />
                </RequireCitizen>
              }
            />
            <Route
              path="reports/:referenceCode"
              element={
                <RequireCitizen>
                  <ReportDetailPage />
                </RequireCitizen>
              }
            />
          </Route>

          <Route path="register" element={<RegisterPage />} />
          <Route path="login" element={<LoginPage />} />

          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </SessionProvider>
    </BrowserRouter>
  );
}
