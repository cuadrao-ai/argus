"use client";

import type { CSSProperties } from "react";
import { Avatar } from "@/components/ui/Avatar";
import { activeProfilePhoto, type ApiUser } from "@/lib/account-types";

export function profileInitial(profile: ApiUser | null) {
  const source =
    profile?.display_name?.trim() ||
    profile?.username?.trim() ||
    profile?.email?.trim() ||
    "A";
  return source.charAt(0).toUpperCase();
}

/** The person's 56px avatar: their saved mark, else the initial on their avatar color. */
export default function ProfileAvatar({ profile, className, style }: { profile: ApiUser | null; className: string; style: CSSProperties | undefined }) {
  const photo = activeProfilePhoto(profile);
  if (photo && profile) return <Avatar key={photo} name={profile.display_name || profile.email} src={photo} theme={profile.avatar_theme} size={56}/>;
  return (
    <span aria-hidden="true" className={`flex h-14 w-14 shrink-0 items-center justify-center rounded-full text-[18px] font-bold ${className}`} style={style}>
      {profileInitial(profile)}
    </span>
  );
}
