import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
describe("chat submission", () => {
  test("keeps a composer draft when admission is blocked before send", () => {
    const composer = readFileSync(
      join(import.meta.dir, "../components/chat/ChatInput.tsx"),
      "utf-8",
    );

    expect(composer).toContain("const accepted = await onSend");
    expect(composer).toContain("if (accepted === false) return");
  });

  test("does not consume a confirmation action before admission", () => {
    const chat = readFileSync(
      join(import.meta.dir, "../components/chat/ChatInterface.tsx"),
      "utf-8",
    );
    const handleAction = chat.slice(
      chat.indexOf("const handleAction ="),
      chat.indexOf("// ── Chat options helpers"),
    );

    expect(handleAction).not.toContain("confirmationActionEffectFromAction");
    expect(chat).toContain("consumeConfirmationActionOnMessages");
  });

});

describe("no send is refused in silence", () => {
  // The class, not the two instances: any path that declines a real message
  // has to leave the person something to react to. Two refusals are allowed
  // to stay quiet because nothing was asked of Argus, and they are named here
  // so a new silent one cannot hide among them.
  const chat = readFileSync(
    join(import.meta.dir, "../components/chat/ChatInterface.tsx"),
    "utf-8",
  );
  const SILENT_BY_DESIGN = [
    "if (!trimmed) return false;",
    "if (sendAdmissionInFlightRef.current || isStreamingResponse) {",
  ];

  function sendHandlerBody() {
    const start = chat.indexOf("const handleSend = async (");
    expect(start).toBeGreaterThan(-1);
    const end = chat.indexOf("\n  const ", start + 40);
    expect(end).toBeGreaterThan(start);
    return chat.slice(start, end);
  }

  test("every bare refusal in the send handler is one of the named exceptions", () => {
    const body = sendHandlerBody();
    const lines = body.split("\n");
    const bare: string[] = [];
    let scanned = 0;
    lines.forEach((line, index) => {
      if (!/^\s*return false;\s*$/.test(line)) return;
      scanned += 1;
      // Surfaced here, or delegated to admitSend, which surfaces on its own
      // for every refusal that is not a superseded admission. The sibling
      // block above is what holds admitSend to that.
      const preceding = lines.slice(Math.max(0, index - 8), index + 1).join("\n");
      if (
        /refuseSend|showToast|onGateError|admitSend/.test(
          preceding,
        )
      ) {
        return;
      }
      if (SILENT_BY_DESIGN.some((allowed) => preceding.includes(allowed))) return;
      bare.push(
        `${index + 1}: ${lines.slice(Math.max(0, index - 1), index + 1).join(" / ").trim()}`,
      );
    });
    // Guards the scan itself: an empty result has to mean every refusal was
    // classified, not that the slice found none to look at.
    expect(lines.length).toBeGreaterThan(200);
    expect(scanned).toBeGreaterThanOrEqual(2);
    expect(bare).toEqual([]);
  });

  test("the busy refusal says the same thing on both paths", () => {
    const body = sendHandlerBody();
    const busy = body.match(/refuseSend\("chat\.send_busy", SEND_BUSY_FALLBACK\)/g) ?? [];
    expect(busy.length).toBe(2);
  });
});
