import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useRef } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { queryClient } from "../app/queryClient.js";
import { businessSetupOptions } from "../services/businessSetupApi.js";
import { useAuth } from "./AuthContext.jsx";
import { useTenant } from "./TenantContext.jsx";

const BusinessSetupContext = createContext(null);

const pages = {
  business: "/dashboard/business",
  catalog: "/dashboard/items",
  storefront: "/dashboard/public-website",
  launch: "/dashboard/modules",
};

export function setupPath(step, tenant) {
  const modules = tenant?.enabledModuleCodes;
  if (step === "storefront" && modules && !modules.includes("website_builder")) {
    return `${pages.launch}?setup=launch`;
  }
  const path = step === "catalog" && modules && !modules.includes("items") ? pages.launch : pages[step];
  return path ? `${path}?setup=${step}` : "/dashboard/public-website#publication";
}

export function BusinessSetupProvider({ children }) {
  const { user } = useAuth();
  const { selectedTenant } = useTenant();
  const ownerId = user?.id;
  const tenantId = !selectedTenant?.ownerUserId || selectedTenant.ownerUserId === ownerId ? selectedTenant?.id : undefined;
  const query = useQuery({
    ...businessSetupOptions(ownerId, tenantId),
    enabled: Boolean(ownerId && tenantId),
    refetchInterval: 30_000,
    refetchOnWindowFocus: true,
  });
  return <BusinessSetupContext.Provider value={query}>{children}</BusinessSetupContext.Provider>;
}

export function useBusinessSetup() {
  return useContext(BusinessSetupContext);
}

export function useSetupNavigation(step) {
  const query = useBusinessSetup();
  const { user } = useAuth();
  const { selectedTenant } = useTenant();
  const { key, search } = useLocation();
  const navigate = useNavigate();
  const currentTenant = useRef(selectedTenant?.id);
  const active = useRef(true);
  useEffect(() => {
    currentTenant.current = selectedTenant?.id;
  }, [selectedTenant?.id]);
  const routeKey = useRef(key);
  useEffect(() => {
    routeKey.current = key;
  }, [key]);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  const guided = new URLSearchParams(search).get("setup") === step;
  const showContinue = guided && (!query?.data?.readyForReview || step === "storefront");

  async function advance(tenant) {
    if (currentTenant.current && currentTenant.current !== tenant.id) return "";
    let status;
    try {
      const options = businessSetupOptions(user.id, tenant.id);
      status = await queryClient.fetchQuery(options);
    } catch {
      return "Your changes were saved, but we could not verify setup progress. Try continuing again.";
    }
    if (!active.current || routeKey.current !== key || (currentTenant.current && currentTenant.current !== tenant.id)) return "";
    const current = status.steps.find((entry) => entry.key === step);
    if (current && !current.complete) {
      const missing = current.missing.map(({ label, requirement }) => requirement || label).join(", ");
      return `Complete the remaining requirements before continuing. ${missing}`;
    }
    navigate(setupPath(status.nextStep, tenant));
    return "";
  }

  return { guided, showContinue, advance };
}
