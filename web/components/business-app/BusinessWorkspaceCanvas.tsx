import type { ReactNode } from "react";
import { WORKSPACE_CANVAS_CLASS } from "@/components/chat/workspace-canvas";

export function BusinessWorkspaceCanvas({ phone, children }: { phone: boolean; children: ReactNode }) {
  return (
    <div className="relative flex h-[100dvh] w-full flex-col" style={phone ? { height: "calc(100dvh - 64px - env(safe-area-inset-bottom))" } : undefined}>
      <div data-testid="workspace-panel-region" className="argus-scrollbar flex-1 overflow-y-auto overscroll-y-contain px-4 pt-[calc(6rem+var(--cuadrao-banner-space,0px))] tablet:px-8 tablet:pt-[calc(var(--workspace-bar,5rem)+2rem+var(--cuadrao-banner-space,0px))]" style={{ paddingBottom: 48 }}>
        <div data-testid="workspace-canvas" data-workspace-canvas="" className={WORKSPACE_CANVAS_CLASS}>{children}</div>
      </div>
    </div>
  );
}
