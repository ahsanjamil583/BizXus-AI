function displayValue(value) {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (Array.isArray(value)) return value.join(", ");
  if (value && typeof value === "object") {
    return [value.name, value.label, value.code, value.path].find((part) => typeof part === "string" && part) || JSON.stringify(value);
  }
  return value;
}

export function CustomFieldValues({ entries = [], compact = false }) {
  const populated = entries.filter(({ value }) => value != null && value !== "" && !(Array.isArray(value) && !value.length));
  if (!populated.length) return null;

  return (
    <dl className={compact ? "space-y-0.5 text-xs text-muted" : "grid gap-3 text-sm sm:grid-cols-2"}>
      {populated.map(({ key, label, value }) => (
        <div key={key} className={compact ? "flex flex-wrap gap-x-1" : "min-w-0 rounded-xl border border-line px-3 py-2"}>
          <dt className="font-semibold">{label}</dt>
          <dd className="break-words">{displayValue(value)}</dd>
        </div>
      ))}
    </dl>
  );
}
