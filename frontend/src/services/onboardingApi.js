import { invalidateBusinessSetup } from "./businessSetupApi.js";
import { apiClient } from "./apiClient.js";

export async function getLaunchStatus(tenantId) {
  const response = await apiClient.get(`/tenants/${tenantId}/launch/status`);
  return response.data.data;
}

export async function finalizeLaunch(tenantId, payload) {
  const response = await apiClient.post(`/tenants/${tenantId}/launch/finalize`, payload);
  await invalidateBusinessSetup(tenantId);
  return response.data.data;
}
