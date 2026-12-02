"use client";
import { useEffect, useId, useRef, useState } from "react";
import { AlertCircle, Check, Loader2, Plus } from "lucide-react";
import { useTranslation } from "react-i18next";
import { offeredAvatarThemes } from "@/lib/avatar-theme";
import {
  DEFAULT_APPEARANCE,
  type IdentityAppearance,
  type IdentityImage,
} from "@/lib/identity-appearance";
import {
  primaryButtonClass,
  quietButtonClass,
} from "@/components/business-app/business-ui";
import { FOCUS_RING } from "@/components/business-app/foundation/presentation";
import pointerAffordances from "@/components/sidebar/pointerAffordances.module.css";
import { identityUploadError, prepareIdentityPicture, previewIdentityFile, type PictureTransport } from "@/lib/identity-upload";
import { IdentityMark } from "./IdentityMark";

type PublishedAppearance = { appearance: IdentityAppearance; storedImage: IdentityImage | null };
type Write = "save" | "remove";

const PREVIEW_SIZE = 160;
const SELECTED_RING =
  "outline outline-2 outline-offset-2 outline-[var(--cuadrao-green)]";
const FOCUSED_RADIO_RING =
  "has-[:focus-visible]:outline has-[:focus-visible]:outline-[3px] has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-[var(--cuadrao-green)]";

export default function IdentityEditor({
  saved,
  storedImage = saved.kind === "image" ? saved : null,
  name,
  business = false,
  pictureTransport,
  onBack,
  onSave,
  onRemove,
  beforeTiles,
  previewDetails,
}: {
  saved: IdentityAppearance;
  storedImage?: IdentityImage | null;
  name: string;
  business?: boolean;
  pictureTransport?: PictureTransport;
  onBack?: () => void;
  onSave: (appearance: IdentityAppearance) => void | Promise<PublishedAppearance | void>;
  onRemove?: () => Promise<PublishedAppearance | void>;
  beforeTiles?: React.ReactNode;
  previewDetails?: React.ReactNode;
}) {
  const { t } = useTranslation();
  const group = useId();
  const [draft, setDraft] = useState<IdentityAppearance>(
    saved.kind === "avatar" ? { ...saved, mark: "initials" } : saved,
  );
  const [committed, setCommitted] = useState(saved);
  const [image, setImage] = useState(storedImage);
  const [busy, setBusy] = useState<"file" | "save" | "remove" | null>(null);
  const [feedback, setFeedback] = useState<"saved" | "save" | "remove" | null>(null);
  const dirty = JSON.stringify(draft) !== JSON.stringify(committed);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const generation = useRef(0),
    fileRef = useRef<HTMLInputElement>(null),
    uploadRef = useRef<HTMLButtonElement>(null);
  useEffect(
    () => () => {
      generation.current++;
    },
    [],
  );
  const choose = (next: IdentityAppearance) => {
    setDraft(next);
    setError(null);
    setFeedback(null);
  };
  const file = async (value: File) => {
    const request = ++generation.current;
    setBusy("file");
    setError(null);
    try {
      const body = await prepareIdentityPicture(value, pictureTransport, business ? "long" : "short");
      const source = await previewIdentityFile(body);
      if (request === generation.current) {
        const next: IdentityImage = {
          kind: "image", source, rendered: source, file: body,
          crop: { mode: business ? "fit" : "fill", zoom: 1, x: 0, y: 0 },
        };
        setImage(next);
        choose(next);
      }
    } finally {
      if (request === generation.current) setBusy(null);
    }
  };
  const cleared = () => business ? DEFAULT_APPEARANCE : committed.kind === "avatar"
    ? committed
    : { kind: "avatar", token: "ocean", mark: "initials" } as const;
  const write = async (operation: Write) => {
    if (busy || (operation === "save" ? !dirty : !onRemove || !storedImage)) return;
    setBusy(operation);
    setError(null);
    setFeedback(null);
    try {
      const result = await (operation === "save" ? onSave(draft) : onRemove?.());
      const next = result ? result.appearance : operation === "save" ? draft : cleared();
      setCommitted(next);
      setDraft(next);
      setImage(result ? result.storedImage : next.kind === "image" ? next : null);
      setFeedback("saved");
      if (operation === "remove") uploadRef.current?.focus();
    } catch (error) {
      const refusal = identityUploadError(error);
      if (refusal) {
        setDraft(committed);
        setImage(storedImage);
        setError(refusal);
      } else setFeedback(operation);
    } finally {
      setBusy(null);
    }
  };
  const remove = () => {
    if (busy) return;
    if (onRemove && storedImage) {
      void write("remove");
    } else {
      setImage(null);
      choose(cleared());
      uploadRef.current?.focus();
    }
  };
  const failed = !error && (feedback === "save" || feedback === "remove");
  const saving = busy === "save";
  const removing = busy === "remove";
  const selected = draft.kind === "avatar" ? draft.token : draft.kind;
  const imageSelected = draft.kind === "image";
  const restoresImage = image !== null && !imageSelected;
  const uploadFilled = image !== null && busy !== "file";
  const UploadIcon = busy === "file" ? Loader2 : Plus;
  const choices: {
    key: string;
    label: string;
    appearance: IdentityAppearance;
  }[] = [
    ...(business ? [{
      key: "default",
      label: t("identity.default_icon"),
      appearance: DEFAULT_APPEARANCE,
    }] : []),
    ...offeredAvatarThemes(business).map((token) => ({
      key: token,
      label: t(`settings.profile.avatar_theme.themes.${token}`),
      appearance: { kind: "avatar", token, mark: "initials" } as const,
    })),
  ];
  const tile = `relative flex aspect-square overflow-hidden border border-[var(--segment-thumb-border)] ${business ? "rounded-item" : "rounded-full"}`;
  return (
    <div className="space-y-[21px] pt-[13px] lg:pt-0" data-testid="identity-editor">
      {onBack ? (
        <button type="button" className={quietButtonClass} onClick={onBack}>
          {t("common.back")}
        </button>
      ) : null}
      <div className="flex flex-col gap-2">
        <div className={previewDetails ? "flex items-center gap-[18px]" : "flex justify-center"}>
        <div
          role="img"
          aria-label={t("identity.preview")}
          data-testid="identity-preview"
          data-drag={dragging ? "accept" : "idle"}
          className={`overflow-hidden ${business ? "rounded-surface" : "rounded-full"} ${dragging ? "outline outline-2 outline-[var(--cuadrao-green)] ring-4 ring-[#2f5a49]/15" : ""}`}
          onDragEnter={(event) => {
            event.preventDefault();
            if (!busy) setDragging(true);
          }}
          onDragOver={(event) => {
            event.preventDefault();
            event.dataTransfer.dropEffect = busy ? "none" : "copy";
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(event) => {
            event.preventDefault();
            setDragging(false);
            const dropped = event.dataTransfer.files[0];
            if (dropped && !busy) void file(dropped);
          }}
        >
          <span className="pointer-events-none flex">
            <IdentityMark
              appearance={draft}
              name={name}
              business={business}
              size={business ? PREVIEW_SIZE : 84}
            />
          </span>
        </div>
          {previewDetails}
        </div>
        {image ? (
          <button
            type="button"
            disabled={busy !== null}
            aria-busy={removing || undefined}
            className={`${quietButtonClass} ${business ? "self-center" : "self-start"} ${business && draft.kind !== "image" ? "invisible" : ""}`}
            onClick={remove}
          >
            {removing ? <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" /> : null}
            {t(removing ? "identity.working" : "identity.remove")}
          </button>
        ) : null}
      </div>
      <div>
        {beforeTiles}
        <div className="grid grid-cols-5 gap-2 sm:gap-3.5">
          <button
            ref={uploadRef}
            type="button"
            data-testid="identity-upload"
            disabled={busy !== null}
            aria-busy={busy === "file"}
            aria-pressed={image ? imageSelected : undefined}
            aria-label={t(
              restoresImage
                ? business
                  ? "identity.image"
                  : "identity.photo"
                : business
                  ? "identity.choose_image"
                  : "identity.choose_photo",
            )}
            className={`group items-center justify-center transition-colors motion-reduce:transition-none disabled:opacity-40 ${tile} ${uploadFilled ? "" : "border-dashed text-[#56635e] hover:border-[var(--cuadrao-green)] hover:bg-[#2f5a49]/[0.03] dark:text-white/70"} ${imageSelected ? SELECTED_RING : ""} ${FOCUS_RING}`}
            onClick={() =>
              restoresImage ? choose(image) : fileRef.current?.click()
            }
          >
            {uploadFilled ? (
              <>
                <IdentityMark
                  appearance={image}
                  name={name}
                  business={business}
                  size="fill"
                />
                {imageSelected ? (
                  <span className={`absolute inset-0 flex items-center justify-center bg-black/45 text-white transition-opacity motion-reduce:transition-none ${pointerAffordances.replaceCue}`}>
                    <Plus aria-hidden="true" className="h-6 w-6" />
                  </span>
                ) : null}
              </>
            ) : (
              <UploadIcon
                aria-hidden="true"
                className={`h-6 w-6 ${busy === "file" ? "animate-spin motion-reduce:animate-none" : ""}`}
              />
            )}
          </button>
          <div
            role="radiogroup"
            aria-label={t("identity.change_image")}
            className="contents"
          >
            {choices.map(({ key, label, appearance }) => (
              <label
                key={key}
                className={`cursor-pointer transition-opacity hover:opacity-90 motion-reduce:transition-none ${tile} ${FOCUSED_RADIO_RING} ${key === selected ? SELECTED_RING : ""}`}
              >
                <input
                  type="radio"
                  name={group}
                  className="sr-only"
                  aria-label={label}
                  checked={key === selected}
                  disabled={busy !== null}
                  onChange={() => choose(appearance)}
                />
                <IdentityMark
                  appearance={appearance}
                  name={name}
                  business={business}
                  size="fill"
                />
              </label>
            ))}
          </div>
        </div>
        <input
          ref={fileRef}
          hidden
          type="file"
          accept="image/*"
          onChange={(event) => {
            const picked = event.target.files?.[0];
            event.target.value = "";
            if (picked) void file(picked);
          }}
        />
      </div>
      <div className="border-t border-black/10 pt-4 dark:border-white/10">
        <button
          type="button"
          aria-busy={saving || undefined}
          disabled={busy !== null || !dirty}
          className={`${primaryButtonClass} h-12 w-full rounded-item`}
          onClick={() => void write("save")}
        >
          {saving ? <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" /> : null}
          {t(saving ? "identity.working" : business ? "identity.save_image" : "identity.save_photo")}
        </button>
        {/* Keep the footer's height while the centered profile dialog changes state. */}
        <div className="mt-2 grid">
          <p role="status" className="col-start-1 row-start-1 flex items-center gap-2 text-[14px] text-[#56635e] dark:text-white/70">
            {feedback === "saved" && !error ? <><Check className="h-4 w-4" aria-hidden="true" />{t("business.settings.profile_saved")}</> : null}
          </p>
          {error ? (
            <p role="alert" className="col-start-1 row-start-1 text-[14px] leading-relaxed text-[#9e2f39] dark:text-[#ec9aa0]">
              {t(`identity.${error}`)}
            </p>
          ) : null}
          <div role={failed ? "alert" : undefined} aria-hidden={!failed || undefined} className={`col-start-1 row-start-1 flex items-start gap-2 text-[14px] leading-relaxed text-[#9e2f39] dark:text-[#ec9aa0] ${failed ? "" : "invisible"}`}>
            <AlertCircle className="mt-[3px] h-4 w-4 shrink-0" aria-hidden="true" />
            <div className="min-w-0">
              <p>{t("identity.save_error")}</p>
              <button type="button" disabled={!failed || busy !== null} className={`${quietButtonClass} -ml-1`} onClick={() => void write(feedback === "remove" ? "remove" : "save")}>
                {t("common.retry")}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
