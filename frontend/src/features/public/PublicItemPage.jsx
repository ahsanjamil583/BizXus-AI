import { ProductImage } from "../../components/common/ProductImage.jsx";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { WhatsAppAgentCta, WhatsAppAgentInfo } from "../../components/whatsapp/WhatsAppAgentCta.jsx";
import { getPublicBusiness, getPublicItem, resolveUploadUrl } from "../../services/publicWebsiteApi.js";
import { buildPublicSiteModel, PublicLoadingState, PublicTransactionSection, PublicUnavailableState, PublicWebsiteFrame } from "./publicWebsiteShared.jsx";
import { CustomFieldValues } from "../../components/dynamic/CustomFieldValues.jsx";
import { getApiErrorMessage } from "../../services/apiError.js";
import { getPreviewBusiness, getPreviewItem } from "../../services/storefrontPreviewApi.js";
import { ReadOnlyPreviewNotice, useStorefrontPreview } from "./storefrontPreviewContext.jsx";

export function PublicItemPage() {
  const { tenantSlug, itemId } = useParams();
  return <PublicItemContent key={JSON.stringify([tenantSlug, itemId])} tenantSlug={tenantSlug} itemId={itemId} />;
}

function PublicItemContent({ tenantSlug, itemId }) {
  const isPreview = useStorefrontPreview();
  const [business, setBusiness] = useState(null);
  const [item, setItem] = useState(null);
  const [error, setError] = useState("");
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    async function load() {
      setIsLoading(true);
      setError("");
      setBusiness(null);
      setItem(null);
      try {
        const [businessData, itemData] = await Promise.all([
          (isPreview ? getPreviewBusiness : getPublicBusiness)(tenantSlug),
          (isPreview ? getPreviewItem : getPublicItem)(tenantSlug, itemId),
        ]);
        setBusiness(businessData);
        setItem(itemData);
      } catch (requestError) {
        setError(getApiErrorMessage(requestError, "Item unavailable."));
      } finally {
        setIsLoading(false);
      }
    }
    load();
  }, [isPreview, tenantSlug, itemId]);

  if (isLoading) return <PublicLoadingState label="Loading item..." />;
  if (error && !item) {
    return <PublicUnavailableState title="Item unavailable" error={error} />;
  }

  const siteModel = buildPublicSiteModel(business, item ? [item] : []);

  return (
    <PublicWebsiteFrame business={business} currentPage="catalog" siteModel={siteModel}>
      <section style={{ background: siteModel.theme.background }}>
        <div className="mx-auto grid max-w-6xl gap-8 px-5 py-10 lg:grid-cols-[1fr_420px]">
          <div>
            <Link className="text-sm font-semibold" style={{ color: siteModel.theme.accent }} to={siteModel.catalogPath}>
              Back to {siteModel.catalogLabel}
            </Link>
            {item.images?.[0]?.url ? (
              <ProductImage alt="" className="mt-5 h-80 w-full rounded-[28px] object-cover shadow-card" src={resolveUploadUrl(item.images[0].url)} />
            ) : (
              <div className="mt-5 h-80 rounded-[28px]" style={{ background: `linear-gradient(135deg, ${siteModel.theme.accent}18, ${siteModel.theme.secondary}12)` }} />
            )}
            <p className="mt-6 text-sm font-semibold uppercase tracking-wide" style={{ color: siteModel.theme.accent }}>{item.itemType === "package" ? "Bundle" : item.itemType?.replace("_", " ")}</p>
            <h1 className="mt-2 text-4xl font-semibold text-ink">{item.name}</h1>
            <p className="mt-4 text-base leading-7 text-muted">{item.description || "No description added."}</p>
            {item.customFieldDetails?.length ? (
              <div className="mt-5"><CustomFieldValues entries={item.customFieldDetails} /></div>
            ) : null}
            <div className="mt-5 text-2xl font-semibold text-ink">{item.currency} {item.price}</div>
            {item.serviceDetails?.durationMinutes ? (
              <div className="mt-3 text-sm text-muted">
                {item.serviceDetails.durationMinutes} minute service
                {item.serviceDetails.bufferMinutes ? ` + ${item.serviceDetails.bufferMinutes} minute buffer` : ""}
              </div>
            ) : null}
          </div>
          {isPreview ? <ReadOnlyPreviewNotice /> : <div className="space-y-3">
            <PublicTransactionSection
              tenantSlug={tenantSlug} business={business} items={[item]} initialItemId={item.id}
              theme={siteModel.theme} headline="Request this item" description="Choose your options and provide your contact details."
              compact
            />
            <WhatsAppAgentCta
              agent={business.whatsappAgent}
              className="w-full"
              message={`Hello, I found your business on BizXusAI and I want to ask about ${item.name}.`}
              themeColor="#16a34a"
            />
            <WhatsAppAgentInfo agent={business.whatsappAgent} />
          </div>}
        </div>
      </section>
    </PublicWebsiteFrame>
  );
}
