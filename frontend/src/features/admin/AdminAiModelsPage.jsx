import { useEffect, useState } from "react";
import { ArrowRight, Cpu, KeyRound, Save, ShieldCheck } from "lucide-react";

import { getAdminAiModels, updateAdminAiModels } from "../../services/adminApi.js";
import { getApiErrorMessage } from "../../services/apiError.js";
import { AdminHeader, Notice } from "./adminUi.jsx";

const providers = { groq: "Groq", nvidia: "NVIDIA" };

function initialFields(settings) {
  return Object.fromEntries(Object.keys(providers).map(id => [
    id, { model: settings.providers[id].model, apiKey: "", removeKey: false },
  ]));
}

function ProviderCard({ id, status, value, selected, active, canSaveKeys, onSelect, onChange }) {
  const name = providers[id];
  const configured = !value.removeKey && (status.hasKey || Boolean(value.apiKey.trim()));
  const keyLabel = value.removeKey ? "Removal pending"
    : value.apiKey.trim() ? "Key ready to save"
      : status.hasKey ? (status.keySource === "environment" ? "Server key configured" : "Key saved")
        : status.keySource === "unavailable" ? "Saved key unavailable" : "Key required";

  return (
    <section aria-labelledby={`${id}-title`} className="min-w-0 rounded-2xl border border-line bg-white p-5 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <span className={`grid h-11 w-11 place-items-center rounded-xl ${id === "groq" ? "bg-orange-50 text-orange-700" : "bg-emerald-50 text-emerald-700"}`}>
            <Cpu size={21} aria-hidden="true" />
          </span>
          <h2 id={`${id}-title`} className="text-lg font-extrabold text-ink">{name}</h2>
        </div>
        <span className={`rounded-full px-3 py-1 text-xs font-semibold ${active ? "bg-emerald-50 text-emerald-800" : "bg-surface text-muted"}`}>
          {active ? "Active provider" : keyLabel}
        </span>
      </div>
      <div className="mt-6 space-y-4">
        <label className="block text-sm font-semibold text-ink" htmlFor={`${id}-model`}>
          Model ID
          <input id={`${id}-model`} className="form-input mt-1 w-full font-mono" value={value.model}
            required maxLength={180} autoComplete="off" spellCheck={false} onChange={event => onChange({ model: event.target.value })} />
        </label>
        <div>
          <label className="block text-sm font-semibold text-ink" htmlFor={`${id}-key`}>{name} API key</label>
          <input id={`${id}-key`} type="password" autoComplete="new-password" spellCheck={false} maxLength={512}
            className="form-input mt-1 w-full font-mono" value={value.apiKey} disabled={!canSaveKeys || value.removeKey}
            placeholder={status.hasKey && !value.removeKey ? "••••••••••••••••" : "Paste API key"}
            onChange={event => onChange({ apiKey: event.target.value })} />
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs text-muted">{keyLabel}</p>
            {(status.hasKey || status.keySource === "unavailable") && (
              <button type="button" className="text-xs font-semibold text-brand hover:underline"
                onClick={() => onChange({ apiKey: "", removeKey: !value.removeKey })}>
                {value.removeKey ? "Undo removal" : "Remove key"}
              </button>
            )}
          </div>
        </div>
        <label className="flex items-center gap-2 border-t border-line-soft pt-4 text-sm font-semibold text-ink">
          <input type="radio" name="preferredProvider" value={id} checked={selected}
            disabled={id === "nvidia" && !configured} onChange={onSelect} />
          Use {name} as default
        </label>
      </div>
    </section>
  );
}

export function AdminAiModelsPage() {
  const [settings, setSettings] = useState(null);
  const [fields, setFields] = useState({});
  const [preferred, setPreferred] = useState("groq");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    getAdminAiModels().then(data => {
      if (!active) return;
      setSettings(data);
      setFields(initialFields(data));
      setPreferred(data.preferredProvider);
    }).catch(requestError => {
      if (active) setError(getApiErrorMessage(requestError, "Unable to load AI model settings."));
    });
    return () => { active = false; };
  }, []);

  function changeProvider(id, changes) {
    setNotice("");
    setFields(current => ({ ...current, [id]: { ...current[id], ...changes } }));
  }

  async function save(event) {
    event.preventDefault();
    if (busy) return;
    setError("");
    setNotice("");
    setBusy(true);
    const payload = {};
    if (preferred !== settings.preferredProvider) payload.preferredProvider = preferred;
    for (const id of Object.keys(providers)) {
      const entry = fields[id];
      const update = {};
      if (entry.model.trim() !== settings.providers[id].model) update.model = entry.model.trim();
      if (entry.apiKey.trim()) update.apiKey = entry.apiKey.trim();
      if (entry.removeKey) update.removeKey = true;
      if (Object.keys(update).length) payload[id] = update;
    }
    try {
      const result = await updateAdminAiModels(payload);
      setSettings(result);
      setFields(initialFields(result));
      setPreferred(result.preferredProvider);
      setNotice("AI model settings saved.");
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "Unable to save AI model settings."));
    } finally {
      setBusy(false);
    }
  }

  const selected = providers[settings?.activeProvider] || (settings?.legacyOpenAiAvailable ? "OpenAI" : "Rules-based replies");
  const waiting = !settings && !error;
  const dirty = settings && (preferred !== settings.preferredProvider || Object.keys(providers).some(id =>
    fields[id].model.trim() !== settings.providers[id].model || fields[id].apiKey.trim() || fields[id].removeKey
  ));

  return (
    <div className="mx-auto w-full max-w-5xl">
      <AdminHeader title="AI Model Settings" icon={Cpu}
        description="Configure the providers used for business chat and marketplace search." />
      {error && <div role="alert"><Notice tone="error">{error}</Notice></div>}
      {notice && <div role="status"><Notice tone="success">{notice}</Notice></div>}
      {waiting && <p role="status" className="py-4 text-sm text-muted">Loading AI model settings…</p>}
      {settings && (
        <form onSubmit={save} className="mt-5 space-y-5">
          <div className="flex flex-wrap items-center gap-4 rounded-2xl bg-ink px-5 py-4 text-white sm:px-6">
            <div><p className="text-xs text-slate-300">Active provider</p><p className="font-bold">{selected}</p></div>
            {settings.fallbackProvider && (
              <>
                <ArrowRight size={16} className="text-slate-400" aria-hidden="true" />
                <div><p className="text-xs text-slate-300">Fallback</p><p className="font-bold">{providers[settings.fallbackProvider]}</p></div>
              </>
            )}
          </div>
          {!settings.canSaveKeys && <Notice>To save API keys, set AI_SETTINGS_ENCRYPTION_KEY or a private, persistent JWT_SECRET_KEY on the backend.</Notice>}
          <fieldset disabled={busy} className="space-y-5">
            <legend className="sr-only">Provider configuration</legend>
            <div className="grid gap-4 md:grid-cols-2">
              {Object.keys(providers).map(id => (
                <ProviderCard key={id} id={id} status={settings.providers[id]} value={fields[id]}
                  active={settings.activeProvider === id} selected={preferred === id} canSaveKeys={settings.canSaveKeys}
                  onChange={changes => changeProvider(id, changes)} onSelect={() => { setPreferred(id); setNotice(""); }} />
              ))}
            </div>
            <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-line bg-white px-5 py-4">
              <p className="flex items-center gap-2 text-xs text-muted">
                {settings.canSaveKeys ? <ShieldCheck size={16} aria-hidden="true" /> : <KeyRound size={16} aria-hidden="true" />}
                Saved API keys are encrypted and hidden.
              </p>
              <button className="ui-btn-primary inline-flex items-center gap-2 disabled:opacity-50" disabled={!dirty || busy} type="submit">
                <Save size={16} aria-hidden="true" />{busy ? "Saving…" : "Save settings"}
              </button>
            </div>
          </fieldset>
        </form>
      )}
    </div>
  );
}
