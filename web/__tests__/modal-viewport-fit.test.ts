import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const webRoot = join(import.meta.dir, "..");

describe("modal viewport fit", () => {
  test("keeps feedback inside the dynamic viewport and lets it grow to the screen", () => {
    const source = readFileSync(
      join(webRoot, "components/feedback/FeedbackDialog.tsx"),
      "utf8",
    );

    // Height and scrolling are the shell's now: a sheet below the panel line,
    // a centered dialog above it that grows to the viewport before it scrolls.
    expect(source).toContain("<CenteredDialog");
    const dialog = readFileSync(join(webRoot, "components/ui/CenteredDialog.tsx"), "utf8");
    const panelClass = dialog.match(/role="dialog"[\s\S]*?className=\{`([^`]*)`\}/)?.[1] ?? "";
    expect(panelClass).toContain("max-h-[calc(100dvh-64px)]");
    expect(panelClass).not.toMatch(/\d+px,calc/);
    // The shell stays content-sized unless its caller asks for a floor.
    expect(panelClass).not.toMatch(/(^|\s)(min-)?h-/);
    expect(dialog).toContain('<AdaptivePanel title={title}');
    expect(dialog).toContain("min-h-0 flex-1 flex-col overflow-y-auto");
    expect(source).toContain("minHeight={Math.max(FEEDBACK_MIN_HEIGHT, measuredHeight)}");
    // The actions are pinned outside the scrolling body, so a long form cannot
    // push Submit off the bottom of the screen.
    expect(source).toContain("footer={");
    expect(source).toContain("form={formId}");
  });

  test("keeps the fixed Omnisearch window and full-screen phone within the viewport", () => {
    const source = readFileSync(
      join(webRoot, "components/sidebar/BusinessSearchPalette.tsx"),
      "utf8",
    );

    expect(source).toContain("h-[100dvh] w-full");
    expect(source).toContain("h-[720px] max-h-[calc(100dvh-28px)] w-[1040px]");
    expect(source).toContain("max-w-[calc(100vw-32px)]");
    expect(source).toContain("flex-1 overflow-y-auto");
  });
});
