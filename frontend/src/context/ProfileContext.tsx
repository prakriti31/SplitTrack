import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, type Profile } from "../api";
import { useAuth } from "./AuthContext";

type Ctx = {
  profile: Profile | null;
  reload: () => Promise<void>;
  isPro: boolean;
};

const ProfileCtx = createContext<Ctx | null>(null);

export function ProfileProvider({ children }: { children: React.ReactNode }) {
  const { token } = useAuth();
  const [profile, setProfile] = useState<Profile | null>(null);

  const reload = useCallback(async () => {
    if (!token) {
      setProfile(null);
      return;
    }
    try {
      const p = await api<Profile>("/api/users/me", { token });
      setProfile(p);
    } catch {
      setProfile(null);
    }
  }, [token]);

  useEffect(() => {
    reload();
    const t = setInterval(reload, 30000);
    return () => clearInterval(t);
  }, [reload]);

  return (
    <ProfileCtx.Provider value={{ profile, reload, isPro: Boolean(profile?.is_pro) }}>
      {children}
    </ProfileCtx.Provider>
  );
}

export function useProfile(): Ctx {
  const ctx = useContext(ProfileCtx);
  if (!ctx) throw new Error("useProfile must be used inside ProfileProvider");
  return ctx;
}
