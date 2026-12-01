import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";

import { GuestChatPaymentPanel } from "../../components/chat/GuestChatPaymentPanel.jsx";
import { getGuestChatPayment, forgetGuestChatPayment } from "../../utils/chatPayment.js";
import { syncPublicStripeCheckout } from "../../services/publicWebsiteApi.js";
import {
  buildPublicSiteModel,
  CatalogSection,
  ContactSection,
  HeroSection,
  HighlightSection,
  PublicLoadingState,
  PublicUnavailableState,
  PublicWebsiteFrame,
  ServiceSection,
  TestimonialsSection,
  FaqSection,
  usePublicBusinessSite,
} from "./publicWebsiteShared.jsx";
import { getApiErrorMessage } from "../../services/apiError.js";
import { storefrontPath } from "../../utils/storefrontPaths.js";
import { useStorefrontPreview } from "./storefrontPreviewContext.jsx";

export function PublicBusinessPage() {
  const isPreview = useStorefrontPreview();
  const { tenantSlug } = useParams();
  const location = useLocation();
  const { business, items, isLoading, error } = usePublicBusinessSite(tenantSlug, { limit: 3, featured: true });
  const [paymentMessage, setPaymentMessage] = useState("");
  const [paymentError, setPaymentError] = useState("");
  const syncedReturnRef = useRef("");
  const [pendingPayment, setPendingPayment] = useState(null);

  useEffect(() => {
    if (isPreview) return;
    const params = new URLSearchParams(location.search);
    const saved = getGuestChatPayment(tenantSlug);
    setPendingPayment(saved && saved.id === params.get("order") ? saved : null);
    if (params.get("payment") === "stripe_success") {
      const transactionId = params.get("order") || "";
      const sessionId = params.get("session_id") || "";
      const syncKey = `${transactionId}:${sessionId || "return"}`;
      if (!transactionId || syncedReturnRef.current === syncKey) return;
      syncedReturnRef.current = syncKey;
      syncStripeReturn(transactionId, sessionId);
    }
    if (params.get("payment") === "stripe_cancelled") {
      setPaymentError("Stripe checkout was closed. Do not submit another order for the same items. Retry the existing payment if available, or contact the business.");
    }
  }, [isPreview, location.search, tenantSlug]);

  async function syncStripeReturn(transactionId, sessionId) {
    if (isPreview) return;
    setPaymentMessage("Checking your Stripe test payment securely...");
    setPaymentError("");
    try {
      const data = await syncPublicStripeCheckout(tenantSlug, transactionId, { sessionId });
      if (data.providerStatus === "paid" && data.transaction?.paymentStatus === "paid") {
        forgetGuestChatPayment(tenantSlug, transactionId);
        setPendingPayment(null);
        setPaymentMessage("Stripe test payment confirmed. The business has received your paid order.");
      } else {
        setPaymentMessage(`Stripe checkout was checked. Current Stripe status: ${data.providerStatus || "pending"}.`);
      }
    } catch (requestError) {
      setPaymentError(getApiErrorMessage(requestError, "Stripe payment has not been verified yet. It may update when the webhook arrives."));
      setPaymentMessage("");
    }
  }

  if (isLoading) {
    return <PublicLoadingState label="Loading published website..." />;
  }

  if (error && !business) {
    return <PublicUnavailableState title="Business unavailable" error={error} />;
  }

  const siteModel = buildPublicSiteModel(business, items);
  const featuredCatalog = siteModel.merchandise;
  const featuredServices = siteModel.services;
  const visibleTypes = new Set(siteModel.visibleSections.map(({ type }) => type));
  const requestPath = storefrontPath(business, "/request");
  const browseLabel = `Browse ${siteModel.catalogLabel}`;
  const showRequestCta = !isPreview && visibleTypes.has("transaction_form");
  const sections = {
    hero: (
      <HeroSection
        business={business}
        hero={siteModel.hero}
        primaryCtaLabel={showRequestCta ? siteModel.requestLabel : browseLabel}
        primaryCtaLink={showRequestCta ? requestPath : siteModel.catalogPath}
        secondaryCtaLabel={browseLabel}
        secondaryCtaLink={showRequestCta ? siteModel.catalogPath : undefined}
        serviceLed={siteModel.serviceLed}
        canBook={siteModel.canBook}
        showContact={visibleTypes.has("contact")}
        theme={siteModel.theme}
      />
    ),
    metrics: <HighlightSection highlights={siteModel.highlights} theme={siteModel.theme} />,
    catalog: featuredCatalog.length ? (
      <CatalogSection
        items={featuredCatalog}
        tenantSlug={tenantSlug}
        theme={siteModel.theme}
        title={"Featured " + (siteModel.catalogLabel === "Menu" ? "Menu" : siteModel.merchandiseLabel)}
        showSearch={false}
      />
    ) : null,
    services: featuredServices.length ? <ServiceSection items={featuredServices} tenantSlug={tenantSlug} theme={siteModel.theme} /> : null,
    transaction_form: (
      <section className="rounded-[30px] border border-black/5 bg-white/92 p-6 shadow-card">
        <h2 className="text-2xl font-extrabold tracking-tight text-ink">{siteModel.requestLabel === "Book Now" ? "Send a booking request" :
          siteModel.requestLabel === "Order Now" ? "Place an order or send a request" : "Send a request"}</h2>
        <Link className="mt-4 inline-flex rounded-full px-5 py-3 text-sm font-semibold text-white" style={{ backgroundColor: siteModel.theme.accent }} to={requestPath}>
          {isPreview ? "Preview form" : siteModel.requestLabel}
        </Link>
      </section>
    ),
    testimonials: <TestimonialsSection testimonials={business.websiteSettings?.testimonials || []} theme={siteModel.theme} />,
    faq: <FaqSection faq={business.websiteSettings?.faq || []} theme={siteModel.theme} />,
    contact: <ContactSection business={business} theme={siteModel.theme} />,
  };

  return (
    <PublicWebsiteFrame business={business} currentPage="home" siteModel={siteModel}>
      <main className="space-y-8 pb-10">
        {paymentMessage ? <div className="mx-auto max-w-6xl rounded-2xl border border-green-200 bg-green-50 px-4 py-3 text-sm font-semibold text-green-800">{paymentMessage}</div> : null}
        {paymentError ? <div className="mx-auto max-w-6xl rounded-2xl border border-red-200 bg-red-50 px-4 py-3 text-sm font-semibold text-red-800">{paymentError}</div> : null}
        {!isPreview && pendingPayment && <div className="mx-auto max-w-6xl px-5"><GuestChatPaymentPanel key={pendingPayment.id} slug={tenantSlug} payment={pendingPayment} onResolved={message => { setPendingPayment(null); setPaymentError(""); setPaymentMessage(message); }} /></div>}
        {siteModel.visibleSections.map(({ type, order }) => sections[type] ? (
          <div key={`${type}-${order}`} className={type === "hero" ? undefined : "mx-auto max-w-6xl px-5"}>
            {sections[type]}
          </div>
        ) : null)}
      </main>
    </PublicWebsiteFrame>
  );
}
