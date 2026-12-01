import { createContext, useCallback, useContext, useLayoutEffect, useMemo, useRef, useState } from "react";

import { getTenantModules } from "../services/moduleApi.js";
import { useTenant } from "./TenantContext.jsx";

const ModuleContext = createContext(null);
const emptyList = [];

export function ModuleProvider({ children }) {
  const { selectedTenant } = useTenant();
  const tenantId = selectedTenant?.id;
  const [snapshot, setSnapshot] = useState(null);
  const requestNumber = useRef(0);
  const selectedId = useRef(tenantId);
  useLayoutEffect(() => {
    selectedId.current = tenantId;
  }, [tenantId]);
  const current = snapshot?.tenantId === tenantId ? snapshot : null;

  const refreshTenantModules = useCallback(async (id) => {
    if (id !== selectedId.current) return null;
    const request = ++requestNumber.current;
    if (!id) {
      setSnapshot(null);
      return null;
    }
    setSnapshot(previous => ({ ...(previous?.tenantId === id ? previous : null), tenantId: id, loading: true, error: false }));
    try {
      const data = await getTenantModules(id);
      if (request === requestNumber.current) {
        setSnapshot({ tenantId: id, modules: data.modules, enabled: data.tenant.enabledModuleCodes || emptyList });
      }
      return data;
    } catch (error) {
      if (request === requestNumber.current) {
        setSnapshot(previous => ({ ...previous, loading: false, error: true }));
      }
      throw error;
    }
  }, []);

  const enabledModules = current?.enabled || selectedTenant?.enabledModuleCodes || emptyList;
  const tenantModules = current?.modules || emptyList;
  const isLoadingModules = Boolean(tenantId && (!current || (current.loading && !current.modules)));
  const modulesLoadFailed = Boolean(current?.error);
  const value = useMemo(() => ({
    enabledModules,
    tenantModules,
    isLoadingModules,
    modulesLoadFailed,
    refreshTenantModules,
    hasModule: (code) => enabledModules.includes(code),
  }), [enabledModules, tenantModules, isLoadingModules, modulesLoadFailed, refreshTenantModules]);

  return <ModuleContext.Provider value={value}>{children}</ModuleContext.Provider>;
}

export function useModules() {
  return useContext(ModuleContext);
}
