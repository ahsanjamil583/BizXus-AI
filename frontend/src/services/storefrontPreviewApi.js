import { apiClient } from "./apiClient.js";

const base = (slug) => `/storefront-preview/businesses/${encodeURIComponent(slug)}`;

export async function getPreviewBusiness(slug) {
  return (await apiClient.get(base(slug))).data.data;
}

export async function getPreviewItems(slug, params = {}) {
  const response = await apiClient.get(`${base(slug)}/items`, { params });
  return { items: response.data.data, meta: response.data.meta };
}

export async function getPreviewItem(slug, itemId) {
  return (await apiClient.get(`${base(slug)}/items/${encodeURIComponent(itemId)}`)).data.data;
}
