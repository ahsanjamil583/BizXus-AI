import { queryClient } from "../app/queryClient.js";
import { apiClient } from "./apiClient.js";

export const businessSetupKey = ["business-setup"];

export function businessSetupOptions(ownerId, tenantId) {
  return {
    queryKey: [...businessSetupKey, tenantId, ownerId],
    queryFn: async ({ signal }) => {
      const response = await apiClient.get(`/tenants/${tenantId}/setup-status`, { signal });
      return response.data.data;
    },
    staleTime: 30_000,
    retry: (failures, error) => failures < 1 && ![401, 403, 404].includes(error.response?.status),
  };
}

export async function invalidateBusinessSetup(tenantId) {
  const filters = { queryKey: [...businessSetupKey, tenantId] };
  await queryClient.cancelQueries(filters);
  void queryClient.invalidateQueries(filters);
}
