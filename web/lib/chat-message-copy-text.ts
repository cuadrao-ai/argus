import type { TFunction } from "i18next";
import type { Message } from "@/components/chat/types";
import { normalizeAssistantDisplayText } from "./chat-display-text";
import { resultMessageReadoutText } from "./result-readout-display";
import { recoveryDisplayCopyText, recoveryNoticeUnderAnswer } from "./chat-recovery-display";
import { toolCardCopyText } from "./tool-result-card";

/** Copy consumes the same localized frame/card view as the transcript. */
export function chatMessageCopyText(message: Message, t: TFunction, locale: string): string {
  const readout = resultMessageReadoutText(message, t, locale);
  if (readout !== null) return readout;
  const underAnswer = message.role !== "user" && recoveryNoticeUnderAnswer(message.recoveryDisplay);
  if (message.role !== "user" && !underAnswer) {
    const recovery = recoveryDisplayCopyText(message.recoveryDisplay, t, locale);
    if (recovery) return normalizeAssistantDisplayText(recovery);
  }
  const notice = underAnswer ? recoveryDisplayCopyText(message.recoveryDisplay, t, locale) : null;
  const text = [message.content ?? "", ...(message.toolResultCards ?? []).filter((card) => card.card_type !== "backtest").map((card) => toolCardCopyText(card, t, locale)), notice ?? ""].filter(Boolean).join("\n\n");
  return message.role === "user" ? text : normalizeAssistantDisplayText(text);
}
