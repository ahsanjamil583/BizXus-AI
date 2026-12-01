import { QueryClientProvider } from "@tanstack/react-query";

import { queryClient } from "./queryClient.js";

import { AuthProvider } from "../context/AuthContext.jsx";
import { CustomerProvider } from "../context/CustomerContext.jsx";
import { ModuleProvider } from "../context/ModuleContext.jsx";
import { TenantProvider } from "../context/TenantContext.jsx";

export function AppProviders({ children }) {
  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <CustomerProvider>
          <TenantProvider>
            <ModuleProvider>{children}</ModuleProvider>
          </TenantProvider>
        </CustomerProvider>
      </AuthProvider>
    </QueryClientProvider>
  );
}
