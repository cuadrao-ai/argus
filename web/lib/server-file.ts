import i18n from "i18next";

/** The language the server names a file and writes its text in. */
export const fileLanguage = () => ({ "Accept-Language": (i18n.resolvedLanguage || i18n.language)?.startsWith("en") ? "en" : "es-419" });

/** The name the server gave a download in `Content-Disposition`; null when it sent none. */
export function serverFileName(response: Response): string | null {
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1];
  return (encoded ? decodeURIComponent(encoded) : /filename="([^"]+)"/.exec(disposition)?.[1]) || null;
}
