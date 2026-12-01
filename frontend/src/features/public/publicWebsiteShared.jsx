import { ProductImage } from "../../components/common/ProductImage.jsx";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { ArrowLeft } from "lucide-react";

import { BrandLogo } from "../../components/common/BrandLogo.jsx";
import { GuestChatPaymentPanel } from "../../components/chat/GuestChatPaymentPanel.jsx";
import { CustomerPaymentInstructions } from "../../components/payments/CustomerPaymentInstructions.jsx";
import { getDefaultPaymentMethod } from "../../components/payments/paymentMethods.js";
import { WhatsAppAgentCta } from "../../components/whatsapp/WhatsAppAgentCta.jsx";
import { createPublicStripeCheckout, createPublicTransaction, getPublicBusiness, getPublicItems, resolveUploadUrl } from "../../services/publicWebsiteApi.js";
import { capitalize, formatTransactionLabel, formatTransactionSuccess, transactionTypeOptions } from "../../utils/transaction.js";
import { buildBusinessHighlights, buildWebsiteTheme, getStorefrontItemKind, getVisibleSections } from "../public-website/websiteBuilderConfig.js";
import { DynamicForm } from "../../components/dynamic/DynamicForm.jsx";
import { getApiErrorMessage, getCustomFieldErrors } from "../../services/apiError.js";
import { getPreviewBusiness, getPreviewItems } from "../../services/storefrontPreviewApi.js";
import { isPublicStorefront, storefrontPath } from "../../utils/storefrontPaths.js";
import { getGuestChatPayment, needsChatStripe, rememberGuestChatPayment, resolveFulfillmentRules, stripeHostedUrl } from "../../utils/chatPayment.js";
import { ReadOnlyPreviewNotice, useStorefrontPreview } from "./storefrontPreviewContext.jsx";
import { useAuth } from "../../context/AuthContext.jsx";
import { useCustomer } from "../../context/CustomerContext.jsx";
import { ShowMore } from "../customer/shopUi.jsx";

export const emptyPublicRequest = {
  customerName: "",
  customerPhone: "",
  customerEmail: "",
  itemId: "",
  variantIndex: "",
  quantity: 1,
  transactionType: "auto",
  paymentMethod: "",
  fulfillmentType: "none",
  addressLine1: "",
  city: "",
  notes: "",
};

async function fetchStorefrontItems(tenantSlug, isPreview, params, allPages) {
  const fetchItems = isPreview ? getPreviewItems : getPublicItems;
  const result = await fetchItems(tenantSlug, params);
  if (allPages) {
    for (let page = 2; page <= (result.meta?.totalPages || 1); page += 1) {
      const next = await fetchItems(tenantSlug, { ...params, page });
      result.items.push(...next.items);
    }
  }
  return result;
}

export function usePublicBusinessSite(tenantSlug, { limit = 12, allPages = false, featured = false } = {}) {
  const isPreview = useStorefrontPreview();
  const [business, setBusiness] = useState(null);
  const [items, setItems] = useState([]);
  const [meta, setMeta] = useState({});
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    async function load() {
      setIsLoading(true);
      setError("");
      setBusiness(null);
      setItems([]);
      setMeta({});
      try {
        const itemsRequest = featured
          ? Promise.all(["merchandise", "services"].map((group) =>
              fetchStorefrontItems(tenantSlug, isPreview, { page: 1, limit, group }, false)
            )).then((results) => ({ items: results.flatMap((result) => result.items), meta: {} }))
          : fetchStorefrontItems(tenantSlug, isPreview, { page: 1, limit }, allPages);
        const [businessData, itemData] = await Promise.all([
          (isPreview ? getPreviewBusiness : getPublicBusiness)(tenantSlug),
          itemsRequest,
        ]);
        setBusiness(businessData);
        setItems(itemData.items);
        setMeta(itemData.meta);
      } catch (requestError) {
        setError(getApiErrorMessage(requestError, isPreview ? "Storefront preview unavailable." : "Published business not found."));
      } finally {
        setIsLoading(false);
      }
    }

    load();
  }, [allPages, featured, isPreview, limit, tenantSlug]);

  async function loadItems(params = {}) {
    // This really does own the error state now. It did not before, so a failed search on
    // the public catalog showed nothing at all.
    try {
      const result = await fetchStorefrontItems(tenantSlug, isPreview, { page: 1, limit, ...params }, allPages);
      setItems(result.items);
      setMeta(result.meta);
      setError("");
      return result;
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "Unable to load items for this business."));
      return null;
    }
  }

  return { business, items, meta, isLoading, error, setError, loadItems };
}

export function inferItemTransactionType(item) {
  return item?.isBookable || item?.itemType === "service" || item?.itemType === "bookable" ? "booking_request" : "order";
}

export function buildPublicSiteModel(business, items) {
  const websiteSettings = business?.websiteSettings || {};
  const theme = buildWebsiteTheme(websiteSettings);
  const highlights = buildBusinessHighlights(business);
  const visibleSections = getVisibleSections(websiteSettings);
  const services = items.filter((item) => getStorefrontItemKind(item) === "services");
  const merchandise = items.filter((item) => getStorefrontItemKind(item) !== "services");
  const counts = business?.catalogCounts;
  const serviceCount = counts?.services ?? services.length;
  const merchandiseCount = counts ? counts.products + counts.bundles : merchandise.length;
  const serviceLed = serviceCount > 0 && (theme.templateCode === "service" || serviceCount > merchandiseCount);
  const canBook = (counts?.bookable ?? items.filter((item) => inferItemTransactionType(item) === "booking_request").length) > 0;
  const catalogLabel = serviceLed ? "Services" : theme.templateCode === "catalog" ? "Menu" :
    counts?.products && !counts.bundles && !serviceCount ? "Products" : counts?.bundles && !counts.products && !serviceCount ? "Bundles" : "Offers";
  const merchandiseLabel = counts?.products && counts?.bundles ? "Products and bundles" :
    counts?.bundles ? "Bundles" : "Products";
  const catalogPath = storefrontPath(business, serviceLed ? "/services" : "/items");
  const requestLabel = canBook && (serviceLed || counts?.bookable === counts?.total) ? "Book Now" :
    serviceCount + merchandiseCount ? "Order Now" : "Send Request";
  const hero = websiteSettings.hero || {};

  return {
    theme,
    highlights,
    visibleSections,
    services,
    merchandise,
    merchandiseLabel,
    serviceLed,
    canBook,
    catalogLabel,
    catalogPath,
    requestLabel,
    hero,
  };
}

export function buildPublicSiteNav(business, siteModel) {
  const links = [
    { id: "home", label: "Home", to: storefrontPath(business) },
    { id: "catalog", label: siteModel.catalogLabel, to: siteModel.catalogPath },
    { id: "about", label: "About", to: storefrontPath(business, "/about") },
    { id: "contact", label: "Contact", to: storefrontPath(business, "/contact") },
  ];
  if (!business.previewMode) {
    links.push({ id: "request", label: siteModel.requestLabel, to: storefrontPath(business, "/request") });
    if (business.enabledModuleCodes?.includes("ai_chat")) {
      links.push({ id: "chat", label: "AI Chat", to: storefrontPath(business, "/chat") });
    }
  }
  return links;
}

export function PublicWebsiteFrame({ business, siteModel, currentPage, children }) {
  const navItems = useMemo(() => buildPublicSiteNav(business, siteModel), [business, siteModel]);
  const { isAuthenticated, isPlatformAdmin, isCashier } = useAuth();
  const { isCustomerAuthenticated } = useCustomer();
  const returnPath = isAuthenticated
    ? isPlatformAdmin ? "/admin" : isCashier ? "/cashier" : "/dashboard"
    : isCustomerAuthenticated ? "/customer/marketplace" : "/";

  return (
    <section style={{ background: siteModel.theme.background }}>
      {business.previewMode ? (
        <div role="status" className="border-b border-amber-200 bg-amber-50 px-5 py-3 text-center text-sm text-amber-950">
          <strong>{isPublicStorefront(business) ? "Preview — read-only" : "Preview — not published"}</strong>
          <span className="ml-2">Only authorized owners and administrators can view this preview. Customer actions are disabled.</span>
        </div>
      ) : null}
      <header className="sticky top-0 z-20 border-b border-black/5 bg-white/82 backdrop-blur-xl">
        <div className="mx-auto flex max-w-6xl flex-col gap-4 px-5 py-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-center gap-4">
            {business.logo?.url ? <img src={resolveUploadUrl(business.logo.url)} alt={`${business.name} logo`} className="h-14 w-14 rounded-2xl border border-white/80 bg-white p-1.5 object-contain shadow-card" /> : <BrandLogo
              showWordmark={false}
              imageClassName="h-14 w-14 rounded-2xl border border-white/80 bg-white p-1.5 object-contain shadow-card"
            />}
            <div>
              <div className="text-[11px] font-semibold uppercase tracking-[0.24em] text-slate-500">BizXus public site</div>
              <div className="mt-1 text-2xl font-semibold tracking-tight text-ink">{business.name}</div>
              <div className="text-sm text-slate-500">
                {business.address?.city || "Online"} | {siteModel.serviceLed ? "Service-led experience" : "Storefront experience"}
              </div>
            </div>
          </div>
          <nav className="flex flex-wrap gap-2">
            <Link to={returnPath} className="inline-flex items-center gap-2 rounded-full border border-black/10 bg-white px-4 py-2 text-sm font-semibold text-slate-700 transition hover:border-black/20 hover:text-ink">
              <ArrowLeft size={15} /> Back to BIZXUS
            </Link>
            {navItems.map((item) => (
              <Link
                key={item.id}
                className={
                  item.id === currentPage
                    ? "rounded-full bg-ink px-4 py-2 text-sm font-semibold text-white shadow-card"
                    : "rounded-full border border-black/10 bg-white/75 px-4 py-2 text-sm font-semibold text-slate-700 transition hover:border-black/20 hover:text-ink"
                }
                to={item.to}
              >
                {item.label}
              </Link>
            ))}
          </nav>
        </div>
      </header>
      {children}
      <footer className="border-t border-black/5 bg-white/84 backdrop-blur">
        <div className="mx-auto grid max-w-6xl gap-4 px-5 py-8 lg:grid-cols-[1fr_auto] lg:items-end">
          <div>
            <div className="text-sm font-semibold uppercase tracking-[0.22em]" style={{ color: siteModel.theme.accent }}>Powered by BizXusAI</div>
            <div className="mt-3 max-w-3xl text-sm leading-7 text-slate-600">
              A category-driven public website built for business discovery, AI-assisted engagement, and direct customer action across products, services, and requests.
            </div>
          </div>
          <div className="flex flex-wrap gap-3 text-xs font-semibold uppercase tracking-[0.18em] text-slate-500">
            <span>{siteModel.catalogLabel}</span>
            <span>About</span>
            <span>Contact</span>
            <span>{siteModel.requestLabel}</span>
          </div>
        </div>
      </footer>
    </section>
  );
}

export function PublicLoadingState({ label = "Loading published website..." }) {
  return <section className="p-6 text-sm text-muted">{label}</section>;
}

export function PublicUnavailableState({ title, error }) {
  const isPreview = useStorefrontPreview();
  const location = useLocation();
  return (
    <section className="space-y-4 p-6">
      <h1 className="text-2xl font-extrabold tracking-tight text-ink">{title}</h1>
      <p className="text-sm text-muted">{error}</p>
      {isPreview ? <Link className="ui-btn-primary" to="/login" state={{ previewReturnTo: location.pathname }}>Sign in to preview</Link> : null}
    </section>
  );
}

function homepageExcerpt(text) {
  const limit = 160;
  const normalized = text.trim().replace(/\s+/g, " ");
  if (normalized.length <= limit) return normalized;
  const wordBoundary = normalized.lastIndexOf(" ", limit);
  const end = wordBoundary > 0 ? wordBoundary : limit;
  return normalized.slice(0, end) + "…";
}

export function HeroSection({ business, hero, primaryCtaLabel, primaryCtaLink, secondaryCtaLabel, secondaryCtaLink, serviceLed, canBook, showContact, theme }) {
  const generatedHeadline = business.name + " made easy to browse, book, and contact online.";
  const headline = hero.headline && hero.headline !== generatedHeadline ? hero.headline :
    canBook ? generatedHeadline : business.name + " made easy to browse and contact online.";
  const generatedSubheadline = "Show your offers, answer common questions, and let customers take action from one polished page.";
  const description = business.description?.trim() || "";
  const customSubheadline = hero.subheadline?.trim();
  const subheadline = customSubheadline && customSubheadline !== generatedSubheadline && customSubheadline !== description
    ? homepageExcerpt(customSubheadline)
    : canBook ? "Browse offers and request a booking online." : "Browse the catalog and contact the business for details.";
  return (
    <div className="border-b border-black/5">
      <div className="mx-auto grid max-w-6xl gap-8 px-5 py-12 lg:grid-cols-[1.1fr_0.9fr] lg:items-center">
        <div>
          <div className="inline-flex rounded-full border border-black/10 bg-white/80 px-3 py-1 text-xs font-semibold uppercase tracking-[0.22em]" style={{ color: theme.secondary }}>
            {serviceLed ? "Service Website" : "Public Storefront"}
          </div>
          <h1 className="mt-5 max-w-4xl text-4xl font-semibold leading-tight text-ink md:text-5xl">
            {headline}
          </h1>
          <p className="mt-5 max-w-3xl text-base leading-7 text-slate-600">
            {subheadline}
          </p>
          <div className="mt-6 flex flex-wrap gap-3">
            <Link className="rounded-full px-5 py-3 text-sm font-semibold text-white" style={{ backgroundColor: theme.accent }} to={primaryCtaLink}>
              {primaryCtaLabel}
            </Link>
            {secondaryCtaLink ? (
              <Link className="rounded-full border border-black/10 bg-white/80 px-5 py-3 text-sm font-semibold text-ink" to={secondaryCtaLink}>
                {secondaryCtaLabel}
              </Link>
            ) : null}
            {showContact && !business.previewMode ? <WhatsAppAgentCta agent={business.whatsappAgent} themeColor="#16a34a" /> : null}
          </div>
          {showContact ? (
            <div className="mt-6 flex flex-wrap gap-3 text-sm text-slate-600">
              <span>{business.address?.city || "Online"}</span>
              <span>{business.contact?.phone || "Phone on request"}</span>
              <span>{business.contact?.email || "Email available after inquiry"}</span>
            </div>
          ) : null}
          {!business.previewMode && business.enabledModuleCodes?.includes("ai_chat") ? (
            <div className="mt-5">
              <Link className="text-sm font-semibold underline underline-offset-4" style={{ color: theme.accent }} to={`/businesses/${business.slug}/chat`}>
                Open AI chat
              </Link>
            </div>
          ) : null}
        </div>
        <div className="grid gap-4">
          <div className="rounded-[28px] border border-black/5 bg-white/90 p-6 shadow-card">
            <div className="text-sm font-semibold uppercase tracking-[0.2em]" style={{ color: theme.accent }}>About</div>
            <div className="mt-4 text-2xl font-semibold text-ink">{business.name}</div>
            {description ? <p className="mt-3 break-words text-sm leading-6 text-slate-600">{homepageExcerpt(description)}</p> : null}
            <Link
              className="mt-3 inline-block text-sm font-semibold underline underline-offset-4"
              style={{ color: theme.accent }}
              to={storefrontPath(business, "/about")}
            >
              {description ? "Read more" : "About this business"}
            </Link>
          </div>
          <div className="rounded-[28px] border border-black/5 p-6 text-white shadow-card" style={{ backgroundColor: theme.secondary }}>
            <div className="text-sm uppercase tracking-[0.2em] text-white/70">Public Access</div>
            <div className="mt-4 text-3xl font-semibold">{business.previewMode ? "Preview mode" : "Live now"}</div>
            <div className="mt-3 text-sm leading-6 text-white/80">
              {business.previewMode ? "Preview the saved storefront." : "Browse the current public catalog."}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

export function HighlightSection({ highlights, theme }) {
  return (
    <section>
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-5">
        {highlights.slice(0, 5).map((item) => (
          <div key={item.label} className="rounded-[24px] border border-black/5 bg-white/85 p-5 shadow-card">
            <div className="text-sm text-slate-500">{item.label}</div>
            <div className="mt-3 text-2xl font-semibold text-ink" style={{ color: theme.secondary }}>{item.value}</div>
          </div>
        ))}
      </div>
    </section>
  );
}

function useStorefrontRows(items, rowBatch, serviceGrid = false) {
  const [rows, setRows] = useState(rowBatch);
  const getColumns = () => serviceGrid
    ? window.matchMedia("(min-width: 1024px)").matches ? 2 : 1
    : window.matchMedia("(min-width: 1280px)").matches ? 3 : window.matchMedia("(min-width: 768px)").matches ? 2 : 1;
  const [columns, setColumns] = useState(getColumns);
  useEffect(() => {
    setRows(rowBatch);
  }, [items, rowBatch]);
  useEffect(() => {
    const queries = (serviceGrid ? [1024] : [768, 1280]).map((width) => window.matchMedia(`(min-width: ${width}px)`));
    const update = () => {
      setColumns(serviceGrid ? window.matchMedia("(min-width: 1024px)").matches ? 2 : 1
        : window.matchMedia("(min-width: 1280px)").matches ? 3 : window.matchMedia("(min-width: 768px)").matches ? 2 : 1);
      setRows(rowBatch);
    };
    queries.forEach((query) => query.addEventListener("change", update));
    return () => queries.forEach((query) => query.removeEventListener("change", update));
  }, [rowBatch, serviceGrid]);
  const visibleItems = rowBatch ? items.slice(0, rows * columns) : items;
  const controls = rowBatch ? <ShowMore total={items.length} shown={visibleItems.length}
    expanded={rows > rowBatch} moreText="Show more" lessText="Show less" noun={serviceGrid ? "services" : "items"}
    onToggle={() => setRows((current) => current + rowBatch)} onCollapse={() => setRows(rowBatch)} /> : null;
  return { visibleItems, controls };
}

export function CatalogSection({ items, meta, search, searchItems, setSearch, tenantSlug, theme, title, showSearch = true, rowBatch }) {
  const isPreview = useStorefrontPreview();
  const { visibleItems, controls } = useStorefrontRows(items, rowBatch);
  return (
    <section id="public-offers" className="space-y-5">
      <div className="flex flex-col gap-3 md:flex-row md:items-end md:justify-between">
        <div>
          <div className="text-sm font-semibold uppercase tracking-[0.2em]" style={{ color: theme.accent }}>Browse</div>
          <h2 className="mt-1.5 text-2xl font-extrabold tracking-tight text-ink">{title}</h2>
          {meta ? <p className="mt-2 text-sm text-slate-600">{meta.total} available</p> : null}
        </div>
        {showSearch ? (
          <form className="flex gap-2 rounded-full border border-black/10 bg-white/90 p-2 shadow-card" onSubmit={searchItems}>
            <input className="form-input min-w-64 border-0 bg-transparent shadow-none" placeholder="Search items" value={search} onChange={(event) => setSearch(event.target.value)} />
            <button className="rounded-full px-4 py-2 text-sm font-semibold text-white" style={{ backgroundColor: theme.accent }}>Search</button>
          </form>
        ) : null}
      </div>
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {visibleItems.map((item) => (
          <Link key={item.id} className="group rounded-[28px] border border-black/5 bg-white/90 p-4 shadow-card transition hover:-translate-y-1 hover:shadow-md" to={storefrontPath(tenantSlug, `/items/${item.id}`, isPreview)}>
            {item.images?.[0]?.url ? (
              <ProductImage alt="" className="mb-4 h-48 w-full rounded-[20px] object-cover" src={resolveUploadUrl(item.images[0].url)} />
            ) : (
              <div className="mb-4 h-48 rounded-[20px]" style={{ background: `linear-gradient(135deg, ${theme.accent}18, ${theme.secondary}12)` }} />
            )}
            <div className="text-base font-bold text-ink">{item.name}</div>
            <p className="mt-2 line-clamp-3 text-sm leading-6 text-slate-600">{item.description || "No description added."}</p>
            <div className="mt-4 flex items-center justify-between">
              <div className="text-sm font-semibold" style={{ color: theme.secondary }}>{item.currency} {item.price}</div>
              <div className="text-xs font-semibold uppercase tracking-[0.18em] text-slate-500 group-hover:text-slate-700">View</div>
            </div>
          </Link>
        ))}
      </div>
      {controls}
    </section>
  );
}

export function ServiceSection({ items, tenantSlug, theme, rowBatch }) {
  const { visibleItems, controls } = useStorefrontRows(items, rowBatch, true);
  const isPreview = useStorefrontPreview();
  if (!items.length) return null;
  return (
    <section className="space-y-5">
      <div>
        <div className="text-sm font-semibold uppercase tracking-[0.2em]" style={{ color: theme.accent }}>Services</div>
        <h2 className="mt-1.5 text-2xl font-extrabold tracking-tight text-ink">Available services</h2>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        {(rowBatch ? visibleItems : items.slice(0, 6)).map((item) => (
          <Link key={item.id} className="rounded-[28px] border border-black/5 bg-white/90 p-5 shadow-card transition hover:-translate-y-1 hover:shadow-md" to={storefrontPath(tenantSlug, `/items/${item.id}`, isPreview)}>
            <div className="flex items-start justify-between gap-4">
              <div>
                <div className="text-lg font-bold text-ink">{item.name}</div>
                <div className="mt-2 text-sm text-slate-600">{item.description || "Service details available on the detail page."}</div>
              </div>
              {item.serviceDetails?.deliveryMode ? (
                <div className="rounded-full px-3 py-1 text-xs font-semibold text-white" style={{ backgroundColor: theme.secondary }}>
                  {item.serviceDetails.deliveryMode.replaceAll("_", " ")}
                </div>
              ) : null}
            </div>
            <div className="mt-5 grid gap-3 md:grid-cols-3">
              {item.serviceDetails?.durationMinutes > 0 ? <ServiceMetric label="Duration" value={item.serviceDetails.durationMinutes + " min"} /> : null}
              {item.serviceDetails?.bufferMinutes > 0 ? <ServiceMetric label="Buffer" value={item.serviceDetails.bufferMinutes + " min"} /> : null}
              <ServiceMetric label="Price" value={item.currency + " " + item.price} />
            </div>
          </Link>
        ))}
      </div>
      {controls}
    </section>
  );
}

function ServiceMetric({ label, value }) {
  return (
    <div className="rounded-xl border border-black/5 bg-slate-50 px-4 py-3">
      <div className="text-xs uppercase tracking-[0.18em] text-slate-500">{label}</div>
      <div className="mt-2 text-sm font-semibold text-ink">{value}</div>
    </div>
  );
}

export function TestimonialsSection({ testimonials, theme }) {
  if (!testimonials?.length) return null;
  return (
    <section className="space-y-5">
      <div>
        <div className="text-sm font-semibold uppercase tracking-[0.2em]" style={{ color: theme.accent }}>Social proof</div>
        <h2 className="mt-1.5 text-2xl font-extrabold tracking-tight text-ink">What customers say</h2>
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        {testimonials.map((item, index) => (
          <div key={`testimonial-${index}`} className="rounded-[24px] border border-black/5 bg-white/90 p-5 shadow-card">
            <div className="text-base leading-7 text-slate-700">&quot;{item.quote}&quot;</div>
            <div className="mt-4 font-semibold text-ink">{item.name || "Customer"}</div>
            <div className="mt-1 text-sm text-slate-500">{item.role || "Verified feedback"}</div>
          </div>
        ))}
      </div>
    </section>
  );
}

export function FaqSection({ faq, theme }) {
  if (!faq?.length) return null;
  return (
    <section className="space-y-5">
      <div>
        <div className="text-sm font-semibold uppercase tracking-[0.2em]" style={{ color: theme.accent }}>FAQ</div>
        <h2 className="mt-1.5 text-2xl font-extrabold tracking-tight text-ink">Questions customers ask before deciding</h2>
      </div>
      <div className="space-y-3">
        {faq.map((item, index) => (
          <div key={`faq-${index}`} className="rounded-[24px] border border-black/5 bg-white/90 p-5 shadow-card">
            <div className="text-base font-bold text-ink">{item.question}</div>
            <div className="mt-3 text-sm leading-6 text-slate-600">{item.answer}</div>
          </div>
        ))}
      </div>
    </section>
  );
}

export function ContactSection({ business, theme }) {
  const whatsappAgent = business.whatsappAgent || {};
  const whatsappValue = whatsappAgent.businessWhatsAppNumber || business.contact?.whatsapp || "Not shared yet";
  return (
    <section className="rounded-[32px] border border-black/5 bg-white/90 p-6 shadow-card">
      <div className="grid gap-6 lg:grid-cols-2">
        <div>
          <div className="text-sm font-semibold uppercase tracking-[0.2em]" style={{ color: theme.accent }}>Contact</div>
          <h2 className="mt-1.5 text-2xl font-extrabold tracking-tight text-ink">Reach the business directly</h2>
          <p className="mt-3 text-sm leading-6 text-slate-600">
            Keep contact details easy to find for customers who prefer a quick call, WhatsApp message, or direct email before purchasing.
          </p>
        </div>
        <div className="grid gap-3">
          <ContactCard label="Phone" value={business.contact?.phone || "Not shared yet"} />
          {business.businessDetails?.openingHours && <ContactCard label="Opening hours" value={business.businessDetails.openingHours} />}
          {business.businessDetails?.latitude != null && business.businessDetails?.longitude != null && <ContactCard label="Map location" value={`${business.businessDetails.latitude}, ${business.businessDetails.longitude}`} href={business.previewMode ? "" : `https://www.google.com/maps?q=${business.businessDetails.latitude},${business.businessDetails.longitude}`} />}
          {["website", "facebook", "instagram"].map((key) => business.businessDetails?.[key] ? <ContactCard key={key} label={key[0].toUpperCase() + key.slice(1)} value={business.businessDetails[key]} href={business.previewMode ? "" : business.businessDetails[key]} /> : null)}
          <ContactCard label="Email" value={business.contact?.email || "Not shared yet"} />
          <ContactCard
            label={whatsappAgent.agentReady ? "WhatsApp AI Agent" : "WhatsApp"}
            value={whatsappValue}
            href={!business.previewMode && whatsappAgent.enabled ? whatsappAgent.waLink : ""}
          />
          <ContactCard label="Location" value={[business.address?.line1, business.address?.city, business.address?.province].filter(Boolean).join(", ") || "Online"} />
        </div>
      </div>
    </section>
  );
}

function ContactCard({ label, value, href = "" }) {
  return (
    <div className="rounded-xl border border-black/5 bg-slate-50 px-4 py-3">
      <div className="text-xs uppercase tracking-[0.18em] text-slate-500">{label}</div>
      {href ? (
        <a className="mt-2 inline-flex text-sm font-semibold text-emerald-700 underline underline-offset-4" href={href} rel="noreferrer" target="_blank">
          {value}
        </a>
      ) : (
        <div className="mt-2 text-sm font-semibold text-ink">{value}</div>
      )}
    </div>
  );
}

export function PublicTransactionSection(props) {
  return <PublicTransactionForm key={JSON.stringify([props.tenantSlug, props.initialItemId])} {...props} />;
}

function PublicTransactionForm({ tenantSlug, business = {}, items, preferBooking, theme, headline, description, initialItemId = "", compact = false }) {
  const isPreview = useStorefrontPreview();
  const fulfillmentRules = resolveFulfillmentRules(business);
  const submission = useRef(false);
  const orderAttempt = useRef(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [pendingPayment, setPendingPayment] = useState(() => isPreview ? null : getGuestChatPayment(tenantSlug));
  const [customValues, setCustomValues] = useState({});
  const [customErrors, setCustomErrors] = useState([]);
  const [order, setOrder] = useState({ ...emptyPublicRequest, itemId: initialItemId, fulfillmentType: fulfillmentRules.defaultType });
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    const rules = resolveFulfillmentRules({ fulfillmentRules: business.fulfillmentRules });
    setOrder((current) => rules.allowedTypes.includes(current.fulfillmentType)
      ? current : { ...current, fulfillmentType: rules.defaultType });
  }, [business.fulfillmentRules]);

  const selectedItem = items.find((item) => item.id === order.itemId);
  const variants = (selectedItem?.variants || []).map((variant, index) => ({ variant, index }))
    .filter(({ variant }) => variant.isActive !== false);
  const selectedVariant = variants.find(({ index }) => String(index) === order.variantIndex);
  const canBookSelectedItem = selectedItem && inferItemTransactionType(selectedItem) === "booking_request";
  const defaultRequestType = selectedItem ? inferItemTransactionType(selectedItem) :
    preferBooking ? "booking_request" : items.length ? "order" : "inquiry";
  const requestType = order.transactionType;
  const activeRequestType = requestType === "auto" ? defaultRequestType : requestType;
  const itemRequired = activeRequestType !== "inquiry";
  const itemError = itemRequired && !selectedItem ? "Select an item to continue." :
    activeRequestType === "booking_request" && !canBookSelectedItem ? "Select a bookable service or item." :
      variants.length && !selectedVariant ? "Choose a product variant." :
        selectedVariant?.variant.stockStatus === "out_of_stock" ? "Choose an available variant." : "";
  const canPay = Boolean(selectedItem) && !itemError && ["order", "booking_request"].includes(activeRequestType);
  const paymentMethod = canPay ? order.paymentMethod || getDefaultPaymentMethod(business.paymentOptions || {}) : null;

  const transactionFields = business.transactionCustomFields || [];

  async function submitOrder(event) {
    event.preventDefault();
    if (isPreview || itemError || submission.current || pendingPayment) return;
    setCustomErrors([]);
    setMessage("");
    setError("");
    const emailTrimmed = String(order.customerEmail || "").trim();
    if (emailTrimmed && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(emailTrimmed)) {
      setError("Enter a valid email address or leave email blank.");
      return;
    }
    submission.current = true;
    setIsSubmitting(true);
    try {
      const selected = selectedVariant ? {
        selectedVariantIndex: selectedVariant.index,
        selectedVariantName: selectedVariant.variant.name || "",
        selectedOptions: selectedVariant.variant.optionValues || {},
        variantSku: selectedVariant.variant.sku || "",
      } : {};
      const payload = {
        customerName: order.customerName,
        customerPhone: order.customerPhone,
        customerEmail: emailTrimmed,
        transactionType: requestType,
        paymentMethod,
        // Clamped like the customer pages; the API caps a line at 99 and rejects 0.
        items: selectedItem ? [{ itemId: selectedItem.id, quantity: Math.max(1, Math.min(99, Math.floor(Number(order.quantity) || 1))), ...selected }] : [],
        fulfillment: {
          type: order.fulfillmentType,
          address: { line1: order.addressLine1, city: order.city },
        },
        notes: order.notes,
        customFields: customValues,
      };
      const draftKey = JSON.stringify(payload);
      if (orderAttempt.current?.draftKey !== draftKey) {
        const id = Array.from(crypto.getRandomValues(new Uint8Array(12)), (byte) => byte.toString(16).padStart(2, "0")).join("");
        orderAttempt.current = { draftKey, id };
      }
      const created = await createPublicTransaction(tenantSlug, { ...payload, attemptId: orderAttempt.current.id });
      orderAttempt.current = null;
      setMessage(formatTransactionSuccess({ ...created, transactionType: created.transactionType || activeRequestType }));
      setCustomValues({});
      setOrder({ ...emptyPublicRequest, itemId: initialItemId, fulfillmentType: fulfillmentRules.defaultType });
      if (needsChatStripe(created)) {
        try {
          const payment = rememberGuestChatPayment(tenantSlug, { ...created, chatCheckout: false });
          setPendingPayment(payment);
          const checkout = await createPublicStripeCheckout(tenantSlug, payment.id, { orderAccessToken: payment.token });
          window.location.assign(stripeHostedUrl(checkout.checkoutUrl));
        } catch {
          setError(`Order ${created.transactionNumber || created.id} was saved. Retry its payment below if available, or contact the business with the order number.`);
        }
      }
    } catch (requestError) {
      const fieldErrors = getCustomFieldErrors(requestError);
      setCustomErrors(fieldErrors);
      setError(fieldErrors.length ? "Check the highlighted fields." : getApiErrorMessage(requestError, "Unable to submit request."));
    } finally {
      submission.current = false;
      setIsSubmitting(false);
    }
  }

  if (isPreview) return <ReadOnlyPreviewNotice />;
  return (
    <section id="public-transaction-form" className="h-fit rounded-[32px] border border-black/5 bg-white/92 p-6 shadow-card">
      <div className={compact ? "grid gap-4" : "grid gap-8 lg:grid-cols-[0.85fr_1.15fr]"}>
        <div>
          <div className="text-sm font-semibold uppercase tracking-[0.2em]" style={{ color: theme.accent }}>Take action</div>
          <h2 className="mt-3 text-2xl font-extrabold tracking-tight text-ink">{headline || `Submit ${capitalize(formatTransactionLabel(activeRequestType))}`}</h2>
          <p className="mt-3 text-sm leading-6 text-slate-600">
            {description || "Use one public form for direct orders, quote requests, booking requests, or general inquiries depending on what this business offers."}
          </p>
        </div>
        {pendingPayment ? <div className="space-y-3">
          {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
          <GuestChatPaymentPanel slug={tenantSlug} payment={pendingPayment} onResolved={notice => {
            setPendingPayment(null); setError(""); setMessage(notice);
          }} />
        </div> : <form className="grid gap-3" onSubmit={submitOrder}>
          {message ? <div className="rounded-xl border border-green-200 bg-green-50 px-3 py-2 text-sm text-green-700">{message}</div> : null}
          {error ? <div className="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{error}</div> : null}
          <div className="grid gap-3 md:grid-cols-2">
            <input className="form-input" required placeholder="Your name / Apna naam" value={order.customerName} onChange={(event) => setOrder((current) => ({ ...current, customerName: event.target.value }))} />
            <input className="form-input" required placeholder="03001234567" value={order.customerPhone} onChange={(event) => setOrder((current) => ({ ...current, customerPhone: event.target.value }))} />
          </div>
          <input className="form-input" placeholder="yourname@example.pk" value={order.customerEmail} onChange={(event) => setOrder((current) => ({ ...current, customerEmail: event.target.value }))} />
          <div className="grid gap-3 md:grid-cols-2">
            <select aria-label="Request type" className="form-input" value={requestType} onChange={(event) => setOrder((current) => ({ ...current, transactionType: event.target.value }))}>
              {transactionTypeOptions.filter((option) => option.value !== "booking_request" || preferBooking || canBookSelectedItem || requestType === "booking_request").map((option) => (
                <option key={option.value} value={option.value}>{option.label}</option>
              ))}
            </select>
            {!initialItemId && <select aria-label="Item" aria-describedby={itemError ? "public-item-required" : undefined} required={itemRequired} className="form-input" value={order.itemId} onChange={(event) => setOrder((current) => ({ ...current, itemId: event.target.value, variantIndex: "" }))}>
              <option value="">{itemRequired ? "Select an item" : "No item selected"}</option>
              {items.map((item) => (
                <option key={item.id} value={item.id}>{item.name} - {item.currency} {item.price}</option>
              ))}
            </select>}
          </div>
          {variants.length > 0 && (
            <label className="grid gap-1 text-sm font-semibold text-ink">
              Variant
              <select className="form-input" required value={order.variantIndex}
                onChange={event => setOrder(current => ({ ...current, variantIndex: event.target.value }))}>
                <option value="">Choose a variant</option>
                {variants.map(({ variant, index }) => <option key={index} value={index} disabled={variant.stockStatus === "out_of_stock"}>
                  {variant.name} · {selectedItem.currency} {variant.price || selectedItem.price}{variant.stockStatus === "out_of_stock" ? " · Out of stock" : ""}
                </option>)}
              </select>
            </label>
          )}
          <div className="grid gap-3 md:grid-cols-2">
            <input className="form-input" min="1" type="number" value={order.quantity} onChange={(event) => setOrder((current) => ({ ...current, quantity: event.target.value }))} />
            <select aria-label="Fulfillment" className="form-input" value={order.fulfillmentType} onChange={(event) => setOrder((current) => ({ ...current, fulfillmentType: event.target.value }))}>
              {fulfillmentRules.allowedTypes.map((type) => <option key={type} value={type}>{type === "none" ? "No delivery / walk-in" : type === "pickup" ? "Pickup" : "Delivery"}</option>)}
            </select>
          </div>
          {order.fulfillmentType === "delivery" ? (
            <div className="grid gap-3 md:grid-cols-2">
              <input className="form-input" required placeholder="City" value={order.city} onChange={(event) => setOrder((current) => ({ ...current, city: event.target.value }))} />
              <input className="form-input" required placeholder="Address / Mohalla, street, block" value={order.addressLine1} onChange={(event) => setOrder((current) => ({ ...current, addressLine1: event.target.value }))} />
            </div>
          ) : null}
          {itemError ? <p id="public-item-required" className="text-sm text-muted">{itemError}</p> : null}
          {canPay ? (
            <CustomerPaymentInstructions
              compact
              options={business.paymentOptions || {}}
              selectedMethod={paymentMethod}
              onChange={(value) => setOrder((current) => ({ ...current, paymentMethod: value }))}
            />
          ) : null}
          {transactionFields.length ? (
            <DynamicForm fields={transactionFields} values={customValues} onChange={setCustomValues} errors={customErrors} columns="single" />
          ) : null}
          <textarea className="form-input min-h-28" placeholder="Notes: delivery timing, landmark, ya short request" value={order.notes} onChange={(event) => setOrder((current) => ({ ...current, notes: event.target.value }))} />
          <button disabled={Boolean(itemError) || isSubmitting} className="rounded-full px-5 py-3 text-sm font-semibold text-white disabled:opacity-50" style={{ backgroundColor: theme.accent }}>
            Submit {capitalize(formatTransactionLabel(activeRequestType))}
          </button>
        </form>}
      </div>
    </section>
  );
}
