import { useEffect, useState } from "react";
import { BarChart3, Globe, SquareStack, Users } from "lucide-react";

import { getAdminReports } from "../../services/adminApi.js";
import { AdminHero, Notice, Panel, Reveal, WEBSITE_STATUS_LABELS, humanize } from "./adminUi.jsx";
import { getApiErrorMessage } from "../../services/apiError.js";

const accountLabels = {
  platform_admin: "Platform admin",
  business_owner: "Business owner",
  customer: "Customer",
  cashier: "Cashier",
  unknown: "Unknown account type",
};

const counts = new Intl.NumberFormat();
const showCount = (value) => typeof value === "number" ? counts.format(value) : "—";

export function AdminReportsPage() {
  const [reports, setReports] = useState(null);
  const [error, setError] = useState("");
  const [isLoading, setIsLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    setIsLoading(true);
    setError("");
    getAdminReports()
      .then((data) => {
        if (active) {
          setReports(data);
          setError("");
        }
      })
      .catch((requestError) => {
        if (active) setError(getApiErrorMessage(requestError, "Unable to load reports."));
      })
      .finally(() => {
        if (active) setIsLoading(false);
      });
    return () => {
      active = false;
    };
  }, [attempt]);

  const summary = reports?.summary;
  const moduleCatalog = reports?.moduleCatalog || [];
  return (
    <div className="space-y-6">
      <AdminHero
        skin="reports"
        eyebrow="Insight"
        title="Reports"
        icon={BarChart3}
        description="How the platform is being used: who signed up, what is published, which modules businesses enable."
        stats={[
          { label: "Accounts", value: showCount(summary?.users?.total), hint: "Across every account type", icon: Users },
          { label: "Websites tracked", value: showCount(summary?.tenants?.total), hint: "Every publication state", icon: Globe },
          { label: "Modules", value: showCount(summary?.modules?.total), hint: summary ? `${showCount(summary.modules?.active)} active` : undefined, icon: SquareStack },
        ]}
      />

      {error && (
        <Notice tone="error">
          {error} <button type="button" className="ml-2 font-semibold underline" onClick={() => setAttempt(value => value + 1)}>Retry</button>
        </Notice>
      )}
      {isLoading && !reports && <p role="status" className="text-sm text-muted">Loading reports...</p>}

      {reports ? (
        <>
          <Reveal>
            <div className="grid gap-4 xl:grid-cols-2">
              <Breakdown
                title="Account types"
                icon={Users}
                rows={(reports.userRoleBreakdown || []).map((row) => ({ key: row.role, label: accountLabels[row.role] || humanize(row.role), value: row.count }))}
                empty="No accounts yet."
              />
              <Breakdown
                title="Website status"
                icon={Globe}
                rows={(reports.websiteStatusBreakdown || []).map((row) => ({ key: row.status, label: WEBSITE_STATUS_LABELS[row.status] || humanize(row.status), value: row.count }))}
                empty="No websites yet."
              />
            </div>
          </Reveal>

          <Reveal delay={0.1}>
            <Panel lift title="Module catalog" icon={SquareStack} description="Counts show how many businesses have each module enabled in settings.">
              <div className="overflow-x-auto rounded-xl border border-line">
                <table className="min-w-full text-left text-sm">
                  <caption className="sr-only">Module catalog snapshot</caption>
                  <thead className="border-b border-line bg-surface text-[11px] font-bold uppercase tracking-[0.1em] text-subtle">
                    <tr>
                      <th scope="col" className="px-4 py-3">Module</th>
                      <th scope="col" className="px-4 py-3">Category</th>
                      <th scope="col" className="px-4 py-3 text-right">Enabled businesses</th>
                      <th scope="col" className="px-4 py-3">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {moduleCatalog.map((module) => (
                      <tr key={module.code} className="transition hover:bg-surface">
                        <td className="px-4 py-3">
                          <div className="font-bold text-ink">{module.name}</div>
                          <div className="text-xs text-muted">{module.code}</div>
                        </td>
                        <td className="px-4 py-3 text-muted">{module.category === "ai" ? "AI" : humanize(module.category)}</td>
                        <td className="px-4 py-3 text-right font-bold text-ink">
                          {module.businessFeature === false ? "Platform only" : showCount(module.enabledTenantCount)}
                        </td>
                        <td className="px-4 py-3 text-muted">{module.isActive ? "Active" : "Inactive"}</td>
                      </tr>
                    ))}
                    {!moduleCatalog.length ? (
                      <tr>
                        <td colSpan={4} className="px-4 py-8 text-center text-sm text-muted">No modules in the catalog.</td>
                      </tr>
                    ) : null}
                  </tbody>
                </table>
              </div>
            </Panel>
          </Reveal>
        </>
      ) : null}
    </div>
  );
}

function Breakdown({ title, icon, rows, empty }) {
  return (
    <Panel title={title} icon={icon}>
      {rows.length ? (
        <ul className="space-y-2">
          {rows.map((row) => (
            <li key={row.key} className="flex items-center justify-between gap-3 rounded-lg bg-surface px-3 py-2 text-sm">
              <span className="min-w-0 truncate font-medium text-ink">{row.label}</span>
              <span className="shrink-0 text-base font-black text-brand">{showCount(row.value)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted">{empty}</p>
      )}
    </Panel>
  );
}