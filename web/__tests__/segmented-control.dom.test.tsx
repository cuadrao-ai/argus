import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

let teardown = async () => {};
beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz" }); Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true }); });
afterEach(async () => { await teardown(); teardown = async () => {}; document.body.innerHTML = ""; });
afterAll(async () => { await GlobalRegistrator.unregister(); });

const SEGMENTS = [{ key: "18", label: "18%" }, { key: "16", label: "16%" }, { key: "exempt", label: "Exento" }];
async function control(props: { value?: string | null; readOnly?: boolean; invalid?: boolean; describedBy?: string } = {}) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { SegmentedControl } = await import("@/components/ui/SegmentedControl");
  const host = document.createElement("div"), chosen: string[] = []; document.body.append(host); const root = createRoot(host);
  await act(async () => root.render(<SegmentedControl label="ITBIS" segments={SEGMENTS} value="18" onChange={key => chosen.push(key)} {...props} />));
  teardown = async () => { await act(async () => root.unmount()); };
  const group = host.querySelector('[role="radiogroup"]')!, segment = (key: string) => host.querySelector<HTMLButtonElement>(`[data-segment="${key}"]`)!;
  return {
    chosen, group, segment,
    tap: (key: string) => act(async () => { segment(key).focus(); segment(key).click(); }),
    arrow: (key: string) => act(async () => { segment(key).focus(); segment(key).dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true })); }),
  };
}

test("a tap or an arrow chooses, and the arrow takes the focus along", async () => {
  const { chosen, tap, arrow } = await control();
  await tap("16"); await arrow("16");
  assert.deepEqual([chosen, document.activeElement?.textContent], [["16", "exempt"], "Exento"]);
});

test("while it only shows its answer, no tap and no arrow changes it, nothing is off, and the focus stays", async () => {
  const { chosen, group, tap, arrow, segment } = await control({ readOnly: true });
  await tap("16"); await arrow("16");
  assert.deepEqual([chosen, document.activeElement?.textContent, segment("16").disabled, group.getAttribute("aria-readonly")], [[], "16%", false, "true"]);
});

test("a message is tied to the group, and with no answer the first choice takes the Tab key", async () => {
  const { group, segment } = await control({ value: null, invalid: true, describedBy: "why" });
  assert.deepEqual([group.getAttribute("aria-invalid"), group.getAttribute("aria-describedby"), segment("18").tabIndex, segment("18").getAttribute("aria-checked"), segment("16").tabIndex], ["true", "why", 0, "false", -1]);
  await teardown(); document.body.innerHTML = "";
  const quiet = await control();
  assert.deepEqual([quiet.group.getAttribute("aria-invalid"), quiet.group.getAttribute("aria-describedby"), quiet.group.getAttribute("aria-readonly")], [null, null, null]);
});
