export type KeyboardShortcutEvent = Pick<
  KeyboardEvent,
  "altKey" | "code" | "ctrlKey" | "key" | "metaKey" | "repeat" | "shiftKey"
>;

export function keyboardShortcutHintDisplay(
  id: "omnisearch" | "open_settings",
  usesCommandKey: boolean,
): string {
  if (id === "omnisearch") return usesCommandKey ? "⌘K" : "Ctrl+K";
  return usesCommandKey ? "⌘⇧;" : "Ctrl⇧;";
}

export function quickJumpHintDisplay(
  number: number,
  usesCommandKey: boolean,
): string {
  return usesCommandKey ? `⌘⌥${number}` : `Ctrl+Shift+${number}`;
}

export function isKeyboardShortcutHintModifierActive(
  event: KeyboardShortcutEvent,
  usesCommandKey: boolean,
): boolean {
  if (usesCommandKey) return event.metaKey && !event.ctrlKey;
  return event.ctrlKey && !event.metaKey && !event.altKey;
}

export function isQuickJumpModifierActive(
  event: KeyboardShortcutEvent,
  usesCommandKey: boolean,
): boolean {
  if (usesCommandKey) {
    return event.metaKey && !event.ctrlKey;
  }
  return event.ctrlKey && event.shiftKey && !event.metaKey && !event.altKey;
}

export function quickJumpIndexForEvent(
  event: KeyboardShortcutEvent,
  usesCommandKey: boolean,
): number | null {
  if (event.repeat) return null;
  const modifierMatches = usesCommandKey
    ? event.metaKey && event.altKey && !event.ctrlKey && !event.shiftKey
    : event.ctrlKey && event.shiftKey && !event.metaKey && !event.altKey;
  const match = /^Digit([1-9])$/.exec(event.code);
  return modifierMatches && match ? Number(match[1]) - 1 : null;
}


export type WorkspaceKeyboardShortcut = Readonly<{
  id: string;
  label: string;
  code: string;
  keyLabel: string;
  shift?: boolean;
  jumpIndex?: number;
  run?: () => boolean;
}>;

export function matchesWorkspaceShortcut(shortcut: WorkspaceKeyboardShortcut, event: KeyboardShortcutEvent, command: boolean): boolean {
  if (event.repeat) return false;
  if (shortcut.jumpIndex !== undefined) return quickJumpIndexForEvent(event, command) === shortcut.jumpIndex;
  const primary = command ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey;
  return primary && !event.altKey && event.shiftKey === Boolean(shortcut.shift) && event.code === shortcut.code;
}

export function workspaceShortcutKeys(shortcut: WorkspaceKeyboardShortcut, command: boolean): readonly string[] {
  if (shortcut.jumpIndex !== undefined) return command ? ["⌘", "⌥", String(shortcut.jumpIndex + 1)] : ["Ctrl", "Shift", String(shortcut.jumpIndex + 1)];
  return [command ? "⌘" : "Ctrl", ...(shortcut.shift ? [command ? "⇧" : "Shift"] : []), shortcut.keyLabel];
}

export function isWorkspaceTypingTarget(target: EventTarget | null): boolean {
  return Boolean((target as HTMLElement | null)?.closest?.('input, textarea, select, [contenteditable]:not([contenteditable="false"]), [role="textbox"]'));
}

export function workspaceKeyboardTargetBlocked(event: KeyboardEvent): boolean {
  return event.defaultPrevented || event.repeat || event.isComposing || event.keyCode === 229 || isWorkspaceTypingTarget(event.target);
}

export function workspaceShortcutMatchesQuery(shortcut: WorkspaceKeyboardShortcut, command: boolean, query: string): boolean {
  const normalize = (value: string) => value.toLocaleLowerCase().replace(/⌘|command|cmd/g, "meta").replace(/⌥|option/g, "alt").replace(/⇧/g, "shift").replace(/control/g, "ctrl").replace(/[+\s]/g, "");
  return normalize(`${shortcut.label} ${workspaceShortcutKeys(shortcut, command).join(" ")} ${shortcut.code}`).includes(normalize(query));
}
