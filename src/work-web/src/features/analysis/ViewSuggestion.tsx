import type { ViewSpec } from "../../api/types";
import { Badge, Button } from "../../frame/controls";
import { Icon } from "../../frame/Icon";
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
      <Icon name="sparkles" size="sm" />
      <div>
        <small>{t("suggestion.title")}</small>
        <span>{describeView(t, view)}</span>
      </div>
      {shown ? (
        <Badge icon="check">{t("suggestion.applied")}</Badge>
      ) : (
        <Button size="sm" onClick={() => onApply(view)}>
          {t("suggestion.apply")}
        </Button>
      )}
    </div>
  );
}
