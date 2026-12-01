import { IconCheck, IconSparkles } from "@tabler/icons-react";

import type { ViewSpec } from "../../api/types";
import { useI18n } from "../../i18n";
import { describeView, sameView } from "./format";

interface Props {
  view: ViewSpec;
  current: ViewSpec;
  onApply: (view: ViewSpec) => void;
}

/** A view the model suggested in a `papaia-view` block; the person applies it with one click. */
export function ViewSuggestion({ view, current, onApply }: Props) {
  const { t } = useI18n();
  const shown = sameView(view, current);
  return (
    <div className="suggestion">
      <IconSparkles size={16} aria-hidden />
      <div>
        <small>{t("suggestion.title")}</small>
        <span>{describeView(t, view)}</span>
      </div>
      {shown ? (
        <span className="tag subtle">
          <IconCheck size={12} aria-hidden />
          {t("suggestion.applied")}
        </span>
      ) : (
        <button type="button" className="btn xs" onClick={() => onApply(view)}>
          {t("suggestion.apply")}
        </button>
      )}
    </div>
  );
}
