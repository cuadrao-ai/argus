import type { ReactNode } from "react";
import { AlertCircle, Info } from "lucide-react";
import { fieldNoteClass, fieldNoteTone } from "@/components/ui/form-field";

const ICONS = { error: AlertCircle, hint: Info, quiet: null };

/** The line under a group of buttons or a card: what is wrong, what to know, or a quiet detail. */
export default function InvoiceNote({ id, tone = "quiet", children }: { id?: string; tone?: keyof typeof ICONS; children: ReactNode }) {
  const Icon = ICONS[tone];
  return <p id={id} role={tone === "error" ? "alert" : undefined} className={`${fieldNoteClass} ${tone === "error" ? fieldNoteTone.error : fieldNoteTone.hint}`}>{Icon ? <Icon className="mt-[3px] h-4 w-4 shrink-0" aria-hidden="true" /> : null}{children}</p>;
}
