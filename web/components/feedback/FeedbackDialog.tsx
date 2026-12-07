"use client";

import {
  useEffect,
  useId,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import { useTranslation } from "react-i18next";
import { useConversationSurface } from "@/components/chat/ChatWorkspace";
import { primaryButtonClass, quietButtonClass } from "@/components/business-app/business-ui";
import searchFeedback from "@cuadrao/shared/search-feedback.json";
import { cuadraoLegalLinks } from "@/lib/cuadrao-legal-links";
import CenteredDialog from "@/components/ui/CenteredDialog";
import { fieldClass, fieldErrorClass, fieldHintClass, fieldLabelClass } from "@/components/ui/form-field";
import {
  AlertCircle,
  Bug,
  Check,
  ChevronDown,
  Lightbulb,
  MessageCircle,
} from "lucide-react";
import { postFeedback } from "@/lib/argus-api";

type FeedbackType = "bug" | "feature" | "general" | "rating";

export type SearchFeedbackContext = {
  business_id: string;
  query: string;
  scope?: string;
  records: { kind: string; id: string }[];
};

interface FeedbackDialogProps {
  isOpen: boolean;
  onClose: () => void;
  type: FeedbackType;
  rating?: "positive" | "negative";
  context?: Record<string, unknown>;
  search?: SearchFeedbackContext;
}

type FeedbackTypeOption = {
  value: Exclude<FeedbackType, "rating">;
  label: string;
  icon: ReactNode;
};

const FEEDBACK_MIN_HEIGHT = 620;
const counterClass = "mt-1 text-right text-[13px] tabular-nums text-[#56635e] dark:text-white/55";

export default function FeedbackDialog({
  isOpen,
  onClose,
  type: initialType,
  rating,
  context,
  search,
}: FeedbackDialogProps) {
  const { t, i18n } = useTranslation();
  const isBusiness = useConversationSurface() === "business";
  // The actions sit outside the form so they can stay pinned, so they submit
  // it by name instead of by containment.
  const formId = useId();
  const typeMenuId = useId();
  const formRef = useRef<HTMLFormElement>(null);
  const [type, setType] = useState<FeedbackType>(initialType);
  const [message, setMessage] = useState("");
  const [bugTitle, setBugTitle] = useState("");
  const [steps, setSteps] = useState("");
  const [expected, setExpected] = useState("");
  const [actual, setActual] = useState("");
  const [selectedTags, setSelectedTags] = useState<string[]>([]);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [topic, setTopic] = useState("");
  const [checked, setChecked] = useState(false);
  const checkedTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [isSuccess, setIsSuccess] = useState(false);
  const [measuredHeight, setMeasuredHeight] = useState(0);
  const [error, setError] = useState<{ text: string; retry: boolean } | null>(null);
  const [dropdownOpen, setDropdownOpen] = useState(false);
  /* Only for the types that open straight into writing. A rating opens on the
     stars, where taking focus to the notes field would skip the actual ask. */
  const messageRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (!isOpen) return;

    setType(initialType);
    setMessage("");
    setBugTitle("");
    setSteps("");
    setExpected("");
    setActual("");
    setSelectedTags([]);
    setIsSubmitting(false);
    setIsSuccess(false);
    setMeasuredHeight(0);
    setError(null);
    setDropdownOpen(false);
    setChecked(false);
    setTopic("");
    return () => { if (checkedTimer.current) clearTimeout(checkedTimer.current); };
  }, [initialType, isOpen]);

  if (!isOpen) return null;

  const isRating = type === "rating";
  const isBug = type === "bug";

  const typeOptions: FeedbackTypeOption[] = [
    {
      value: "general",
      label: t("feedback.type.general", "General Feedback"),
      icon: <MessageCircle className="h-4 w-4" />,
    },
    {
      value: "bug",
      label: t("feedback.type.bug", "Report a Bug"),
      icon: <Bug className="h-4 w-4" />,
    },
    {
      value: "feature",
      label: t("feedback.type.feature", "Request a Feature"),
      icon: <Lightbulb className="h-4 w-4" />,
    },
  ];

  const currentType =
    typeOptions.find((option) => option.value === type) ?? typeOptions[0];

  const pickerOptions = search ? searchFeedback.topics.map((value) => ({ value, label: t(`feedback.search.topics.${value}`), icon: null })) : typeOptions;
  const pickerValue = search ? pickerOptions.find((option) => option.value === topic) ?? { label: t("feedback.search.placeholder"), icon: null } : currentType;
  const selectedType = search ? topic : type;
  const chooseType = (value: string) => {
    if (search) setTopic(value);
    else {
      const found = typeOptions.find((option) => option.value === value);
      if (found) setType(found.value);
    }
    setDropdownOpen(false);
  };

  const ratingTags =
    rating === "positive"
      ? [
          { key: "accurate", label: t("feedback.tags.positive.accurate", "Accurate") },
          { key: "exactly", label: t("feedback.tags.positive.exactly", "Exactly what I needed") },
          { key: "fast", label: t("feedback.tags.positive.fast", "Fast") },
          { key: "style", label: t("feedback.tags.positive.style", "Good format") },
          { key: "helpful", label: t("feedback.tags.positive.helpful", "Helpful") },
          { key: "other", label: t("feedback.tags.negative.other", "Other") },
        ]
      : [
          { key: "incorrect", label: t("feedback.tags.negative.incorrect", "Incorrect") },
          { key: "not_what_asked", label: t("feedback.tags.negative.not_what_asked", "Not what I asked") },
          { key: "slow", label: t("feedback.tags.negative.slow", "Too slow") },
          { key: "style", label: t("feedback.tags.negative.style", "Bad format") },
          { key: "safety", label: t("feedback.tags.negative.safety", "Safety concern") },
          { key: "other", label: t("feedback.tags.negative.other", "Other") },
        ];

  const canSubmit = () => {
    if (search) return Boolean(topic) && message.trim().length > 0;
    if (isRating) return selectedTags.length > 0 || message.trim().length > 0;
    if (isBug) return bugTitle.trim().length > 0 && steps.trim().length > 0;
    return message.trim().length > 0;
  };

  const toggleTag = (tagKey: string) => {
    setSelectedTags((current) =>
      current.includes(tagKey)
        ? current.filter((existing) => existing !== tagKey)
        : [...current, tagKey],
    );
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canSubmit() || isSubmitting || checked) return;

    setMeasuredHeight(event.currentTarget.closest<HTMLElement>('[role="dialog"]')?.offsetHeight ?? 0);
    setDropdownOpen(false);
    setIsSubmitting(true);
    setError(null);

    const finalMessage = isBug
      ? [
          `${t("feedback.bug.message_title", "Title")}: ${bugTitle.trim()}`,
          `${t("feedback.bug.message_steps", "Steps to reproduce")}:\n${steps.trim()}`,
          `${t("feedback.bug.expected_field", "Expected outcome")}:\n${expected.trim()}`,
          `${t("feedback.bug.actual_field", "Actual outcome")}:\n${actual.trim()}`,
        ].join("\n\n")
      : message.trim();

    try {
      await postFeedback({
        type: search ? "search" : isRating ? "general" : type,
        message:
          finalMessage ||
          (isRating ? t("feedback.rating_message_fallback", "{{rating}} rating with tags", { rating }) : ""),
        context: search ? { ...search, topic } : { ...context, ...(rating ? { rating } : {}), tags: selectedTags },
      });
      setChecked(true);
      checkedTimer.current = setTimeout(() => { setChecked(false); setIsSuccess(true); }, 600);
    } catch (err) {
      // A refused send answers the same until the limit resets, so it offers no Retry.
      setError(
        (err as { status?: number }).status === 429
          ? { text: t("feedback.error_too_many_requests", "Too many attempts. Wait a moment and try again."), retry: false }
          : { text: t("feedback.error", "We could not submit that yet. Please try again."), retry: true },
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  const title = "Provide feedback";
  const displayTitle = t("feedback.title", title);

  const subheading = isRating
    ? rating === "positive"
      ? t("feedback.subheading.positive", "What worked well in this response?")
      : t("feedback.subheading.negative", "What should be improved in this response?")
    : type === "bug"
      ? t("feedback.subheading.bug", "File a bug report.")
      : type === "feature"
        ? t("feedback.subheading.feature", "Request a feature for Cuadrao.")
        : isBusiness
          ? t("feedback.subheading.business_general", "Tell us how Cuadrao is working for you. We read every comment.")
          : t("feedback.subheading.general", "Share feedback about your Cuadrao experience.");

  return (
    <CenteredDialog
      title={isSuccess ? <span className="sr-only">{t("feedback.success_title")}</span> : displayTitle}
      closeLabel={t("feedback.close", "Close feedback")}
      onClose={onClose}
      testId="feedback-dialog"
      initialFocusRef={isRating || isSuccess ? undefined : messageRef}
      dismissible={!isSubmitting && !checked}
      minHeight={Math.max(FEEDBACK_MIN_HEIGHT, measuredHeight)}
      footer={
        isSuccess ? null : (
          <div className="flex items-center justify-end gap-3">
            {search ? <a href={cuadraoLegalLinks(i18n.resolvedLanguage ?? i18n.language).privacy} target="_blank" rel="noreferrer" className="mr-auto shrink-0 whitespace-nowrap text-sm underline underline-offset-2">{t("landing.privacy")}</a> : null}
            <button
              type="submit"
              form={formId}
              disabled={!canSubmit() || isSubmitting || checked}
              aria-busy={isSubmitting || checked}
              className={`${primaryButtonClass} relative ${search ? "w-auto shrink-0" : "max-tablet:w-full"}`}
            >
              <span className={checked ? "invisible" : undefined}>{search ? t("common.send") : t("feedback.submit", "Submit feedback")}</span>
              {isSubmitting ? <span className="h-4 w-4 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:animate-none" aria-hidden="true" /> : null}
              {checked ? <span className="absolute inset-0 grid place-items-center"><Check size={20} aria-hidden="true" data-feedback-sent="" /></span> : null}
            </button>
          </div>
        )
      }
    >
      {!search && !isSuccess ? <p className={`px-5 pt-4 sm:px-6 sm:pt-1 ${fieldHintClass}`}>
        {subheading}
      </p> : null}
        <div className={`flex-1 p-5 sm:p-6 ${search ? "max-desktop:px-2 max-desktop:pt-0" : ""}`}>
          {isSuccess ? (
            <div role="status" className="flex flex-col items-center gap-4 pb-6 text-center">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src="/images/feedback/feedback-thanks.png" alt="" width={168} height={168} />
              <div><h2 className="font-display text-[21px] font-medium">{t("feedback.success_title")}</h2><p className={`mt-2 ${fieldHintClass}`}>{t("feedback.success_body")}</p></div>
            </div>
          ) : (
            <form
              ref={formRef}
              id={formId}
              onSubmit={handleSubmit}
              noValidate
              className="flex flex-col gap-[21px]"
            >
              {!isRating && (
                <div className="relative">
                  <span id={`${typeMenuId}-label`} className={fieldLabelClass}>
                    {search ? t("feedback.search.label") : t("feedback.type_label", "Feedback type")}
                  </span>
                  <button
                    type="button"
                    aria-haspopup="listbox"
                    aria-expanded={dropdownOpen}
                    aria-controls={typeMenuId}
                    aria-labelledby={`${typeMenuId}-label ${typeMenuId}-value`}
                    onClick={() => setDropdownOpen((open) => !open)}
                    data-feedback-picker=""
                    className={`${fieldClass} flex items-center justify-between gap-3 text-left ${search ? "mt-2" : ""}`}
                  >
                    <span id={`${typeMenuId}-value`} className="flex items-center gap-3">
                      {pickerValue.icon ? <span className="text-[#56635e] dark:text-white/60" aria-hidden="true">{pickerValue.icon}</span> : null}
                      <span>{pickerValue.label}</span>
                    </span>
                    <ChevronDown
                      aria-hidden="true"
                      className={`h-4 w-4 shrink-0 text-[#56635e] transition-transform duration-200 ease-out dark:text-white/60 ${
                        dropdownOpen ? "rotate-180" : ""
                      }`}
                    />
                  </button>

                  {dropdownOpen && (
                    <div
                      id={typeMenuId}
                      role="listbox"
                      aria-labelledby={`${typeMenuId}-label`}
                      className="absolute left-0 top-[calc(100%+8px)] z-10 w-full origin-top rounded-surface border border-[#DCE0DA] bg-[var(--cuadrao-menu-surface)] p-1 dark:border-white/10"
                    >
                      {pickerOptions.map((option) => (
                        <button
                          key={option.value}
                          type="button"
                          role="option"
                          aria-selected={selectedType === option.value}
                          data-feedback-option={option.value}
                          onClick={() => chooseType(option.value)}
                          className="flex min-h-11 w-full items-center gap-3 rounded-item px-3 text-left text-[16px] text-[#172b26] transition-colors hover:bg-[#F7F5EE] dark:text-white dark:hover:bg-white/[0.06]"
                        >
                          {option.icon ? <span className="text-[#56635e] dark:text-white/60" aria-hidden="true">{option.icon}</span> : null}
                          <span className="flex-1">{option.label}</span>
                          {selectedType === option.value && (
                            <Check className="h-4 w-4 text-[var(--cuadrao-green)]" aria-hidden="true" />
                          )}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {!search && isBug && !isRating ? (
                <>
                  <div>
                    <label htmlFor={`${formId}-bug-title`} className={fieldLabelClass}>
                      {t("feedback.bug.message_title", "Title")} *
                    </label>
                    <input
                      id={`${formId}-bug-title`}
                      value={bugTitle}
                      onChange={(event) => setBugTitle(event.target.value.slice(0, 100))}
                      placeholder={t("feedback.bug.title_placeholder", "Brief description of the issue")}
                      className={fieldClass}
                    />
                    <div className={counterClass}>
                      {bugTitle.length}/100
                    </div>
                  </div>

                  <div>
                    <label htmlFor={`${formId}-steps`} className={fieldLabelClass}>
                      {t("feedback.bug.message_steps", "Steps to reproduce")} *
                    </label>
                    <textarea
                      id={`${formId}-steps`}
                      value={steps}
                      onChange={(event) => setSteps(event.target.value.slice(0, 1000))}
                      placeholder={t(
                        "feedback.bug.steps_placeholder",
                        "1. Go to [Page/View]\n2. Click on [Button/Action]\n3. See [Error/Behavior]",
                      )}
                      className={`${fieldClass} min-h-[100px] resize-y`}
                    />
                    <div className={counterClass}>
                      {steps.length}/1000
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-[21px] md:grid-cols-2 md:gap-[13px]">
                    <div>
                      <label htmlFor={`${formId}-expected`} className={fieldLabelClass}>
                        {t("feedback.bug.expected_field", "Expected outcome")}
                      </label>
                      <textarea
                        id={`${formId}-expected`}
                        value={expected}
                        onChange={(event) => setExpected(event.target.value.slice(0, 500))}
                        className={`${fieldClass} min-h-[80px] resize-none`}
                      />
                    </div>
                    <div>
                      <label htmlFor={`${formId}-actual`} className={fieldLabelClass}>
                        {t("feedback.bug.actual_field", "Actual outcome")}
                      </label>
                      <textarea
                        id={`${formId}-actual`}
                        value={actual}
                        onChange={(event) => setActual(event.target.value.slice(0, 500))}
                        className={`${fieldClass} min-h-[80px] resize-none`}
                      />
                    </div>
                  </div>
                </>
              ) : (
                <div className={isRating ? "space-y-[21px]" : ""}>
                  {isRating && (
                    <fieldset>
                      <legend className={`mb-[13px] ${fieldLabelClass}`}>
                        {rating === "positive"
                          ? t("feedback.rating_positive_prompt", "What went well?")
                          : t("feedback.rating_negative_prompt", "What went wrong?")}
                      </legend>
                      <div className="flex flex-wrap gap-2">
                        {ratingTags.map((tag) => {
                          const selected = selectedTags.includes(tag.key);
                          return (
                            <button
                              key={tag.key}
                              type="button"
                              aria-pressed={selected}
                              onClick={() => toggleTag(tag.key)}
                              className={`inline-flex min-h-11 items-center gap-1.5 rounded-full border px-4 text-[15px] font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--cuadrao-green)] ${
                                selected
                                  ? "border-[#2f5a49] bg-[#e3ebe1] text-[#2f5a49] dark:border-[#8fcbb0] dark:bg-[#8fcbb0]/10 dark:text-[#8fcbb0]"
                                  : "border-[#7d8a84]/60 bg-white text-[#172b26] hover:bg-[#F7F5EE] dark:border-white/20 dark:bg-transparent dark:text-white dark:hover:bg-white/[0.06]"
                              }`}
                            >
                              {selected && <Check className="h-4 w-4" aria-hidden="true" />}
                              {tag.label}
                            </button>
                          );
                        })}
                      </div>
                    </fieldset>
                  )}

                  <div>
                    <label htmlFor={`${formId}-message`} className={fieldLabelClass}>
                      {isRating
                        ? t("feedback.additional_details", "Additional details")
                        : search ? t("feedback.details") : `${t("feedback.details", "Details")} *`}
                    </label>
                    <textarea
                      id={`${formId}-message`}
                      ref={messageRef}
                      autoFocus={!isRating}
                      value={message}
                      onChange={(event) => setMessage(event.target.value.slice(0, 1000))}
                      placeholder={
                        isRating
                          ? t("feedback.rating_placeholder", "Tell us more about your experience...")
                          : t("feedback.details_placeholder", "What's on your mind?")
                      }
                      className={`${fieldClass} min-h-[140px] resize-y`}
                    />
                    <div className={counterClass}>
                      {message.length}/1000
                    </div>
                  </div>
                </div>
              )}

              {error && (
                <div role="alert" className="rounded-item bg-[#f6dfe0] px-4 py-3 dark:bg-[#ec9aa0]/10">
                  <p className={`flex items-start gap-2 ${fieldErrorClass}`}>
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    {error.text}
                  </p>
                  {error.retry ? (
                    <button
                      type="button"
                      disabled={isSubmitting}
                      onClick={() => formRef.current?.requestSubmit()}
                      className={`${quietButtonClass} ml-6`}
                    >
                      {t("common.retry", "Retry")}
                    </button>
                  ) : null}
                </div>
              )}

              {/* The note says no conversation is attached; Business has none to attach. */}
              {search ? <p className={fieldHintClass}>{t("feedback.search.attached")}</p> : !isBusiness ? (
                <p className={fieldHintClass}>
                  {t(
                    "feedback.footer_note",
                    "No conversation transcript or contact information is attached.",
                  )}{" "}
                  <button
                    type="button"
                    className="font-medium text-[var(--cuadrao-green)] underline underline-offset-2"
                  >
                    {t("common.learn_more", "Learn more")}
                  </button>
                </p>
              ) : null}

            </form>
          )}
        </div>

        {/*
          Pinned, not the last row of the form. A bug report is long enough to
          push Submit past the bottom of a phone, and nothing about the cut-off
          content said there was an action down there to scroll to.
        */}
    </CenteredDialog>
  );
}
