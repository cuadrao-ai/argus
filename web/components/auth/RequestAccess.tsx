"use client";

import {
  type FormEvent,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";
import { normalizeApiLanguage } from "@/lib/argus-api";
import { requestAccess } from "@/lib/access-request";
import { FormField } from "@/components/ui/FormField";
import styles from "./recovery.module.css";
import { inlineFailureTextClass } from "@/lib/failure-treatment";

type RequestAccessProps = {
  headingId?: string;
  embedded?: boolean;
  invitationCode?: string;
  onShowSignup: () => void;
  onShowLogin: () => void;
};

export default function RequestAccess({
  headingId = "request-access-title",
  embedded = false,
  invitationCode,
  onShowSignup,
  onShowLogin,
}: RequestAccessProps) {
  const { t, i18n } = useTranslation();
  const emailInputId = useId();
  const acceptedHeadingRef = useRef<HTMLHeadingElement>(null);
  const [email, setEmail] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isAccepted, setIsAccepted] = useState(false);
  const [hasError, setHasError] = useState(false);
  const inFlight = useRef(false);

  useEffect(() => {
    if (isAccepted) acceptedHeadingRef.current?.focus();
  }, [isAccepted]);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (inFlight.current) return;
    inFlight.current = true;
    setHasError(false);
    setIsSubmitting(true);
    try {
      await requestAccess({
        email: email.trim(),
        language: normalizeApiLanguage(
          i18n.resolvedLanguage ?? i18n.language,
        ),
        ...(invitationCode === undefined ? {} : { invitation_code: invitationCode }),
      });
      setIsAccepted(true);
    } catch {
      setHasError(true);
    } finally {
      inFlight.current = false;
      setIsSubmitting(false);
    }
  };

  return (
    <div
      className={
        embedded
          ? "w-full"
          : "w-full rounded-[20px] border border-black/10 bg-white p-7 dark:border-white/10 dark:bg-[#151719]"
      }
    >
      {isAccepted ? (
        <div role="status" aria-live="polite" className="text-center">
          <h2
            id={headingId}
            ref={acceptedHeadingRef}
            tabIndex={-1}
            className={`font-display ${styles.title}`}
          >
            {t("auth.access_request.accepted_title")}
          </h2>
          <p className={styles.description}>
            {t("auth.access_request.accepted_description")}
          </p>
        </div>
      ) : (
        <>
          <div className="mb-6 text-center">
            <h2
              id={headingId}
              className={`font-display ${styles.title}`}
            >
              {t("auth.access_request.title")}
            </h2>
            <p className={styles.description}>
              {t("auth.access_request.description")}
            </p>
          </div>
          <form onSubmit={handleSubmit} className={`space-y-3 ${styles.form}`}>
            <FormField id={emailInputId} label={t("auth.access_request.email_label")}
              type="email" value={email} onChange={(event) => setEmail(event.target.value)}
              autoComplete="email" autoCapitalize="none" spellCheck={false} required
              readOnly={isSubmitting} reserveMessages={[]} />
            {hasError ? (
              <p
                role="alert"
                className={inlineFailureTextClass}
              >
                {t("auth.access_request.error")}
              </p>
            ) : null}
            <button
              type="submit"
              disabled={isSubmitting} aria-busy={isSubmitting}
              className={`${styles.primary} auth-primary`}
            >
              {isSubmitting
                ? t("auth.access_request.submitting")
                : t("auth.access_request.submit")}
            </button>
          </form>
        </>
      )}

      <div className="mt-5 space-y-2 text-center text-[15px] tracking-wide text-gray-500 dark:text-gray-400">
        <p>
          {t("auth.access_request.approved_prompt")}{" "}
          <button
            type="button"
            onClick={onShowSignup}
            className="min-h-11 font-medium text-black transition-opacity hover:opacity-80 dark:text-white"
          >
            {t("auth.access_request.approved_action")}
          </button>
        </p>
        <p>
          {t("landing.already_account")}{" "}
          <button
            type="button"
            onClick={onShowLogin}
            className="min-h-11 font-medium text-black transition-opacity hover:opacity-80 dark:text-white"
          >
            {t("auth.access_request.existing_action")}
          </button>
        </p>
      </div>
    </div>
  );
}
