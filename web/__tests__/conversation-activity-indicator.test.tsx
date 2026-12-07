import { describe, expect, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import { ConversationActivityIndicator, type ReceiptActivityPresentation } from "../components/chat/ConversationActivityIndicator";

const renderIndicator = (presentation: ReceiptActivityPresentation) =>
  renderToStaticMarkup(<ConversationActivityIndicator presentation={presentation} />);

describe("receipt activity indicator", () => {
  test("uses a calm open ring and disables its motion for reduced-motion users", () => {
    const html = renderIndicator("working");

    expect(html).toContain("lucide-loader-circle");
    expect(html).toContain("animate-spin");
    expect(html).toContain("motion-reduce:animate-none");
    expect(html).toContain('aria-hidden="true"');
  });

  test("uses the established teal dot for new activity", () => {
    const html = renderIndicator("new_activity");
    expect(html).toContain('data-activity-dot="true"');
    expect(html).toContain("bg-[#70a38d]");
    expect(html).toContain("dark:bg-[#9bc6b4]");
  });

  test("renders no marker for idle receipts", () => {
    expect(renderIndicator("none")).toBe("");
  });
});
