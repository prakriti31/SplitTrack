import { lazy, Suspense } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { useAuth } from "./context/AuthContext";

// Lazy-load pages so the initial bundle is small enough to be parsed before
// the user has finished typing their email on the login screen.
const Dashboard = lazy(() => import("./pages/Dashboard").then((m) => ({ default: m.Dashboard })));
const Expenses = lazy(() => import("./pages/Expenses").then((m) => ({ default: m.Expenses })));
const Groups = lazy(() => import("./pages/Groups").then((m) => ({ default: m.Groups })));
const Insights = lazy(() => import("./pages/Insights").then((m) => ({ default: m.Insights })));
const Login = lazy(() => import("./pages/Login").then((m) => ({ default: m.Login })));
const People = lazy(() => import("./pages/People").then((m) => ({ default: m.People })));
const Pricing = lazy(() => import("./pages/Pricing").then((m) => ({ default: m.Pricing })));
const Settings = lazy(() => import("./pages/Settings").then((m) => ({ default: m.Settings })));
const Signup = lazy(() => import("./pages/Signup").then((m) => ({ default: m.Signup })));
const VerifyEmail = lazy(() => import("./pages/VerifyEmail").then((m) => ({ default: m.VerifyEmail })));

function Protected({ children }: { children: JSX.Element }) {
  const { token } = useAuth();
  return token ? children : <Navigate to="/login" replace />;
}

function PageLoader() {
  return (
    <div className="auth-wrap" role="status" aria-live="polite" aria-label="Loading page">
      <div className="auth-card">Loading…</div>
    </div>
  );
}

export default function App() {
  return (
    <Suspense fallback={<PageLoader />}>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/signup" element={<Signup />} />
        <Route path="/verify-email" element={<VerifyEmail />} />
        <Route
          element={
            <Protected>
              <Layout />
            </Protected>
          }
        >
          <Route path="/" element={<Dashboard />} />
          <Route path="/expenses" element={<Expenses />} />
          <Route path="/people" element={<People />} />
          <Route path="/groups" element={<Groups />} />
          <Route path="/insights" element={<Insights />} />
          <Route path="/pricing" element={<Pricing />} />
          <Route path="/settings" element={<Settings />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Suspense>
  );
}
