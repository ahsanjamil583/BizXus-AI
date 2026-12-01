import { useState } from "react";
import { Link, useLocation } from "react-router-dom";

import { Card } from "../../components/ui/index.jsx";
import { setupPath, useBusinessSetup } from "../../context/BusinessSetupContext.jsx";
import { useTenant } from "../../context/TenantContext.jsx";

const labels = {
  business: ["Business details", "Add your business name, category, description, customer contact and location."],
  catalog: ["Products and services", "Add an active product customers can buy or a service they can book."],
  storefront: ["Storefront design", "Choose a website template and save your storefront settings."],
  launch: ["Publication readiness", "Enable Website Builder so you can submit your site for admin review."],
};

function describeStep(key, status) {
  if (key === "catalog") {
    if (status?.steps.find(step => step.key === key)?.applicable === false) {
      return ["Products and services", "Your informational storefront does not need a catalog."];
    }
    if (status?.offeringType === "service") return ["Service catalog", "List an active bookable service or a sellable offering from your business."];
    if (status?.offeringType === "product") return ["Product catalog", "List an active product customers can buy. An active bookable service also satisfies this step."];
  }
  return labels[key];
}

function requirementsFor(step, status) {
  return step.missing.map(({ key, label, requirement }) =>
    key === "public_item" ? describeStep(step.key, status)[1] : requirement || label);
}

function PublicationStatus({ status }) {
  const { websiteStatus, approvalStatus, approvalNote, readyForReview } = status;
  if (websiteStatus === "published") return <p className="text-sm font-semibold text-emerald-700">Your storefront is live.</p>;
  if (websiteStatus === "pending_review") return <p className="text-sm font-semibold text-amber-800">Your storefront is awaiting admin review.</p>;
  return (
    <div className="space-y-1 text-sm">
      {approvalStatus === "rejected" && <p className="font-semibold text-red-700">The review was rejected.{approvalNote ? ` ${approvalNote}` : ""}</p>}
      <p className={readyForReview ? "font-semibold text-emerald-700" : "text-muted"}>
        {readyForReview ? "Your setup is complete. The storefront is ready to send for admin review." : "Complete the required steps before sending your storefront for review."}
      </p>
    </div>
  );
}

export function BusinessSetupGuide({ compact = false, stepKey }) {
  const query = useBusinessSetup();
  const { selectedTenant } = useTenant();
  const [expanded, setExpanded] = useState(false);
  const forbidden = [401, 403, 404].includes(query?.error?.response?.status);
  const status = forbidden ? null : query?.data;

  if (!status) {
    if (!selectedTenant && !compact) return null;
    return (
      <Card>
        <h2 className="font-bold text-ink">Business setup</h2>
        {!selectedTenant ? (
          <p className="mt-1 text-sm text-muted">Start with your business details. Once your business is saved, the guide will show the remaining requirements.</p>
        ) : query?.isError ? (
          <div role="alert" className="mt-1 space-y-2 text-sm text-red-700">
            <p>{[403, 404].includes(query.error?.response?.status) ? "You do not have access to this business setup." : "Unable to load your setup progress."}</p>
            <button type="button" onClick={() => query.refetch()} className="font-bold underline">Try again</button>
          </div>
        ) : (
          <p role="status" className="mt-1 text-sm text-muted">Loading setup progress...</p>
        )}
        {compact && <Link to="/dashboard" className="mt-3 inline-block text-sm font-semibold text-brand">Finish Later</Link>}
      </Card>
    );
  }

  const steps = status.steps;
  const currentIndex = steps.findIndex(step => step.key === stepKey);
  const current = steps[currentIndex];
  const previous = steps.slice(0, Math.max(0, currentIndex)).findLast(step => step.applicable);
  const next = status.nextStep;
  const catalogNeedsModule = current?.key === "catalog" && !current.complete && selectedTenant?.enabledModuleCodes && !selectedTenant.enabledModuleCodes.includes("items");
  const awaitingReview = ["pending_review", "published"].includes(status.websiteStatus);
  const visibleSteps = compact && current ? [current] : steps;
  return (
    <Card>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-xl font-extrabold text-ink">{compact && current ? describeStep(current.key, status)[0] : "Business setup"}</h2>
          <p className="mt-1 text-sm text-muted">{status.completedSteps} of {status.totalSteps} required steps complete, {status.remainingSteps} remaining</p>
        </div>
        <div className="min-w-40">
          <p className="mb-1 text-right text-sm font-bold text-ink">{status.progress}% complete</p>
          <progress className="h-2 w-full accent-blue-600" aria-label="Business setup progress" value={status.progress} max={100} />
        </div>
      </div>
      {query.isError && <p role="status" className="mt-3 text-sm text-amber-800">Couldn't refresh progress. Showing the last verified status. <button type="button" className="font-semibold underline" onClick={() => query.refetch()}>Retry</button></p>}
      <div className="mt-3"><PublicationStatus status={status} /></div>
      {!compact && next && <p className="mt-2 text-sm text-muted">Next step: <strong>{describeStep(next, status)[0]}</strong></p>}
      {(compact || !status.readyForReview || expanded) && (
        <ol className="mt-4 grid gap-3 sm:grid-cols-2">
          {visibleSteps.map(step => {
            const [title, description] = describeStep(step.key, status);
            return (
              <li key={step.key} className="rounded-xl border border-line p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="font-bold text-ink">{title}</h3>
                  <span className={step.complete ? "text-sm font-semibold text-emerald-700" : "text-sm font-semibold text-amber-800"}>
                    {step.applicable ? step.complete ? "Complete" : "Incomplete" : "Optional"}
                  </span>
                </div>
                <p className="mt-1 text-sm text-muted">{description}</p>
                {catalogNeedsModule && <p className="mt-1 text-sm text-amber-800">Enable Products &amp; Catalog before adding items.</p>}
                {step.missing.length > 0 && <ul className="mt-2 list-disc pl-5 text-sm text-ink">{requirementsFor(step, status).map(text => <li key={text}>{text}</li>)}</ul>}
                {!compact && <Link className="mt-3 inline-block text-sm font-semibold text-brand" to={step.key === "launch" && step.complete ? setupPath(null) : setupPath(step.key, selectedTenant)}>
                  {step.key === "launch" && step.complete ? "Open publication settings" : step.complete ? "Review settings" : "Configure"}
                </Link>}
              </li>
            );
          })}
        </ol>
      )}
      <div className="mt-4 flex flex-wrap items-center gap-3 text-sm font-semibold">
        {compact ? (
          <>
            {previous && <Link className="text-brand" to={setupPath(previous.key, selectedTenant)}>Back to {describeStep(previous.key, status)[0]}</Link>}
            <Link to="/dashboard" className="text-brand">Finish Later</Link>
            {current?.complete && current.key !== "storefront" && <Link className="rounded-lg bg-brand px-4 py-2 text-white" to={setupPath(next, selectedTenant)}>{next ? "Continue Setup" : "Open publication settings"}</Link>}
            {current?.key === "catalog" && !current.complete && <Link className="text-brand" to={setupPath("storefront", selectedTenant)}>Set up an informational storefront</Link>}
            {current?.key === "storefront" && <p className="font-normal text-muted">For an informational site, hide or remove the product, service and order or booking sections, then save.</p>}
          </>
        ) : (
          <>
            {next && <Link className="rounded-lg bg-brand px-4 py-2 text-white" to={setupPath(next, selectedTenant)}>Resume Setup</Link>}
            {!next && !awaitingReview && <Link className="rounded-lg bg-brand px-4 py-2 text-white" to={setupPath(null)}>Open publication settings</Link>}
            {status.readyForReview && <button type="button" className="text-brand" onClick={() => setExpanded(value => !value)}>{expanded ? "Hide setup steps" : "Review setup steps"}</button>}
          </>
        )}
      </div>
    </Card>
  );
}

export function BusinessSetupNavigation() {
  const { pathname, search } = useLocation();
  const query = useBusinessSetup();
  const step = new URLSearchParams(search).get("setup");
  if (!Object.hasOwn(labels, step) || !/^\/dashboard\/(business|items(?:\/import)?|public-website|modules)$/.test(pathname)) return null;
  if (query?.data?.readyForReview && pathname === "/dashboard/business") return null;
  return <BusinessSetupGuide compact stepKey={step} />;
}
