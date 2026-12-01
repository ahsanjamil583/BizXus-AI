// Only derive presentation from server cart snapshots. Never store an independent basket.
export function chatCartGroups(carts, businessId = null) {
  return (carts || []).filter(cart => !businessId || String(cart.tenantId) === String(businessId)).map(cart => {
    const lines = (cart.itemsDetailed || []).map(item => ({ ...item, quantity: Number(item.quantity || 0), unitPrice: Number(item.unitPrice ?? item.price ?? 0) }));
    const totals = {};
    for (const line of lines) {
      const currency = line.currency || cart.tenant?.settings?.currency || "PKR";
      totals[currency] = (totals[currency] || 0) + line.quantity * line.unitPrice;
    }
    return { ...cart, lines, totals };
  }).filter(cart => cart.lines.length);
}
export const chatCartCount = groups => groups.reduce((sum, group) => sum + group.lines.reduce((count, line) => count + line.quantity, 0), 0);
export const boundedChatQuantity = value => Math.max(1, Math.min(99, Math.floor(Number(value) || 1)));

// A readiness message belongs to the specific basket snapshot returned by the agent.
// If another tab changed the cart, do not display stale readiness or resurrect a draft.
export function matchesChatBasket(groups, basket) {
  if (!basket?.kind) return false;
  if (groups.length && basket.cartVersion !== undefined &&
      (groups.length !== 1 || groups[0].cartVersion !== basket.cartVersion)) return false;
  const actual = groups.flatMap(group => group.lines).map(line => [String(line.lineId || line.id), line.quantity]);
  const expected = (basket.lines || []).map(line => [String(line.lineId || line.itemId), Number(line.quantity)]);
  const ordered = lines => JSON.stringify(lines.sort((a, b) => a[0].localeCompare(b[0])));
  return ordered(actual) === ordered(expected);
}
