import { useTranslation } from "react-i18next";

/** The reason that the DGII gives for its decision on an invoice, in its own words. */
export default function DgiiAnswer({ code, message, className }: { code: string; message: string; className?: string }) {
  const { t } = useTranslation();
  const reason = t("business.invoicing.dgii_code", { code });
  return <p className={className}>{t("business.invoicing.dgii_says")} {message ? <>“{message}” <small className="whitespace-nowrap text-[13px] tabular-nums">({reason})</small></> : reason}</p>;
}
