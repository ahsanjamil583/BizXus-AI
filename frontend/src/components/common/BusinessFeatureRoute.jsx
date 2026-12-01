import { Link } from "react-router-dom";

import { useModules } from "../../context/ModuleContext.jsx";
import { useTenant } from "../../context/TenantContext.jsx";
import { humanizeModuleCode } from "../../utils/moduleMeta.js";

export function BusinessFeatureRoute({ code, children }) {
  const { selectedTenant } = useTenant();
  const { hasModule, isLoadingModules, modulesLoadFailed, refreshTenantModules } = useModules();

  if (!selectedTenant || hasModule(code)) return children;
  if (isLoadingModules) return <p role="status" className="text-sm text-muted">Checking feature settings...</p>;
  if (modulesLoadFailed) {
    return (
      <div className="space-y-3 text-sm" role="alert">
        <p>Feature settings could not be loaded.</p>
        <button type="button" className="ui-btn-secondary" onClick={() => refreshTenantModules(selectedTenant.id).catch(() => {})}>Retry</button>
      </div>
    );
  }
  return (
    <section className="space-y-3 rounded-2xl border border-line bg-white p-6">
      <h2 className="font-bold text-ink">{humanizeModuleCode(code)} is off for this business</h2>
      <Link className="inline-flex rounded-xl bg-brand px-4 py-2 text-sm font-bold text-white" to="/dashboard/modules">
        Open Features &amp; Modules
      </Link>
    </section>
  );
}
