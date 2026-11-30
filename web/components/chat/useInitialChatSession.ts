"use client";

import { useEffect, useState, type Dispatch, type RefObject, type SetStateAction } from "react";
import { useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import { getMe } from "@/lib/argus-api";
import { commitShellLanguage } from "@/lib/language-features";
import { readActiveConversationRouteState } from "@/lib/chat-conversation-routing";
import { currentAuthLoginPath } from "@/lib/landing-intent";
import type { Message } from "./types";

export type ProfileState =
  | "probing"
  | "established"
  | "unavailable";

type Account = Awaited<ReturnType<typeof getMe>>;

type InitialChatSessionOptions = {
  hasAcceptedUserInputRef: RefObject<boolean>;
  setAccount: Dispatch<SetStateAction<Account | null>>;
  setProfileState: Dispatch<SetStateAction<ProfileState>>;
  setMessages: Dispatch<SetStateAction<Message[]>>;
  setIsHydratingConversation: Dispatch<SetStateAction<boolean>>;
  resetToEmptyChatSurface: () => void;
  navigateConversationTranscript: (
    conversationId: string,
    userId: string,
    options: Readonly<{ bootstrap: boolean; messageId?: string }>,
  ) => Promise<void>;
  cancelActiveNavigation: () => void;
};

export function useInitialChatSession({
  hasAcceptedUserInputRef,
  setAccount,
  setProfileState,
  setMessages,
  setIsHydratingConversation,
  resetToEmptyChatSurface,
  navigateConversationTranscript,
  cancelActiveNavigation,
}: InitialChatSessionOptions): boolean {
  const [initialRoutingSettled, setInitialRoutingSettled] = useState(false);
  const { t, i18n } = useTranslation();
  const router = useRouter();

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const meResponse = await getMe();
        if (cancelled) return;
        setAccount(meResponse);
        await commitShellLanguage(i18n, true, meResponse?.user?.language);
        if (cancelled) return;
        if (meResponse === null) {
          setProfileState("unavailable");
          router.replace(currentAuthLoginPath());
          return;
        }
        setProfileState("established");
        if (hasAcceptedUserInputRef.current) return;
        const activeRoute = readActiveConversationRouteState();
        const activeConversationId = activeRoute.conversationId;
        if (activeConversationId) {
          const userId = meResponse.user.id;
          if (!userId) {
            resetToEmptyChatSurface();
            setInitialRoutingSettled(true);
            return;
          }
          await navigateConversationTranscript(activeConversationId, userId, {
            bootstrap: true,
            messageId: activeRoute.messageId ?? undefined,
          });
          if (!cancelled) setInitialRoutingSettled(true);
          return;
        }

        if (cancelled || hasAcceptedUserInputRef.current) return;
        resetToEmptyChatSurface();
        setInitialRoutingSettled(true);
      } catch {
        if (cancelled) return;
        setProfileState("unavailable");
        router.replace(currentAuthLoginPath());
        setMessages([
          {
            id: "offline",
            role: "ai",
            kind: "text",
            content: t("chat.error_offline"),
          },
        ]);
        setIsHydratingConversation(false);
      }
    })();
    return () => {
      cancelled = true;
      cancelActiveNavigation();
    };
    // Bootstraps the active conversation once; re-running on callback or i18n updates would create noisy chat reloads.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return initialRoutingSettled;
}
