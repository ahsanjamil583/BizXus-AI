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
  const { business, items, meta, isLoading, error, loadItems } = usePublicBusinessSite(tenantSlug, { limit: 100, allPages: true });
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
  const showServices = siteModel.serviceLed || location.pathname.endsWith("/services");

  return (
    <PublicWebsiteFrame business={business} currentPage="catalog" siteModel={siteModel}>
      <div className="mx-auto max-w-6xl space-y-8 px-5 py-10">
        {error ? <p role="alert" className="rounded-2xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">{error}</p> : null}
        {showServices ? (
          <ServiceSection items={siteModel.services.length ? siteModel.services : items} tenantSlug={tenantSlug} theme={siteModel.theme} rowBatch={4} />
        ) : null}
        <CatalogSection
          rowBatch={4}
          items={showServices ? siteModel.products : siteModel.products.length ? siteModel.products : items}
          meta={meta}
          search={search}
          searchItems={searchItems}
          setSearch={setSearch}
          tenantSlug={tenantSlug}
          theme={siteModel.theme}
          title={siteModel.serviceLed ? "Products and packages" : siteModel.catalogLabel}
        />
      </div>
    </PublicWebsiteFrame>
  );
}
