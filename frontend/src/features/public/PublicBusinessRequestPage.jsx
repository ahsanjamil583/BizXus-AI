import { useParams } from "react-router-dom";

import { buildPublicSiteModel, PublicLoadingState, PublicTransactionSection, PublicUnavailableState, PublicWebsiteFrame, usePublicBusinessSite } from "./publicWebsiteShared.jsx";

export function PublicBusinessRequestPage() {
  const { tenantSlug } = useParams();
  const { business, items, isLoading, error } = usePublicBusinessSite(tenantSlug, { limit: 100, allPages: true });

  if (isLoading) {
    return <PublicLoadingState label="Loading request page..." />;
  }

  if (error && !business) {
    return <PublicUnavailableState title="Business unavailable" error={error} />;
  }

  const siteModel = buildPublicSiteModel(business, items);

  return (
    <PublicWebsiteFrame business={business} currentPage="request" siteModel={siteModel}>
      <div className="mx-auto max-w-6xl space-y-8 px-5 py-10">
        <PublicTransactionSection
          business={business}
          tenantSlug={tenantSlug}
          items={items}
          preferBooking={siteModel.requestLabel === "Book Now"}
          theme={siteModel.theme}
          headline={siteModel.requestLabel === "Book Now" ? "Send a booking request" :
            siteModel.requestLabel === "Order Now" ? "Place an order or send a request" : "Send a request"}
          description={
            siteModel.canBook
              ? "Choose an offer to book or send a general inquiry."
              : "Choose an item or send a general inquiry."
          }
        />
      </div>
    </PublicWebsiteFrame>
  );
}
