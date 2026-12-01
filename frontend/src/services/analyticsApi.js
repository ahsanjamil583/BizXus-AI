import { apiClient } from "./apiClient.js";

export async function getAnalyticsSummary(tenantId, { signal } = {}) {
  const response = await apiClient.get(`/tenants/${tenantId}/analytics/summary`, { signal });
  return response.data.data;
}
