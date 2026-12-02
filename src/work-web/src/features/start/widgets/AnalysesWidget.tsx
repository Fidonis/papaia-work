import { Link } from "react-router";

import { useAnalyses } from "../../../api/queries";
import { Icon } from "../../../frame/Icon";
import { useI18n } from "../../../i18n";
import { formatListDate } from "../../mail/mailText";
import { WidgetBody, WidgetHead, WidgetNote, useWidgetTitle, type WidgetProps } from "../parts";

export function AnalysesWidget({ widget, titleId, editing, tools }: WidgetProps<"analyses">) {
  const { t, locale } = useI18n();
  const analyses = useAnalyses();
  const title = useWidgetTitle(widget);
  const items = (analyses.data?.items ?? []).slice(0, widget.limit);

  return (
    <>
      <WidgetHead
        widget={widget}
        titleId={titleId}
        title={title}
        tools={tools}
        action={
          <Link className="pk-btn" data-pk-variant="ghost" data-pk-size="sm" to="/analyses">
            {t("dash.all")}
          </Link>
        }
      />
      <WidgetBody editing={editing}>
        {analyses.isError ? <WidgetNote>{t("dash.loadFailedPart")}</WidgetNote> : null}
        {analyses.isSuccess && items.length === 0 ? (
          <WidgetNote>
            {t("dash.analyses.empty")}{" "}
            <Link to="/analyses">{t("start.analyse")}</Link>
          </WidgetNote>
        ) : null}
        <ul className="widget-list">
          {items.map((a) => (
            <li key={a.id}>
              <Link to={`/analyses/${a.id}`} className="widget-row two-line">
                <Icon name="file-spreadsheet" size="sm" className="muted" />
                <span className="widget-row-text">
                  <span className="ellipsis">{a.title}</span>
                  <small className="ellipsis">
                    {a.source_name} · {t("dash.analyses.rows", { n: a.row_count.toLocaleString(locale) })}
                  </small>
                </span>
                <time dateTime={a.updated_at}>{formatListDate(locale, a.updated_at)}</time>
              </Link>
            </li>
          ))}
        </ul>
      </WidgetBody>
    </>
  );
}
