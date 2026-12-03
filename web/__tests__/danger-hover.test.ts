import { describe, expect, test } from "bun:test";
import { dangerButtonClass } from "@/components/business-app/business-ui";
import { dangerHoverLook } from "@/components/business-app/foundation/presentation";

describe("red actions", () => {
  test("the red pill shows the same hover fill as the red Más row", () => {
    expect(dangerButtonClass.includes(dangerHoverLook)).toBe(true);
    expect(dangerHoverLook).toContain("hover:bg-");
    expect(dangerHoverLook).toContain("dark:hover:bg-");
  });
});
