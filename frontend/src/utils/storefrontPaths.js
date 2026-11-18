export function isPublicStorefront(business) {
  return business?.status === "active" && business?.websiteStatus === "published" && business?.settings?.publicVisibility === true;
}

export function storefrontPath(business, suffix = "", preview = business?.previewMode === true) {
  const slug = typeof business === "string" ? business : business?.slug;
  return `${preview ? "/preview" : ""}/businesses/${encodeURIComponent(slug || "")}${suffix}`;
}

export function storefrontEntryPath(business) {
  return storefrontPath(business, "", !isPublicStorefront(business));
}

export function previewReturnPath(path) {
  return typeof path === "string" && /^\/preview\/businesses\/[a-z0-9]+(?:-[a-z0-9]+)*(?:\/(?:items(?:\/[a-f0-9]{24})?|services|about|contact|request|chat))?$/.test(path) ? path : null;
}

export function openStorefrontPreview(href, hostWindow = window) {
  const target = new URL(href, hostWindow.location.origin);
  if (target.origin !== hostWindow.location.origin || target.username || target.password || target.search || target.hash || !previewReturnPath(target.pathname)) return false;
  // Native same-origin window creation copies sessionStorage to the new tab. Open
  // blank synchronously during the click, then disown the opener before navigating.
  // No credentials in URLs/messages/localStorage and no retained reverse-tab access.
  const tab = hostWindow.open("about:blank", "_blank");
  if (!tab) {
    hostWindow.location.assign(target.href); // Popup blocked: same-tab auth survives.
    return true;
  }
  tab.opener = null;
  tab.location.replace(target.href);
  return true;
}
