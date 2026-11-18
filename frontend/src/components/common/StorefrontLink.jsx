import { isPublicStorefront, openStorefrontPreview, storefrontEntryPath } from "../../utils/storefrontPaths.js";

export function StorefrontLink({ tenant, children, className, title, ...props }) {
  const live = isPublicStorefront(tenant);
  const href = storefrontEntryPath(tenant);
  function openPreview(event) {
    if (!live && (event.button === 0 || event.button === 1)) {
      event.preventDefault();
      openStorefrontPreview(href);
    }
  }
  return (
    <a {...props} className={className} href={href} target="_blank" rel="noopener noreferrer"
      title={title || (live ? "View live store" : "Open private storefront preview")}
      onClick={openPreview} onAuxClick={openPreview}>
      {children || (live ? "View live store" : "Preview store")}
    </a>
  );
}
