import { useCallback, useEffect, useRef, useState } from "react";
import { getCustomerCart, removeCartItem, updateCartItem } from "../../services/customerPortalApi.js";
import { getApiErrorMessage } from "../../services/apiError.js";
import { boundedChatQuantity } from "./chatCartState.js";

export function useChatCart() {
  const [carts, setCarts] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [mutating, setMutating] = useState(false);
  const serial = useRef(0);
  const editing = useRef(false);
  const alive = useRef(false);
  const refresh = useCallback(async () => {
    if (editing.current) return;
    const id = ++serial.current;
    setLoading(true); setError("");
    try {
      const data = await getCustomerCart();
      if (alive.current && id === serial.current) setCarts(data);
    } catch (err) {
      if (alive.current && id === serial.current) setError(getApiErrorMessage(err, "Unable to refresh your cart."));
    } finally { if (alive.current && id === serial.current) setLoading(false); }
  }, []);
  useEffect(() => {
    alive.current = true; refresh();
    const onFocus = () => { if (document.visibilityState === "visible") refresh(); };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onFocus);
    return () => { alive.current = false; serial.current++; window.removeEventListener("focus", onFocus); document.removeEventListener("visibilitychange", onFocus); };
  }, [refresh]);
  async function mutate(lineRef, quantity) {
    if (editing.current) return false;
    editing.current = true; serial.current++; setLoading(false); setMutating(true); setError("");
    try {
      const data = quantity == null ? await removeCartItem(lineRef, { chatEdit: true }) : await updateCartItem(lineRef, { quantity: boundedChatQuantity(quantity) }, { chatEdit: true });
      if (alive.current) setCarts(data);
      return true;
    } catch (err) {
      if (alive.current) setError(getApiErrorMessage(err, "Unable to update your cart. Refresh before trying again."));
      return false;
    } finally { editing.current = false; if (alive.current) setMutating(false); }
  }
  return { carts, error, loading, mutating, refresh, mutate };
}
