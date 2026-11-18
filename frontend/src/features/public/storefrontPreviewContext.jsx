import { createContext, useContext } from "react";

export const StorefrontPreviewContext = createContext(false);
export const useStorefrontPreview = () => useContext(StorefrontPreviewContext);

export function ReadOnlyPreviewNotice() {
  return <aside className="rounded-2xl border border-amber-200 bg-amber-50 p-5 text-sm text-amber-950">
    <strong>Read-only preview</strong>
    <p className="mt-2">Orders, bookings, payments, WhatsApp actions, and AI chat are disabled in preview.</p>
  </aside>;
}
