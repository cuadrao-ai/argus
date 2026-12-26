import { useEffect, useRef, type SyntheticEvent } from "react";

export const focusLost = () => !document.activeElement || document.activeElement === document.body;
const placeOf = (row: Element) => [...row.parentElement!.children].indexOf(row);
const buttonOf = (row: HTMLElement) => row instanceof HTMLButtonElement ? row : row.querySelector("button");

/**
 * Keeps the keyboard in a list. When the panel of a row closes, or the last row or button used leaves, and the focus
 * would be lost, it goes to that row, else to the row in its place, else to the list. Each row has its `data-row`.
 */
export function useRowFocus(openId: string | null) {
  const list = useRef<HTMLDivElement>(null);
  const used = useRef<{ id?: string; button?: Element; place: number } | null>(null);
  const wasOpen = useRef(openId);
  useEffect(() => {
    const closed = openId === null ? wasOpen.current : null;
    wasOpen.current = openId;
    if (closed !== null && used.current?.id !== closed && focusLost()) used.current = { id: closed, place: -1 };
    const last = used.current;
    if (openId !== null || !last || last.button?.isConnected || !list.current) return;
    const rows = [...list.current.querySelectorAll<HTMLElement>("[data-row]")];
    const own = rows.filter(item => item.dataset.row === last.id);
    if (own.length && closed === null) return;
    if (!own.length) used.current = null;
    const place = Math.min(last.place, Math.max(...rows.map(placeOf)));
    const next = own.length ? own : rows.filter(item => placeOf(item) === place);
    // The table and the phone's cards hold the same rows, and the hidden one refuses the focus.
    for (const target of [...next.map(buttonOf), list.current]) if (focusLost()) target?.focus({ preventScroll: true });
  });
  const remember = (event: SyntheticEvent<HTMLElement>) => {
    if (!(event.target instanceof Element)) return;
    const row = event.target.closest<HTMLElement>("[data-row]"), button = event.target.closest("button");
    // A button outside the rows belongs to the message that stands in their place.
    if (row?.dataset.row) used.current = { id: row.dataset.row, place: placeOf(row) };
    else if (button) used.current = { button, place: 0 };
  };
  return { ref: list, tabIndex: -1, onFocus: remember, onClickCapture: remember };
}
