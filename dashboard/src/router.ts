import { useSyncExternalStore } from "react";

// The page and its filters live after the # of the address, such as #/messages?status=DEAD.
// So the back button works, and a view can be sent to a colleague as a link.

function subscribe(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

export function useRoute() {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash);
  const [path = "", query = ""] = hash.replace(/^#\/?/, "").split("?");
  return { parts: path.split("/").filter(Boolean), query: new URLSearchParams(query) };
}

export function href(path: string, query?: URLSearchParams | Record<string, string>) {
  const text = new URLSearchParams(query).toString();
  return `#/${path}${text ? `?${text}` : ""}`;
}

/** Changes the address without a new entry in the history, for typing in a filter. */
export function replaceRoute(target: string) {
  window.history.replaceState(null, "", target);
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}
