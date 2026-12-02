import { Link } from "react-router";

import { useAnalyses } from "../../../api/queries";
import { useI18n } from "../../../i18n";
import { Moment, useFormats } from "../../../frame/formats";
import { List, ListRow } from "../../../frame/lists";
import { WidgetBody, WidgetHead, WidgetNote, useWidgetTitle, type WidgetProps } from "../parts";

export function AnalysesWidget({ widget, titleId, editing, tools }: WidgetProps<"analyses">) {
  const { t } = useI18n();
  const formats = useFormats();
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
        <List label={title} density="compact">
          {items.map((a) => (
            <ListRow
              key={a.id}
              linked
              symbol="file-spreadsheet"
              primary={
                <Link to={`/analyses/${a.id}`} className="pk-list-link">
                  {a.title}
                </Link>
              }
              meta={`${a.source_name} · ${t("dash.analyses.rows", { n: formats.number(a.row_count) })}`}
              trail={<Moment value={a.updated_at} show="list" />}
            />
          ))}
        </List>
      </WidgetBody>
    </>
  );
}
