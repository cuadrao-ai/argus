import { createContext, startTransition, useContext, useInsertionEffect, useState, type ReactNode } from "react";

// The router as the app meets it: it hears a history step before any screen does, commits the address in a step of its own,
// and React flushes between two window listeners, which run in the order they were added.
const Address = createContext("");
const address = () => window.location.pathname + window.location.search;
let routerMoves: (url: string) => void = () => {};
let writeEntry: History["replaceState"];
export function Router({ children }: { children: ReactNode }) {
  const [url, setUrl] = useState(address);
  useInsertionEffect(() => { routerMoves = setUrl; }, []);
  // Only a changed address is written: here, unlike in a browser, replacing an entry drops the ones after it.
  useInsertionEffect(() => { if (url !== address()) writeEntry(null, "", url); }, [url]);
  return <Address.Provider value={url.split("?")[1] ?? ""}>{children}</Address.Provider>;
}

export function installRouter(flushSync: (run: () => void) => void) {
  const { history } = window;
  writeEntry = history.replaceState.bind(history);
  for (const kind of ["pushState", "replaceState"] as const) {
    const write = history[kind].bind(history);
    history[kind] = (state, unused, next) => {
      if (next) { const to = new URL(String(next), window.location.href); startTransition(() => routerMoves(to.pathname + to.search)); }
      write(state, unused, next);
    };
  }
  const steps: EventListener[] = [() => routerMoves(address())];
  const add = window.addEventListener.bind(window), drop = window.removeEventListener.bind(window);
  window.addEventListener = ((type: string, listener: EventListener, options?: AddEventListenerOptions) => { if (type === "popstate") steps.push(listener); else add(type, listener, options); }) as typeof window.addEventListener;
  window.removeEventListener = ((type: string, listener: EventListener, options?: EventListenerOptions) => { if (type !== "popstate") drop(type, listener, options); else if (steps.includes(listener)) steps.splice(steps.indexOf(listener), 1); }) as typeof window.removeEventListener;
  add("popstate", event => { for (const listener of [...steps]) if (steps.includes(listener)) flushSync(() => listener(event)); });
}

export const useRouterSearch = () => new URLSearchParams(useContext(Address));
