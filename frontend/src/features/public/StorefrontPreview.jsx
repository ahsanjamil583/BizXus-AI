import { Link, Outlet, useLocation, useParams } from "react-router-dom";

import { useAuth } from "../../context/AuthContext.jsx";
import { storefrontPath } from "../../utils/storefrontPaths.js";
import { ReadOnlyPreviewNotice, StorefrontPreviewContext } from "./storefrontPreviewContext.jsx";
import { buildPublicSiteModel, PublicLoadingState, PublicUnavailableState, PublicWebsiteFrame, usePublicBusinessSite } from "./publicWebsiteShared.jsx";

export function StorefrontPreviewLayout() {
  const { isAuthReady, isAuthenticated, user } = useAuth();
  const location = useLocation();
  if (!isAuthReady) return <PublicLoadingState label="Checking preview access..." />;
  if (!isAuthenticated) return (
    <section className="space-y-4 p-6">
      <h1 className="text-2xl font-bold">Sign in to preview</h1>
      <p>Your owner or administrator session is required to view this private storefront.</p>
      <Link className="ui-btn-primary" to="/login" state={{ previewReturnTo: location.pathname }}>Sign in</Link>
    </section>
  );
  if (user?.accountType !== "business_owner") return <PublicUnavailableState title="Preview unavailable" error="Owner or administrator access is required." />;
  return <StorefrontPreviewContext.Provider value={true}><Outlet /></StorefrontPreviewContext.Provider>;
}

export function StorefrontPreviewActionPage() {
  const { tenantSlug } = useParams();
  const { business, items, isLoading, error } = usePublicBusinessSite(tenantSlug);
  if (isLoading) return <PublicLoadingState label="Loading private preview..." />;
  if (!business) return <PublicUnavailableState title="Preview unavailable" error={error || "This storefront cannot be previewed."} />;
  return <PublicWebsiteFrame business={business} siteModel={buildPublicSiteModel(business, items)}>
    <div className="mx-auto max-w-6xl space-y-4 px-5 py-10"><ReadOnlyPreviewNotice />
      <Link to={storefrontPath(business)}>Return to storefront preview</Link>
    </div>
  </PublicWebsiteFrame>;
}
