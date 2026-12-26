"use client";

import { useEffect, useLayoutEffect, useRef, useState, type ChangeEvent } from "react";
import {
  currencyChange,
  displayForValue,
  editMoney,
  fallbackEdit,
  formatMoney,
  localeUsesCommaDecimal,
  nextRenderedHistory,
  readMoney,
  textForParentValue,
  type MoneyEditInput,
  type MoneyProblem,
  type MoneyRules,
} from "@/lib/money-entry";

export type MoneyInputChange = { value: string | null; invalid: boolean };

const INSERTS = new Set(["insertText", "insertReplacementText", "insertFromPaste", "insertFromDrop", "insertFromYank"]);
const DELETES: Record<string, "backward" | "forward"> = {
  deleteContentBackward: "backward",
  deleteContentForward: "forward",
  deleteByCut: "backward",
  deleteByDrag: "backward",
  deleteContent: "backward",
};

type MoneyEntry = Omit<MoneyRules, "commaDecimal"> & {
  /** Canonical dot-decimal value, or null for empty. */
  value: string | null;
  onValueChange: (change: MoneyInputChange) => void;
};

/** How a number is typed in every field that holds one: what never lands, where the cursor stays, how it reads once it is left. The field gives the look and the words. */
export function useMoneyEntry({ value, onValueChange, ...limits }: MoneyEntry) {
  const { currency } = limits;
  const inputRef = useRef<HTMLInputElement>(null);
  const pendingCaret = useRef<number | null>(null);
  const rules: MoneyRules = { ...limits, commaDecimal: typeof navigator !== "undefined" && localeUsesCommaDecimal(navigator.language) };
  const [text, setText] = useState(() => displayForValue(value, rules));
  const [problem, setProblem] = useState<MoneyProblem | null>(null);
  const [currencyNote, setCurrencyNote] = useState(false);
  const [seenValue, setSeenValue] = useState(value);
  const [parentReplacements, setParentReplacements] = useState(0);
  if (value !== seenValue) {
    setSeenValue(value);
    const replaced = textForParentValue(text, value, rules);
    if (replaced !== null) {
      setParentReplacements((count) => count + 1);
      setText(replaced);
      setProblem(null);
      setCurrencyNote(false);
    }
  }

  // Texts this field has rendered, so an undo or redo that restores one is
  // recognized as the field's own grouping.
  const rendered = useRef<string[]>([]);
  const seenReplacements = useRef(0);
  useLayoutEffect(() => {
    const parentReplaced = seenReplacements.current !== parentReplacements;
    seenReplacements.current = parentReplacements;
    rendered.current = nextRenderedHistory(rendered.current, text, parentReplaced);
  }, [text, parentReplacements]);

  const commit = (next: string, caret: number | null, nextProblem: MoneyProblem | null) => {
    pendingCaret.current = caret;
    setText(next);
    setProblem(nextProblem);
    setCurrencyNote(false);
    const reading = readMoney(next, rules);
    onValueChange({ value: reading.value, invalid: reading.problem !== null });
  };

  // The native beforeinput listener is attached once and reads the current render through this ref.
  const latest = useRef({ text, rules, onValueChange, commit });
  useLayoutEffect(() => {
    latest.current = { text, rules, onValueChange, commit };
  });

  const seenCurrency = useRef(currency);
  useEffect(() => {
    if (seenCurrency.current === currency) return;
    const previous = seenCurrency.current;
    seenCurrency.current = currency;
    const change = currencyChange(latest.current.text, previous, latest.current.rules);
    setProblem(change.problem);
    setCurrencyNote(change.note);
    latest.current.onValueChange({ value: change.value, invalid: change.invalid });
  }, [currency]);

  useLayoutEffect(() => {
    const input = inputRef.current;
    if (pendingCaret.current === null || !input || document.activeElement !== input) return;
    input.setSelectionRange(pendingCaret.current, pendingCaret.current);
    pendingCaret.current = null;
  });

  useEffect(() => {
    const input = inputRef.current;
    if (!input) return;
    const onBeforeInput = (event: InputEvent) => {
      if (event.isComposing) return;
      let edit: MoneyEditInput;
      if (INSERTS.has(event.inputType)) {
        edit = { type: "insert", text: event.data ?? event.dataTransfer?.getData("text/plain") ?? "" };
      } else if (DELETES[event.inputType]) {
        edit = { type: "delete", direction: DELETES[event.inputType] };
      } else {
        return;
      }
      event.preventDefault();
      const { text: current, rules: currentRules, commit: apply } = latest.current;
      const start = input.selectionStart ?? current.length;
      const end = input.selectionEnd ?? start;
      const result = editMoney(current, start, end, edit, currentRules);
      if (result.kind === "accept") apply(result.display, result.caret, result.problem);
      else if (result.kind === "reject") setProblem(result.problem);
    };
    input.addEventListener("beforeinput", onBeforeInput);
    return () => input.removeEventListener("beforeinput", onBeforeInput);
  }, []);

  const onChange = (event: ChangeEvent<HTMLInputElement>) => {
    const raw = event.target.value;
    const result = fallbackEdit(raw, event.target.selectionStart ?? raw.length, rules, rendered.current);
    if (result.kind === "accept") commit(result.display, result.caret, null);
    else if (result.kind === "reject") setProblem(result.problem);
  };

  const onBlur = () => {
    const reading = readMoney(text, rules);
    if (reading.problem) {
      setProblem(reading.problem);
      return;
    }
    const formatted = formatMoney(text, rules);
    if (formatted !== text) commit(formatted, null, null);
  };

  return {
    field: { ref: inputRef, value: text, onChange, onBlur },
    problem,
    currencyNote,
    /** Whether the field holds a number it can take. */
    holdsNumber: readMoney(text, rules).value !== null,
    /** Takes away the message about the last key that did not land. */
    dismiss: () => setProblem(null),
  };
}
