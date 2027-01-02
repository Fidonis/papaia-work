// What a release of debug shows and what it redacts, as work-bff says it for the classes of this
// installation. Nothing here is fixed: a text that names a source work-bff shows would be wrong.

import type { Readable } from "../../api/types";
import { useI18n } from "../../i18n";

const SOURCES = ["written", "personal", "files", "projects_with_files", "tables", "mail"] as const;

/** `everybody`: for the administration, which reads about all users and not about itself. */
export function ReadableTexts({ readable, everybody = false }: { readable: Readable; everybody?: boolean }) {
  const { t } = useI18n();
  const name = (source: (typeof SOURCES)[number]) =>
    t(source === "written" && everybody ? "debug.source.written.all" : `debug.source.${source}`);
  const list = (shown: boolean) =>
    SOURCES.filter((source) => readable[source] === shown)
      .map(name)
      .join(", ");
  const shown = list(true);
  const redacted = list(false);
  return (
    <p>
      {shown ? t("debug.readable", { list: shown }) : null} {redacted ? t("debug.redacted", { list: redacted }) : null}
    </p>
  );
}
