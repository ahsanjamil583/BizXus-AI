export function getDefaultPaymentMethod(options = {}) {
  const methods = (options.methods || []).filter((method) => ["cod", "stripe_test"].includes(method.code));
  if (!methods.length) return "";
  return options.defaultMethod && methods.some((method) => method.code === options.defaultMethod)
    ? options.defaultMethod
    : methods[0].code;
}

export function getSelectedPaymentMethod(options = {}, selectedCode = "") {
  const methods = (options.methods || []).filter((method) => ["cod", "stripe_test"].includes(method.code));
  return methods.find((method) => method.code === selectedCode) || methods[0] || null;
}
