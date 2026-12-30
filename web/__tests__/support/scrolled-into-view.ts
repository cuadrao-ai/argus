/**
 * What the page brings into view while `run` runs, as `name` says it at that moment.
 * It listens on the prototype nearest to an element, because another test file of the same process can leave its own function there.
 */
export async function scrolledIntoView(run: () => Promise<unknown>, name: (element: HTMLElement, options: ScrollIntoViewOptions) => string): Promise<string[]> {
  const near = HTMLElement.prototype, own = Object.getOwnPropertyDescriptor(near, "scrollIntoView"), seen = new Set<string>();
  near.scrollIntoView = function scroll(options) { seen.add(name(this, typeof options === "object" ? options : {})); };
  try { await run(); } finally { if (own) Object.defineProperty(near, "scrollIntoView", own); else Reflect.deleteProperty(near, "scrollIntoView"); }
  return [...seen];
}
