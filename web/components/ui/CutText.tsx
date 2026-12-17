"use client";

import { useLayoutEffect, useRef, useState, type HTMLAttributes, type RefObject } from "react";
import { Tooltip } from "@/components/ui/Tooltip";
import styles from "./cut-text.module.css";

/** Whether the one-line text in the returned ref is cut off now. A phone card wraps, so there it never is. */
export function useCutOff<T extends HTMLElement>(text: string, middle = false): [RefObject<T | null>, boolean, string] {
  const ref = useRef<T>(null);
  const [cut, setCut] = useState(false);
  const [shown, setShown] = useState(text);
  // `cut` is a dependency because the Tooltip wrapper puts a new node in the ref.
  useLayoutEffect(() => {
    const node = ref.current;
    if (!node) return undefined;
    const measure = () => {
      const style = middle ? getComputedStyle(node) : null;
      if (style?.whiteSpace === "nowrap") {
        const context = document.createElement("canvas").getContext("2d");
        if (context) {
          context.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
          context.letterSpacing = style.letterSpacing === "normal" ? "0px" : style.letterSpacing;
          const width = node.clientWidth - (parseFloat(style.paddingLeft) || 0) - (parseFloat(style.paddingRight) || 0);
          const next = middleCutFileName(text, width, value => context.measureText(value).width);
          setShown(next);
          setCut(next !== text);
          return;
        }
      }
      if (middle) setShown(text);
      setCut(node.scrollHeight > node.clientHeight || node.scrollWidth > node.clientWidth);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [text, cut, middle]);
  return [ref, cut, middle ? shown : text];
}

export function middleCutFileName(name: string, width: number, measure: (text: string) => number): string {
  if (measure(name) <= width) return name;
  const dot = name.lastIndexOf(".");
  const extension = dot > 0 ? name.slice(dot) : "";
  const stem = Array.from(dot > 0 ? name.slice(0, dot) : name);
  for (let retain = stem.length - 1; retain > 0; retain--) {
    const start = Math.ceil(retain / 2);
    const end = retain - start;
    const candidate = stem.slice(0, start).join("") + "…" + (end ? stem.slice(-end).join("") : "") + extension;
    if (measure(candidate) <= width) return candidate;
  }
  return "…" + extension;
}

/** One line with an ellipsis. Only when it is cut off does it take keyboard focus and show the full text. */
export default function CutText({ text, fileName = false, inAction = false, wrapOnTouch = false, children, className, ...props }: { text: string; fileName?: boolean; inAction?: boolean; wrapOnTouch?: boolean } & HTMLAttributes<HTMLSpanElement> & { [data: `data-${string}`]: string | boolean | undefined }) {
  const [ref, cut, shown] = useCutOff<HTMLSpanElement>(text, fileName);
  const line = <span {...props} className={wrapOnTouch ? `${className ?? ""} ${styles.wrapOnTouch}` : className} ref={ref} tabIndex={cut && !inAction ? 0 : undefined} aria-label={shown !== text ? text : undefined}>{shown === text ? children ?? shown : shown}</span>;
  return cut ? <Tooltip content={text} side="top" focusParent={inAction}>{line}</Tooltip> : line;
}
