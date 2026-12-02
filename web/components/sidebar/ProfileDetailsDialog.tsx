"use client";

import { withViewportPortal } from "@/components/ui/withViewportPortal";
import { Tooltip } from "@/components/ui/Tooltip";
import { initialsOf } from "@/components/ui/Avatar";
import { useInlineIdentityImage } from "@/components/identity/useInlineIdentityImage";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";
import { ChevronUp, Edit2, Loader2, Plus, X } from "lucide-react";
import { useModalSurface } from "@/components/layout/useModalSurface";
import ProfileNameFields from "@/components/sidebar/ProfileNameFields";
import ProfileAvatar from "@/components/sidebar/ProfileAvatar";
import type { ApiUser } from "@/lib/argus-api";
import { profileAvatarName } from "@/lib/account-profile";
import { activeProfilePhoto } from "@/lib/account-types";
import { loadIdentityImage, renderIdentityImage } from "@/lib/identity-appearance";
import { avatarThemeClassName, avatarThemeStyle, offeredAvatarThemes, type AvatarTheme } from "@/lib/avatar-theme";
import { removeProfilePhoto, saveProfile, saveProfilePhoto } from "@/lib/profile-writes";

/* The Profile dialog. ProfileMenu owns every value it renders; the layer
 * registration is this file's own, scoped to the panel rather than the backdrop
 * so focus does not open on an invisible dismiss control. */

const choices = ["photo", ...offeredAvatarThemes(false)] as const;
type Choice = (typeof choices)[number];
type PendingAppearance = "color" | "photo" | "upload" | "remove";

type ProfileDetailsDialogProps = {
  profile: ApiUser | null;
  accountKind: "registered" | null;
  closeProfileModal: () => void;
  /** Escape while a nested picker is open closes the picker, not the dialog. */
  onEscape: () => void;
  returnFocusRef: React.RefObject<HTMLElement | null>;

  avatarClassName: string;
  avatarStyle: React.CSSProperties | undefined;
  onProfileSaved: (user: ApiUser) => void;

  editingName: boolean;
  nameValue: string;
  setNameValue: (value: string) => void;
  /** Leaves edit mode and clears the field's error together. */
  stopEditingName: () => void;
  handleStartEditName: () => void;
  handleSaveName: () => void | Promise<void>;
  isSavingName: boolean;
  nameError: string | null;

  editingPreferredName: boolean;
  preferredNameValue: string;
  setPreferredNameValue: (value: string) => void;
  /** Leaves edit mode and clears the field's error together. */
  stopEditingPreferredName: () => void;
  handleStartEditPreferredName: () => void;
  handleSavePreferredName: () => void | Promise<void>;
  isSavingPreferredName: boolean;
  preferredNameError: string | null;


};

function ProfileDetailsDialogSurface({
  profile,
  accountKind,
  closeProfileModal,
  onEscape,
  returnFocusRef,
  avatarClassName,
  avatarStyle,
  onProfileSaved,
  editingName,
  nameValue,
  setNameValue,
  stopEditingName,
  handleStartEditName,
  handleSaveName,
  isSavingName,
  nameError,
  editingPreferredName,
  preferredNameValue,
  setPreferredNameValue,
  stopEditingPreferredName,
  handleStartEditPreferredName,
  handleSavePreferredName,
  isSavingPreferredName,
  preferredNameError,
}: ProfileDetailsDialogProps) {
  const { t } = useTranslation();
  const overlayId = useId();
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pending, setPending] = useState<PendingAppearance | null>(null);
  const [previewTheme, setPreviewTheme] = useState<AvatarTheme | null>(null);
  const [appearanceError, setAppearanceError] = useState<string | null>(null);
  const avatarTriggerRef = useRef<HTMLButtonElement>(null);
  const drawerRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const profileModalRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (pickerOpen) drawerRef.current?.querySelector<HTMLButtonElement>('[role="radio"][tabindex="0"]')?.focus();
  }, [pickerOpen]);

  const closePicker = () => {
    setPickerOpen(false);
    setAppearanceError(null);
    avatarTriggerRef.current?.focus();
  };

  useModalSurface({
    isOpen: true,
    overlayId,
    containerRef: profileModalRef,
    onDismiss: closeProfileModal,
    onEscape: pickerOpen ? closePicker : onEscape,
    returnFocusRef,
  });

  const shownProfile = profile && previewTheme
    ? { ...profile, avatar_theme: previewTheme, appearance_kind: "color" as const }
    : profile;
  const photo = profile?.photo_url;
  const thumbnail = useInlineIdentityImage(photo);
  const selected = activeProfilePhoto(shownProfile) ? "photo" : shownProfile?.avatar_theme ?? "ocean";
  // A grandfathered color still renders, even when its old dot is no longer offered.
  const focusChoice = choices.find(choice => choice === selected) ?? "ocean";
  const initials = initialsOf(profileAvatarName(profile));
  const photoBusy = pending !== null && pending !== "color";

  const writeAppearance = async (
    operation: PendingAppearance,
    write: () => Promise<void>,
    theme?: AvatarTheme,
  ) => {
    if (pending) return;
    setAppearanceError(null);
    setPending(operation);
    if (theme) setPreviewTheme(theme);
    try {
      await write();
    } catch {
      setAppearanceError(t(operation === "color" ? "settings.profile.avatar_theme.save_error" : "identity.save_error"));
    } finally {
      setPreviewTheme(null);
      setPending(null);
    }
  };

  const chooseAppearance = (choice: Choice, mayOpenFileChooser: boolean) => {
    if (!profile || pending) return;
    if (choice === "photo" && !photo) {
      if (mayOpenFileChooser) fileRef.current?.click();
      return;
    }
    if (selected === choice) return;
    if (choice === "photo") {
      void writeAppearance("photo", () => saveProfile({ appearance_kind: "photo" }, onProfileSaved));
    } else {
      void writeAppearance("color", () => saveProfile({ appearance_kind: "color", avatar_theme: choice }, onProfileSaved), choice);
    }
  };

  const navigateChoices = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (pending) return;
    const count = choices.length;
    let next: number;
    switch (event.key) {
      case "ArrowRight": case "ArrowDown": next = (index + 1) % count; break;
      case "ArrowLeft": case "ArrowUp": next = (index + count - 1) % count; break;
      case "Home": next = 0; break;
      case "End": next = count - 1; break;
      default: return;
    }
    event.preventDefault();
    drawerRef.current?.querySelectorAll<HTMLButtonElement>('[role="radio"]')[next]?.focus();
    chooseAppearance(choices[next], false);
  };

  const upload = (file: File) => {
    if (!profile) return;
    void writeAppearance("upload", async () => {
      const image = await renderIdentityImage({
        ...(await loadIdentityImage(file)),
        crop: { mode: "fill", zoom: 1, x: 0, y: 0 },
      });
      const picture = await fetch(image.rendered).then(response => response.blob());
      await saveProfilePhoto(picture, profile, onProfileSaved);
    });
  };

  const profileDetails = (
    <div className="min-w-0">
      <p className="truncate text-[16px] font-medium">{profile?.display_name || t("settings.profile.default_user", "User")}</p>
      <p className="truncate text-[14px] text-[#56635e] dark:text-white/70">{profile?.email ?? ""}</p>
    </div>
  );

  return (
    <div className="fixed inset-0 z-[70] flex items-center justify-center bg-black/40 p-4 dark:bg-black/60">
      <button
        tabIndex={-1}
        className="absolute inset-0 cursor-default"
        onClick={closeProfileModal}
        aria-label={t("settings.profile.close", "Close profile")}
      />
      <div
        ref={profileModalRef}
        className="relative max-h-[calc(100dvh-2rem)] w-full max-w-[440px] overflow-y-auto rounded-surface border border-[#DCE0DA] bg-white p-6 text-[#172b26] dark:border-white/10 dark:bg-[#1b1d20] dark:text-white"
        role="dialog"
        aria-modal="true"
        aria-labelledby="argus-profile-modal-title"
      >
        <div className="mb-[21px] flex items-center justify-between gap-3">
          <h2 id="argus-profile-modal-title" className="font-display text-[21px] font-medium">
            {t("settings.profile.title", "Profile")}
          </h2>
          <button
            type="button"
            onClick={closeProfileModal}
            aria-label={t("settings.profile.close", "Close profile")}
            className="-mr-2 flex h-11 w-11 items-center justify-center rounded-full text-black/60 hover:bg-black/5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--cuadrao-green)] dark:text-white/60 dark:hover:bg-white/10"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>

        <div className="flex flex-col gap-3 border-b border-[#DCE0DA] pb-[21px] dark:border-white/10">
          {/* Who this is: the avatar, the name and the email. The names are edited below. */}
          <div className="flex items-center gap-[13px]">
            {accountKind === "registered" ? (
              <button
                ref={avatarTriggerRef}
                type="button"
                onClick={() => pickerOpen ? closePicker() : setPickerOpen(true)}
                className="group relative flex h-14 w-14 shrink-0 items-center justify-center rounded-full transition-transform hover:scale-[1.03] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--cuadrao-green)]"
                aria-label={t("settings.profile.avatar_theme.change")}
                aria-expanded={pickerOpen}
                aria-controls="argus-avatar-theme-drawer"
                data-avatar-theme-trigger
              >
                <ProfileAvatar
                  profile={shownProfile}
                  className={previewTheme ? avatarThemeClassName(previewTheme) : avatarClassName}
                  style={previewTheme ? avatarThemeStyle(previewTheme) : avatarStyle}
                />
                <span className="pointer-events-none absolute -bottom-0.5 -right-0.5 flex h-6 w-6 items-center justify-center rounded-full bg-white text-black ring-1 ring-black/10 dark:bg-[#2b2e33] dark:text-white dark:ring-white/15" aria-hidden="true">
                  <Edit2 className="h-3 w-3" />
                </span>
              </button>
            ) : (
              <ProfileAvatar profile={profile} className={avatarClassName} style={avatarStyle} />
            )}
            {profileDetails}
          </div>

          {accountKind === "registered" && (
            <div
              id="argus-avatar-theme-drawer"
              ref={drawerRef}
              className={`grid transition-[grid-template-rows,margin,opacity] duration-200 ease-out motion-reduce:transition-none ${
                pickerOpen ? "mt-0 grid-rows-[1fr] opacity-100" : "mt-0 grid-rows-[0fr] opacity-0"
              }`}
              aria-hidden={!pickerOpen}
              inert={!pickerOpen}
            >
              <div className="min-h-0 overflow-hidden">
                <div className="pt-1">
                  <button
                    type="button"
                    onClick={closePicker}
                    className="flex h-11 w-full items-center gap-2 text-left outline-none focus-visible:ring-2 focus-visible:ring-black/20 dark:focus-visible:ring-white/30"
                    aria-label={t("settings.profile.avatar_theme.close")}
                  >
                    <span className="whitespace-nowrap text-[13px] text-black/50 dark:text-white/50">
                      {t("settings.profile.avatar_theme.label")}
                    </span>
                    <span className="h-px flex-1 bg-black/10 dark:bg-white/10" aria-hidden="true" />
                    <span className="text-[11px] text-black/35 dark:text-white/35">
                      {t("settings.profile.avatar_theme.hide")}
                    </span>
                    <ChevronUp className="h-3.5 w-3.5 text-black/35 dark:text-white/35" aria-hidden="true" />
                  </button>
                  <div
                    className="grid grid-cols-8 place-items-center gap-y-2 sm:grid-cols-7"
                    role="radiogroup"
                    aria-busy={pending !== null || undefined}
                    aria-label={t("settings.profile.avatar_theme.label")}
                  >
                    {choices.map((choice, index) => {
                      const isPhoto = choice === "photo";
                      const checked = selected === choice;
                      const label = t(isPhoto
                        ? photo ? "identity.photo" : "identity.choose_photo"
                        : `settings.profile.avatar_theme.themes.${choice}`);
                      return (
                        <Tooltip key={choice} content={label} side="top">
                          <button
                            type="button"
                            role="radio"
                            aria-checked={checked}
                            aria-label={label}
                            aria-disabled={pending !== null || undefined}
                            aria-busy={isPhoto && photoBusy || undefined}
                            onClick={() => chooseAppearance(choice, true)}
                            onKeyDown={(event) => navigateChoices(event, index)}
                            tabIndex={focusChoice === choice ? 0 : -1}
                            className={`col-span-2 flex h-11 w-11 items-center justify-center rounded-full outline-none transition-transform hover:scale-105 focus-visible:ring-2 focus-visible:ring-black/30 dark:focus-visible:ring-white/50 sm:col-span-1 ${
                              pending ? "cursor-wait opacity-60" : ""
                            } ${index === 4 ? "col-start-2 sm:col-auto" : ""}`}
                          >
                            <span
                              className={`flex h-9 w-9 items-center justify-center overflow-hidden rounded-full border border-[var(--segment-thumb-border)] text-[12px] font-bold ${
                                isPhoto ? photo ? "" : "border-dashed text-[#56635e] dark:text-white/70" : avatarThemeClassName(choice)
                              } ${checked ? "ring-2 ring-black/70 dark:ring-white/80" : ""}`}
                              style={isPhoto ? undefined : avatarThemeStyle(choice)}
                              aria-hidden="true"
                            >
                              {isPhoto ? photoBusy ? (
                                <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" />
                              ) : thumbnail && photo ? (
                                // eslint-disable-next-line @next/next/no-img-element -- Shared inline data keeps signed URLs out of img-src.
                                <img className="h-full w-full object-cover" src={thumbnail} alt="" />
                              ) : photo ? initials : <Plus className="h-4 w-4" /> : initials}
                            </span>
                          </button>
                        </Tooltip>
                      );
                    })}
                  </div>
                  <input
                    ref={fileRef}
                    hidden
                    type="file"
                    accept="image/jpeg,image/png,image/webp"
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      event.target.value = "";
                      if (file) upload(file);
                    }}
                  />
                  {photo && profile ? (
                    <button
                      type="button"
                      disabled={pending !== null}
                      className="min-h-11 rounded-item text-[12px] text-[#56635e] hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--cuadrao-green)] disabled:cursor-wait dark:text-white/70"
                      onClick={() => {
                        drawerRef.current?.querySelector<HTMLButtonElement>('[role="radio"]')?.focus();
                        void writeAppearance("remove", () => removeProfilePhoto(profile, onProfileSaved));
                      }}
                    >
                      {t("identity.remove")}
                    </button>
                  ) : null}
                  {appearanceError ? (
                    <span role="alert" className="mt-3 block text-[12px] text-[#d66d75]">{appearanceError}</span>
                  ) : null}
                </div>
              </div>
            </div>
          )}
        </div>

        {accountKind === "registered" ? (
          <div className="pt-[21px]">
            <ProfileNameFields
              profile={profile}
              editingName={editingName}
              nameValue={nameValue}
              setNameValue={setNameValue}
              startEditName={handleStartEditName}
              saveName={handleSaveName}
              stopEditingName={stopEditingName}
              isSavingName={isSavingName}
              nameError={nameError}
              editingPreferredName={editingPreferredName}
              preferredNameValue={preferredNameValue}
              setPreferredNameValue={setPreferredNameValue}
              startEditPreferredName={handleStartEditPreferredName}
              savePreferredName={handleSavePreferredName}
              stopEditingPreferredName={stopEditingPreferredName}
              isSavingPreferredName={isSavingPreferredName}
              preferredNameError={preferredNameError}
            />
          </div>
        ) : null}
      </div>
    </div>
  );
}

export default withViewportPortal(ProfileDetailsDialogSurface);
