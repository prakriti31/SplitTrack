import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, type TokenPair } from "../api";

type AuthState = {
  token: string | null;
  refreshToken: string | null;
  login: (email: string, password: string) => Promise<void>;
  signup: (email: string, password: string, fullName?: string) => Promise<void>;
  logout: () => void;
};

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(() => localStorage.getItem("ts.access"));
  const [refreshToken, setRefreshToken] = useState<string | null>(() =>
    localStorage.getItem("ts.refresh"),
  );

  useEffect(() => {
    if (token) localStorage.setItem("ts.access", token);
    else localStorage.removeItem("ts.access");
  }, [token]);

  useEffect(() => {
    if (refreshToken) localStorage.setItem("ts.refresh", refreshToken);
    else localStorage.removeItem("ts.refresh");
  }, [refreshToken]);

  const login = useCallback(async (email: string, password: string) => {
    const res = await api<TokenPair>("/api/auth/login", {
      method: "POST",
      json: { email, password },
    });
    setToken(res.access_token);
    setRefreshToken(res.refresh_token);
  }, []);

  const signup = useCallback(async (email: string, password: string, fullName?: string) => {
    const res = await api<TokenPair>("/api/auth/signup", {
      method: "POST",
      json: { email, password, full_name: fullName },
    });
    setToken(res.access_token);
    setRefreshToken(res.refresh_token);
  }, []);

  const logout = useCallback(() => {
    setToken(null);
    setRefreshToken(null);
  }, []);

  const value = useMemo(
    () => ({ token, refreshToken, login, signup, logout }),
    [token, refreshToken, login, signup, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
