import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api } from "./api.js";

const Ctx = createContext(null);
export const useAuth = () => useContext(Ctx);

export function AuthProvider({ children }) {
  const [state, setState] = useState({ loading: true, user: null, people: [] });
  const refresh = useCallback(async () => {
    try {
      const d = await api("/api/auth/me");
      setState({ loading: false, user: d.user, people: d.people || [] });
    } catch { setState({ loading: false, user: null, people: [] }); }
  }, []);
  useEffect(() => { refresh(); }, [refresh]);
  const logout = async () => { await api("/api/auth/logout", { method: "POST" }); refresh(); };
  return <Ctx.Provider value={{ ...state, refresh, logout }}>{children}</Ctx.Provider>;
}
