"use client";

import { useSyncExternalStore } from "react";

/** A failure speaks here only when its original surface is gone. */
export type ToastKind = "info" | "success" | "error";
export type ToastAction = { label: string; run: () => void };
export type ToastInput = { kind: ToastKind; text: string; } & ({ action: ToastAction; scope: string } | { action?: undefined; scope?: string });
export type Toast = ToastInput & { id: number };
export type ToastExit = { toast: Toast; reason: "dismiss" | "overflow"; index: number; until: number };

const DECK_LIMIT = 3;
export const TOAST_EXIT_MS = { dismiss: 180, overflow: 220 } as const;

export function toastDuration(toast: ToastInput): number {
  return toast.action ? 8000 : 4000;
}

type Clock = { remaining: number; started: number | null };
let toasts: readonly Toast[] = [];
let exits: readonly ToastExit[] = [];
let nextId = 0;
let timer: ReturnType<typeof setTimeout> | null = null;
let viewports = 0, deckPaused = false;
let watchingVisibility = false;
const clocks = new Map<number, Clock>();
const listeners = new Set<() => void>();

const paused = () => !viewports || deckPaused || (typeof document !== "undefined" && document.hidden);

function syncClocks() {
  const at = Date.now();
  const stopped = paused();
  for (const clock of clocks.values()) {
    if (stopped && clock.started !== null) {
      clock.remaining = Math.max(0, clock.remaining - (at - clock.started));
      clock.started = null;
    } else if (!stopped && clock.started === null) {
      clock.started = at;
    }
  }
  schedule();
}

function schedule() {
  if (timer !== null) clearTimeout(timer);
  timer = null;
  const watch = viewports > 0 && toasts.length > 0;
  if (typeof document !== "undefined" && watchingVisibility !== watch) {
    watchingVisibility = watch;
    if (watchingVisibility) document.addEventListener("visibilitychange", syncClocks);
    else document.removeEventListener("visibilitychange", syncClocks);
  }
  if (!viewports) return;
  let due = Infinity;
  for (const clock of clocks.values()) {
    if (clock.started !== null) due = Math.min(due, clock.started + clock.remaining);
  }
  for (const exit of exits) due = Math.min(due, exit.until);
  if (Number.isFinite(due)) timer = setTimeout(tick, Math.max(0, due - Date.now()));
}

function publish() {
  schedule();
  listeners.forEach(listener => listener());
}

function retire(removed: ReadonlySet<number>, reason: ToastExit["reason"], at = Date.now()) {
  const departing = toasts.flatMap((toast, index) => {
    if (!removed.has(toast.id)) return [];
    clocks.delete(toast.id);
    // Keep the card for its exit motion, never its action or scope.
    return [{ toast: { id: toast.id, kind: toast.kind, text: toast.text }, reason, index, until: at + TOAST_EXIT_MS[reason] }];
  });
  if (!departing.length) return;
  toasts = toasts.filter(toast => !removed.has(toast.id));
  exits = [...(reason === "overflow" ? exits.filter(exit => exit.reason !== "overflow") : exits), ...departing];
}

function tick() {
  timer = null;
  const at = Date.now();
  exits = exits.filter(exit => exit.until > at);
  const done = new Set(toasts.filter(toast => toastTimeLeft(toast.id, at) === 0).map(toast => toast.id));
  retire(done, "dismiss", at);
  publish();
}

export function mountToastViewport() {
  viewports++;
  syncClocks();
  return () => {
    if (--viewports > 0) return;
    deckPaused = false;
    syncClocks();
    // Strict Mode can restore the viewport in the same commit.
    queueMicrotask(() => { if (!viewports) clearToasts(); });
  };
}

export function setToastDeckPaused(next: boolean) {
  if (deckPaused === next) return;
  deckPaused = next;
  syncClocks();
}

export function toastTimeLeft(id: number, at = Date.now()): number {
  const clock = clocks.get(id);
  return clock ? Math.max(0, clock.remaining - (clock.started === null ? 0 : at - clock.started)) : 0;
}

/** Replace an explicit prior result when its caller already owns a merged batch. */
export function showToast({ replaces, ...input }: ToastInput & { replaces?: number }): number {
  const prior = toasts.findIndex(toast => toast.id === replaces);
  const started = paused() ? null : Date.now();
  if (prior !== -1) {
    const id = toasts[prior].id;
    toasts = [{ ...input, id }, ...toasts.filter(toast => toast.id !== id)];
    clocks.set(id, { remaining: toastDuration(input), started });
    publish();
    return id;
  }
  const duplicate = !input.action && toasts.find(toast => !toast.action && toast.kind === input.kind && toast.text === input.text);
  if (duplicate) {
    clocks.set(duplicate.id, { remaining: toastDuration(input), started });
    schedule();
    return duplicate.id;
  }
  const id = ++nextId;
  toasts = [{ ...input, id }, ...toasts];
  const oldest = toasts[DECK_LIMIT];
  if (oldest) retire(new Set([oldest.id]), "overflow");
  clocks.set(id, { remaining: toastDuration(input), started });
  publish();
  return id;
}

export function dismissToast(id: number) {
  if (!clocks.has(id)) return;
  retire(new Set([id]), "dismiss");
  publish();
}

export function runToastAction(id: number) {
  const action = toasts.find(toast => toast.id === id)?.action;
  if (!action) return;
  dismissToast(id);
  action.run();
}

export function clearToastScope(scope: string) {
  const gone = toasts.filter(toast => toast.scope === scope && toast.action);
  if (!gone.length) return;
  retire(new Set(gone.map(toast => toast.id)), "dismiss");
  publish();
}

/** For tests and for leaving a Business: nothing from before stays on screen. */
export function clearToasts() {
  if (!toasts.length && !exits.length) return;
  toasts = [];
  exits = [];
  clocks.clear();
  publish();
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};
const snapshot = () => toasts;
const exitSnapshot = () => exits;

export function useToasts(): readonly Toast[] {
  return useSyncExternalStore(subscribe, snapshot, snapshot);
}

export function useToastExits(): readonly ToastExit[] {
  return useSyncExternalStore(subscribe, exitSnapshot, exitSnapshot);
}

/**
 * The CSS `linear()` curve of a damped spring released from rest, and how long
 * it takes to settle within 0.1%. Stiffness 180 and damping 20 (mass 1) is the
 * toast stack's spring: a small overshoot, then rest.
 */
export function springEasing(stiffness = 180, damping = 20, mass = 1, samples = 48): { easing: string; durationMs: number } {
  const omega = Math.sqrt(stiffness / mass);
  const zeta = damping / (2 * Math.sqrt(stiffness * mass));
  const decay = zeta * omega;
  const settle = Math.log(1000) / decay;
  const at = (time: number) => {
    if (zeta >= 1) return 1 - Math.exp(-omega * time) * (1 + omega * time);
    const damped = omega * Math.sqrt(1 - zeta * zeta);
    return 1 - Math.exp(-decay * time) * (Math.cos(damped * time) + (decay / damped) * Math.sin(damped * time));
  };
  const points = Array.from({ length: samples + 1 }, (_, index) => at((settle * index) / samples).toFixed(4));
  points[points.length - 1] = "1";
  return { easing: `linear(${points.join(", ")})`, durationMs: Math.round(settle * 1000) };
}
