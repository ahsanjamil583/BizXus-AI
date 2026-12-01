import { invalidateBusinessSetup } from "./businessSetupApi.js";
import { apiClient } from "./apiClient.js";

export async function createTenant(payload) {
  const response = await apiClient.post("/tenants", payload);
  return response.data.data;
}

export async function getMyTenants() {
  const response = await apiClient.get("/tenants/my");
  return response.data.data;
}

export async function getTenant(tenantId) {
  const response = await apiClient.get(`/tenants/${tenantId}`);
  return response.data.data;
}

export async function updateTenant(tenantId, payload) {
  const response = await apiClient.put(`/tenants/${tenantId}`, payload);
  await invalidateBusinessSetup(tenantId);
  return response.data.data;
}

export async function publishTenant(tenantId) {
  const response = await apiClient.post(`/tenants/${tenantId}/publish`);
  await invalidateBusinessSetup(tenantId);
  return response.data.data;
}

export async function unpublishTenant(tenantId) {
  const response = await apiClient.post(`/tenants/${tenantId}/unpublish`);
  await invalidateBusinessSetup(tenantId);
  return response.data.data;
}
