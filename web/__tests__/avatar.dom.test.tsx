import assert from "node:assert/strict";
import { afterAll, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { Avatar, AvatarGroup, initialsOf } from "@/components/ui/Avatar";

beforeAll(() => {
  GlobalRegistrator.register();
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

test("initials take the first and last word, or two letters of one word, or an email's name", () => {
  assert.equal(initialsOf("Lucía Ramírez"), "LR");
  assert.equal(initialsOf("María de los Ángeles Peña"), "MP");
  assert.equal(initialsOf("Marta"), "MA");
  assert.equal(initialsOf("contadora.luna@example.test"), "CL");
  assert.equal(initialsOf(""), "");
  assert.equal(initialsOf(null), "");
});

async function render(node: React.ReactNode) {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () => root.render(node));
  return { host, close: async () => { await act(async () => root.unmount()); host.remove(); } };
}

test("a name gets initials on one stable tint; no name gets the person icon; pending is a dashed ring", async () => {
  const view = await render(<><Avatar name="Lucía Ramírez" testId="a" /><Avatar name="Lucía Ramírez" testId="b" /><Avatar name={null} testId="c" /><Avatar name="x@example.test" status="pending" testId="d" /></>);
  try {
    const [a, b, c, d] = ["a", "b", "c", "d"].map((id) => view.host.querySelector<HTMLElement>(`[data-testid="${id}"]`)!);
    assert.equal(a.textContent, "LR");
    assert.equal(a.style.backgroundColor, b.style.backgroundColor, "the same name keeps the same tint");
    assert.equal(c.dataset.avatar, "icon");
    assert.match(d.className, /border-dashed/);
    assert.equal(d.style.backgroundColor, "");
  } finally { await view.close(); }
});

test("a group shows up to its max and counts the rest as +N, named for assistive tech", async () => {
  const view = await render(<AvatarGroup label="5 personas" max={3} people={["Ana", "Beto", "Carla", "Dario", "Eva"].map((name) => ({ name }))} />);
  try {
    const group = view.host.querySelector('[role="img"]')!;
    assert.equal(group.getAttribute("aria-label"), "5 personas");
    assert.match(group.textContent ?? "", /\+2$/);
  } finally { await view.close(); }
});

test("a saved color wins over the name tint, including the neutral saved theme", async () => {
  const view = await render(<><Avatar name="Ana Luna" theme="plum" testId="saved" /><Avatar name="Other Name" theme="plum" testId="renamed" /><Avatar name="Ana Luna" theme="ocean" testId="neutral" /><Avatar name="Ana Luna" testId="fallback" /></>);
  try {
    const [saved, renamed, neutral, fallback] = ["saved", "renamed", "neutral", "fallback"].map((id) => view.host.querySelector<HTMLElement>(`[data-testid="${id}"]`)!);
    assert.equal(saved.style.backgroundColor, "#DAF1DE");
    assert.equal(renamed.style.backgroundColor, saved.style.backgroundColor);
    assert.equal(neutral.style.backgroundColor, "");
    assert.match(neutral.className, /bg-\[#191c1f\]/);
    assert.equal(fallback.style.backgroundColor, "#e3ebe1");
  } finally { await view.close(); }
});

test("one signed photo shown on many rows downloads once and renders inline", async () => {
  const realFetch = globalThis.fetch;
  const asked: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    asked.push(String(input));
    return new Response(new Blob([new Uint8Array([137, 80, 78, 71])], { type: "image/png" }), { status: 200 });
  }) as typeof fetch;
  const src = "https://storage.example.test/object/sign/people/ana.png?token=one";
  const view = await render(<>{["a", "b", "c"].map((id) => <Avatar key={id} name="Ana Luna" src={src} testId={id} />)}</>);
  try {
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
    const sources = ["a", "b", "c"].map((id) => view.host.querySelector<HTMLImageElement>(`[data-testid="${id}"]`)?.getAttribute("src") ?? "");
    assert.deepEqual(asked, [src]);
    assert.ok(sources.every((value) => value.startsWith("data:image/png")), "every row shows the inline image");
  } finally {
    globalThis.fetch = realFetch;
    await view.close();
  }
});
