// The organisation's retention period: the sentence that states it, and the mark on what it
// deletes soon. work-bff computes the date (`delete_after`).

import { useState } from "react";

import { useMe } from "../../api/queries";
import { Badge } from "../../frame/controls";
import { Moment } from "../../frame/formats";
import { useI18n } from "../../i18n";

/** Marked from this long before the deletion. */
const SOON_MS = 7 * 24 * 60 * 60 * 1000;

/** Nothing while there is no period. */
export function RetentionNote() {
  const { t } = useI18n();
  const days = useMe().data?.retention_days ?? 0;
  if (!days) return null;
  return <p className="muted">{t("retention.period", { days: String(days) })}</p>;
}

export function DeletionMark({ at }: { at: string | null | undefined }) {
  const { t } = useI18n();
  // The time of the first rendering: a render may not read the clock.
  const [now] = useState(() => Date.now());
  if (!at || Date.parse(at) - now > SOON_MS) return null;
  return (
    <Badge tone="warning">
      {t("retention.deletes")} <Moment value={at} show="date" />
    </Badge>
  );
}
