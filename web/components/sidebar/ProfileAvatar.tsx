"use client";

import type { CSSProperties } from "react";
import { Avatar, initialsOf } from "@/components/ui/Avatar";
import { activeProfilePhoto, type ApiUser } from "@/lib/account-types";

import { profileAvatarName } from "@/lib/account-profile";

/** The person's 56px avatar: their saved mark, else the shared initials on their avatar color. */
export default function ProfileAvatar({ profile, className, style }: { profile: ApiUser | null; className: string; style: CSSProperties | undefined }) {
  const name = profileAvatarName(profile);
  const photo = activeProfilePhoto(profile);
  if (photo || !name) return <Avatar key={photo} name={name} src={photo} version={profile?.photo_version} theme={profile?.avatar_theme} size={56} />;
  return (
    <span aria-hidden="true" className={`flex h-14 w-14 shrink-0 items-center justify-center rounded-full text-[18px] font-bold ${className}`} style={style}>
      {initialsOf(name)}
    </span>
  );
}
