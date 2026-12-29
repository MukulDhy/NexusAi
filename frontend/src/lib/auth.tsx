import { createContext, useContext, type ReactNode } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./api";

export type Org = { id: string; name: string; slug: string; role: string; plan: string };
export type Me = {
  user: { id: string; email: string; full_name: string; email_verified: boolean; is_platform_admin: boolean };
  organizations: Org[];
  active_org_id: string | null;
};
export type OrgDetail = {
  id: string; name: string; plan: string; role: string; permissions: string[];
  settings: { web_research_enabled: boolean; suggestions_enabled: boolean; ai: Record<string, any>; data_retention_days?: number | null };
  available_models: string[]; model_defaults: Record<string, string>; ai_enabled: boolean; ai_source?: "personal" | "deployment" | null; web_research_available: boolean;
  features?: Record<string, boolean>;
};

type Ctx = { me?: Me; org?: OrgDetail; loading: boolean; can: (perm: string) => boolean; feature: (key: string) => boolean; refresh: () => Promise<void> };
const AuthContext = createContext<Ctx>({ loading: true, can: () => false, feature: () => true, refresh: async () => {} });

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const meQ = useQuery<Me | null>({
    queryKey: ["me"],
    queryFn: () => api.get<Me>("/v1/auth/me").catch((e) => (e.status === 401 ? null : Promise.reject(e))),
    staleTime: 60_000,
  });
  const orgQ = useQuery<OrgDetail>({
    queryKey: ["org", meQ.data?.active_org_id],
    queryFn: () => api.get<OrgDetail>("/v1/org"),
    enabled: !!meQ.data?.active_org_id,
    staleTime: 60_000,
    placeholderData: keepPreviousData, // avoid unmounting the whole app shell while switching workspaces
  });
  const value: Ctx = {
    me: meQ.data ?? undefined,
    org: meQ.data?.active_org_id ? orgQ.data : undefined,
    loading: meQ.isLoading || (!!meQ.data?.active_org_id && orgQ.isLoading),
    can: (p) => !!orgQ.data?.permissions.includes(p),
    // Effective admin feature switch; unknown/unloaded means on (the server still enforces).
    feature: (k) => orgQ.data?.features?.[k] !== false,
    refresh: async () => {
      await qc.invalidateQueries();
    },
  };
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export const useAuth = () => useContext(AuthContext);
