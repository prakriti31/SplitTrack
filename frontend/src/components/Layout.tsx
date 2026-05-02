import {
  BadgeCheck,
  CreditCard,
  LayoutDashboard,
  LogOut,
  Menu,
  Receipt,
  Settings as SettingsIcon,
  Sparkles,
  Users,
  UsersRound,
  X,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { useProfile } from "../context/ProfileContext";
import { ProBadge } from "./ProBadge";

type NavItem = { to: string; label: string; Icon: LucideIcon; pro?: boolean };

export function Layout() {
  const { logout } = useAuth();
  const { profile, isPro } = useProfile();
  const nav = useNavigate();
  const location = useLocation();
  const [open, setOpen] = useState(false);

  // Close the drawer whenever the route changes or the window grows wide.
  useEffect(() => {
    setOpen(false);
  }, [location.pathname]);
  useEffect(() => {
    const onResize = () => {
      if (window.innerWidth > 900) setOpen(false);
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const links: NavItem[] = [
    { to: "/", label: "Dashboard", Icon: LayoutDashboard },
    { to: "/expenses", label: "Expenses", Icon: Receipt },
    { to: "/people", label: "People", Icon: Users },
    { to: "/groups", label: "Groups", Icon: UsersRound },
    { to: "/insights", label: "AI Insights", Icon: Sparkles, pro: true },
    { to: "/pricing", label: "Pricing", Icon: CreditCard },
    { to: "/settings", label: "Settings", Icon: SettingsIcon },
  ];

  const initials = (profile?.full_name || profile?.email || "?")
    .split(/\s+|@/)
    .filter(Boolean)
    .map((s) => s[0])
    .slice(0, 2)
    .join("")
    .toUpperCase();

  const active = links.find((l) => (l.to === "/" ? location.pathname === "/" : location.pathname.startsWith(l.to)));

  return (
    <div className="app-shell">
      {/* Mobile top bar */}
      <header className="topbar">
        <button
          className="icon-btn topbar-btn"
          aria-label="Menu"
          onClick={() => setOpen(true)}
        >
          <Menu size={20} />
        </button>
        <div className="brand compact">
          <span className="brand-mark" />
          <span className="brand-text">
            TrackSplit<strong>AI</strong>
          </span>
        </div>
        <div className="topbar-title">{active?.label ?? ""}</div>
      </header>

      {/* Drawer backdrop (mobile) */}
      {open && <div className="drawer-backdrop" onClick={() => setOpen(false)} />}

      <aside className={`sidebar ${open ? "is-open" : ""}`}>
        <div className="sidebar-top">
          <div className="brand big">
            <span className="brand-mark" />
            <span className="brand-text">
              TrackSplit<strong>AI</strong>
            </span>
          </div>
          <button
            className="icon-btn sidebar-close"
            aria-label="Close menu"
            onClick={() => setOpen(false)}
          >
            <X size={18} />
          </button>
        </div>

        <nav className="nav-list">
          {links.map(({ to, label, Icon, pro }) => (
            <NavLink
              key={to}
              to={to}
              end={to === "/"}
              className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
            >
              <Icon size={18} strokeWidth={2} className="nav-icon" />
              <span className="nav-label">{label}</span>
              {pro && isPro && <BadgeCheck size={14} className="nav-pro-check" />}
            </NavLink>
          ))}
        </nav>

        <div className="sidebar-foot">
          <div className="user-chip">
            <div className="avatar">{initials}</div>
            <div className="user-meta">
              <div className="user-name">
                {profile?.full_name || "You"}
                {isPro && <ProBadge />}
              </div>
              <div className="user-email">{profile?.email ?? ""}</div>
            </div>
          </div>
          <button
            className="btn btn-ghost logout-btn"
            onClick={() => {
              logout();
              nav("/login", { replace: true });
            }}
          >
            <LogOut size={14} strokeWidth={2} />
            Log out
          </button>
        </div>
      </aside>

      <main className="main">
        <Outlet />
      </main>
    </div>
  );
}
