// Why servers were not offered to an answer: the knowledge map did not let them through (or could
// not be reached). They are entries of the answer's tool picks that carry a reason.

import type { ToolPick } from "../../api/types";
import { useI18n, type MessageKey } from "../../i18n";

const REASON_KEYS: Record<Exclude<NonNullable<ToolPick["reason"]>, "more">, MessageKey> = {
  class_too_high: "chat.notOffered.class_too_high",
  no_access: "chat.notOffered.no_access",
  unverified: "chat.notOffered.unverified",
  not_in_map: "chat.notOffered.not_in_map",
  not_offered: "chat.notOffered.not_offered",
  class_unchecked: "chat.notOffered.class_unchecked",
  map_refused: "chat.notOffered.map_refused",
  map_unreachable: "chat.notOffered.map_unreachable",
};

export function ToolNotes({ picks }: { picks: ToolPick[] }) {
  const { t } = useI18n();
  const notes = picks.flatMap((pick) => (pick.reason ? [{ title: pick.title, reason: pick.reason }] : []));
  if (notes.some((note) => note.reason === "map_refused")) {
    return <p className="note">{t("chat.notOffered.map_refused")}</p>;
  }
  if (notes.some((note) => note.reason === "map_unreachable")) {
    return <p className="note">{t("chat.notOffered.map_unreachable")}</p>;
  }
  const listed = notes.flatMap((note) => (note.reason === "more" ? [] : [note]));
  const more = picks.find((pick) => pick.reason === "more")?.count ?? 0;
  const servers = listed.map((note) => t(REASON_KEYS[note.reason as keyof typeof REASON_KEYS], { server: note.title }));
  if (more > 0) servers.push(t("chat.notOffered.more", { count: String(more) }));
  return <p className="note">{t("chat.notOffered", { servers: servers.join(", ") })}</p>;
}
