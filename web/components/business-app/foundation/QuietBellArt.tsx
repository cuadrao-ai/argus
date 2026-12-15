"use client";

import { useEffect } from "react";
import NextImage, { getImageProps, type ImageProps } from "next/image";

/** The picture of the bell's empty state. The screen and the early fetch both read it here. */
const ART = { src: "/images/notifications/quiet-bell.png", alt: "", width: 88, height: 88, sizes: "88px" } satisfies ImageProps;

export default function QuietBellArt() {
  return <NextImage {...ART} />;
}

/** Fetches the picture when the bell mounts, so the empty state has it at the first open. */
export function useQuietBellArtAhead() {
  useEffect(() => {
    const { sizes, srcSet: srcset } = getImageProps(ART).props;
    Object.assign(new Image(), { sizes, srcset });
  }, []);
}
