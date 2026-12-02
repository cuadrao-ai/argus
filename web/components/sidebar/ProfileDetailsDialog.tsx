"use client";

import { withViewportPortal } from "@/components/ui/withViewportPortal";
import IdentityEditor from "@/components/identity/IdentityEditor";
import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ChevronUp, Edit2, X } from "lucide-react";
import { useModalSurface } from "@/components/layout/useModalSurface";
import ProfileNameFields from "@/components/sidebar/ProfileNameFields";
import ProfileAvatar from "@/components/sidebar/ProfileAvatar";
import type { ApiUser } from "@/lib/argus-api";
import { profileAvatarName } from "@/lib/account-profile";
import { activeProfilePhoto } from "@/lib/account-types";
import type { IdentityAppearance, IdentityImage } from "@/lib/identity-appearance";
import { removeProfilePhoto, saveProfile, saveProfilePhoto } from "@/lib/profile-writes";

/* The Profile dialog. ProfileMenu owns every value it renders; the layer
 * registration is this file's own, scoped to the panel rather than the backdrop
 * so focus does not open on an invisible dismiss control. */

function personImage(profile: ApiUser | null): IdentityImage | null {
  const photo = profile?.photo_url;
  return photo ? { kind: "image", source: photo, rendered: photo, width: 256, height: 256, crop: { mode: "fill", zoom: 1, x: 0, y: 0 } } : null;
}

function personAppearance(profile: ApiUser | null): IdentityAppearance {
  return (activeProfilePhoto(profile) && personImage(profile))
    || { kind: "avatar", token: profile?.avatar_theme ?? "ocean", mark: "initials" };
}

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
  const [editingImage, setEditingImage] = useState(false);
  const imageSession = useRef(0);
  const avatarTriggerRef = useRef<HTMLButtonElement>(null);
  const profileModalRef = useRef<HTMLDivElement>(null);
  const hideEditorRef = useRef<HTMLButtonElement>(null);
  useEffect(() => { if (editingImage) hideEditorRef.current?.focus(); }, [editingImage]);
  const hideEditor = () => {
    imageSession.current++;
    setEditingImage(false);
    requestAnimationFrame(() => avatarTriggerRef.current?.focus());
  };

  useModalSurface({
    isOpen: true,
    overlayId,
    containerRef: profileModalRef,
    onDismiss: closeProfileModal,
    onEscape: editingImage ? hideEditor : onEscape,
    returnFocusRef,
  });

  const photo = profile?.photo_url;
  const storedImage = personImage(profile);
  const saved = personAppearance(profile);

  const saveImage = async (appearance: IdentityAppearance) => {
    if (!profile) return;
    const session = imageSession.current;
    let updated = profile;
    if (appearance.kind === "image" && appearance.rendered !== photo) {
      const picture = await fetch(appearance.rendered).then(response => response.blob());
      await saveProfilePhoto(picture, profile, (user) => { updated = user; onProfileSaved(user); });
    } else if (appearance.kind !== "default") {
      await saveProfile(appearance.kind === "image"
        ? { appearance_kind: "photo" }
        : { appearance_kind: "color", avatar_theme: appearance.token },
      (user) => { updated = user; onProfileSaved(user); });
    } else {
      return;
    }
    if (imageSession.current === session) return { appearance: personAppearance(updated), storedImage: personImage(updated) };
  };
  const removeImage = async () => {
    if (!profile) return;
    const session = imageSession.current;
    let updated = profile;
    await removeProfilePhoto(profile, (user) => { updated = user; onProfileSaved(user); });
    if (imageSession.current === session) return { appearance: personAppearance(updated), storedImage: personImage(updated) };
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
          <div className={editingImage ? "hidden" : "flex items-center gap-[13px]"}>
            {accountKind === "registered" ? (
              <button
                ref={avatarTriggerRef}
                type="button"
                onClick={() => setEditingImage(true)}
                className="group relative flex h-14 w-14 shrink-0 items-center justify-center rounded-full transition-transform hover:scale-[1.03] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--cuadrao-green)]"
                aria-label={t("identity.change_image")}
                aria-expanded={editingImage}
                aria-controls="argus-avatar-theme-drawer"
                data-avatar-theme-trigger
              >
                <ProfileAvatar profile={profile} className={avatarClassName} style={avatarStyle} />
                <span className="pointer-events-none absolute -bottom-0.5 -right-0.5 flex h-6 w-6 items-center justify-center rounded-full bg-white text-black ring-1 ring-black/10 dark:bg-[#2b2e33] dark:text-white dark:ring-white/15" aria-hidden="true">
                  <Edit2 className="h-3 w-3" />
                </span>
              </button>
            ) : (
              <ProfileAvatar profile={profile} className={avatarClassName} style={avatarStyle} />
            )}
            {profileDetails}
          </div>

          {editingImage && profile && accountKind === "registered" ? (
            <div id="argus-avatar-theme-drawer">
              <IdentityEditor
                saved={saved}
                storedImage={storedImage}
                name={profileAvatarName(profile) ?? ""}
                onSave={saveImage}
                onRemove={removeImage}
                previewDetails={profileDetails}
                beforeTiles={(
                  <button ref={hideEditorRef} type="button" className="flex min-h-11 w-full items-center gap-2 text-left text-[14px] text-[#56635e] dark:text-white/70"
                    onClick={hideEditor} aria-label={t("settings.profile.avatar_theme.close")}>
                    <span>{t("settings.profile.avatar_theme.label")}</span>
                    <span aria-hidden="true" className="h-px flex-1 bg-black/10 dark:bg-white/10"/>
                    <span>{t("settings.profile.avatar_theme.hide")}</span>
                    <ChevronUp className="h-4 w-4" aria-hidden="true"/>
                  </button>
                )}
              />
            </div>
          ) : null}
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
