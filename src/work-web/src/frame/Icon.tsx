// Symbols of the kit's sprite (D37 in docs/kit-integration.md): the kit's icon markup, an
// `svg.pk-icon` with a `<use>` of `/_kit/<version>/icons/sprite.svg#pk-icon-<name>` as the frame
// serves it, in one of the kit's three sizes and hidden from assistive technology. The text next
// to it or the control's label names it; a symbol that stands alone gets `label`, written as
// hidden text beside it.

import { KIT_VERSION } from "@papaia/kit";

/** The kit's sprite under the version the frame serves it at. */
export const SPRITE = `/_kit/${KIT_VERSION}/icons/sprite.svg`;

/**
 * The symbols of the sprite the workplace draws. Each one is a drawing of the pinned kit's sprite
 * (tests/work-bff/test_web_symbols.py reads both).
 */
export const SYMBOLS = [
  "archive",
  "arrow-down-right",
  "arrow-left",
  "arrow-up-right",
  "arrow-up-to-line",
  "chart-column",
  "chart-line",
  "chat",
  "check",
  "chevron-down",
  "chevron-left",
  "chevron-right",
  "chevron-up",
  "circle-check",
  "circle-x",
  "close",
  "cloud",
  "code",
  "copy",
  "database",
  "download",
  "external-link",
  "file-spreadsheet",
  "file-text",
  "flag",
  "folder",
  "forward",
  "funnel",
  "grip-vertical",
  "history",
  "inbox",
  "info",
  "key",
  "layout-dashboard",
  "layout-grid",
  "list",
  "loader",
  "lock",
  "mail",
  "mail-open",
  "me",
  "message-square-plus",
  "messages-square",
  "octagon-alert",
  "paperclip",
  "pencil",
  "pin",
  "plug",
  "plug-zap",
  "plus",
  "presentation",
  "refresh-cw",
  "reply-all",
  "rotate-ccw",
  "search",
  "send",
  "server",
  "settings",
  "shield-check",
  "sign-out",
  "sparkles",
  "square",
  "square-pen",
  "sticky-note",
  "table",
  "trash-2",
  "undo-2",
  "unplug",
  "upload",
  "warning",
] as const;

export type SymbolName = (typeof SYMBOLS)[number];

/**
 * Names the kit's markup gives a drawing of the sprite under another name: `go`, the arrow of a
 * module tile, is the chevron the kit's stylesheet turns (`.pk-tile-go`).
 */
const ALIASES = { go: "chevron-down" } as const satisfies Record<string, SymbolName>;

interface Props {
  name: SymbolName | keyof typeof ALIASES;
  /** The kit's sizes: `sm` 16 px, `md` 20 px (also without a size), `lg` 24 px. */
  size?: "sm" | "md" | "lg";
  /** Turns, as in the kit's loading state. */
  spin?: boolean;
  className?: string;
  /** The name of a symbol that stands alone, for assistive technology. */
  label?: string;
}

export function Icon({ name, size, spin = false, className, label }: Props) {
  const symbol = (
    <svg
      className={className ? `pk-icon ${className}` : "pk-icon"}
      data-pk-size={size}
      data-pk-spin={spin ? "" : undefined}
      aria-hidden="true"
      focusable="false"
      data-pk-symbol={name}
    >
      <use href={`${SPRITE}#pk-icon-${name === "go" ? ALIASES.go : name}`} />
    </svg>
  );
  if (!label) return symbol;
  return (
    <>
      {symbol}
      <span className="pk-sr-only">{label}</span>
    </>
  );
}
