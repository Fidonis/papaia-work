// Small helpers for showing a person and where their account lives.

/** Up to two letters for the avatar: first and last word of the name. */
export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const first = parts[0]?.[0] ?? "?";
  const last = parts.length > 1 ? (parts[parts.length - 1]?.[0] ?? "") : "";
  return (first + last).toUpperCase();
}

/** The host (and port) of the identity provider, shorter to read than the issuer URL. */
export function issuerHost(issuer: string | null): string {
  if (!issuer) return "";
  try {
    return new URL(issuer).host;
  } catch {
    return issuer;
  }
}

/** The name of a language tag in the language of the page, e.g. "de" → "Deutsch". */
export function languageName(tag: string | null, uiLocale: string): string {
  if (!tag) return "";
  try {
    return new Intl.DisplayNames([uiLocale], { type: "language" }).of(tag) ?? tag;
  } catch {
    // not a valid language tag
    return tag;
  }
}
