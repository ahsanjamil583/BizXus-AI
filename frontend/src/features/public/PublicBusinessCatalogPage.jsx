import { useState } from "react";
import { useLocation, useParams } from "react-router-dom";

import {
  buildPublicSiteModel,
  CatalogSection,
  PublicLoadingState,
  PublicUnavailableState,
  PublicWebsiteFrame,
  ServiceSection,
  usePublicBusinessSite,
} from "./publicWebsiteShared.jsx";

export function PublicBusinessCatalogPage() {
  const location = useLocation();
  const { tenantSlug } = useParams();
  const { business, items, isLoading, error, loadItems } = usePublicBusinessSite(tenantSlug, { limit: 100, allPages: true });
  const [search, setSearch] = useState("");

  async function searchItems(event) {
    event.preventDefault();
    // A failed search used to be an unhandled rejection with nothing on screen.
    try {
      await loadItems({ search });
    } catch {
      // loadItems owns the error state; this only stops the rejection escaping.
    }
  }

  if (isLoading) {
    return <PublicLoadingState label="Loading public offers..." />;
  }

  if (error && !business) {
    return <PublicUnavailableState title="Business unavailable" error={error} />;
  }

  const siteModel = buildPublicSiteModel(business, items);
  const showEmptyServices = !siteModel.services.length && location.pathname.endsWith("/services");
  const merchandiseLabel = siteModel.catalogLabel === "Menu" ? "Menu" : siteModel.merchandiseLabel;

  return (
    <PublicWebsiteFrame business={business} currentPage="catalog" siteModel={siteModel}>
      <div className="mx-auto max-w-6xl space-y-8 px-5 py-10">
        {error ? <p role="alert" className="rounded-2xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">{error}</p> : null}
        {siteModel.services.length ? (
          <ServiceSection items={siteModel.services} tenantSlug={tenantSlug} theme={siteModel.theme} rowBatch={4} />
        ) : null}
        {showEmptyServices ? (
          <p className="rounded-2xl border border-line bg-white p-4 text-sm text-muted">No services to show.</p>
        ) : null}
        <CatalogSection
          rowBatch={4}
          items={siteModel.merchandise}
          meta={{ total: siteModel.merchandise.length }}
          search={search}
          searchItems={searchItems}
          setSearch={setSearch}
          tenantSlug={tenantSlug}
          theme={siteModel.theme}
          title={merchandiseLabel}
        />
      </div>
    </PublicWebsiteFrame>
  );
}
