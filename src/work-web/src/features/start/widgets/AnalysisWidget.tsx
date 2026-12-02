import { useState } from "react";
import { Link } from "react-router";

import { ApiError } from "../../../api/client";
import { useAnalyses, useAnalysis } from "../../../api/queries";
import type { Analysis, ViewSpec } from "../../../api/types";
import { Button, Field } from "../../../frame/controls";
import { useI18n } from "../../../i18n";
import { KpiTile } from "../../analysis/AnalysisCanvas";
import { Chart } from "../../analysis/Chart";
import {
  categoryLabel,
  describeView,
  formatKey,
  formatNumber,
  keyKind,
  measureFormat,
} from "../../analysis/format";
import { useFormats } from "../../../frame/formats";
import { WidgetBody, WidgetHead, WidgetNote, useWidgetTitle, type WidgetProps } from "../parts";

const TABLE_ROWS = 8;

/**
 * One analysis pinned to the start page. The widget keeps only the analysis id: figures and
 * chart are read again as the person whenever the page opens (concept §9.3).
 */
export function AnalysisWidget({ widget, titleId, editing, tools, onChange }: WidgetProps<"analysis">) {
  const { t } = useI18n();
  const analysis = useAnalysis(widget.analysis_id ?? undefined);
  const gone = analysis.error instanceof ApiError && analysis.error.status === 404;
  const title = useWidgetTitle(widget, analysis.data?.title);

  return (
    <>
      <WidgetHead
        widget={widget}
        titleId={titleId}
        title={title}
        tools={tools}
        action={
          analysis.data ? (
            <Link className="pk-btn" data-pk-variant="ghost" data-pk-size="sm" to={`/analyses/${analysis.data.id}`}>
              {t("dash.open")}
            </Link>
          ) : null
        }
      />
      <WidgetBody editing={editing}>
        {!widget.analysis_id ? (
          <AnalysisChooser onChoose={(id) => onChange({ analysis_id: id })} />
        ) : gone ? (
          <WidgetNote>{t("dash.unavailable")}</WidgetNote>
        ) : analysis.isError ? (
          <WidgetNote>{t("dash.loadFailedPart")}</WidgetNote>
        ) : analysis.data ? (
          <Figures analysis={analysis.data} />
        ) : null}
      </WidgetBody>
    </>
  );
}

function Figures({ analysis }: { analysis: Analysis }) {
  const { t } = useI18n();
  const formats = useFormats();
  const view: ViewSpec = analysis.view;
  const result = analysis.result;
  const xColumn = analysis.columns.find((c) => c.name === view.x) ?? null;
  const seriesColumn = analysis.columns.find((c) => c.name === view.series) ?? null;
  const types = { x: keyKind(xColumn), series: keyKind(seriesColumn) };
  const format = measureFormat(analysis.columns, view);

  if (result.rows === 0) return <WidgetNote>{t("analysis.noData")}</WidgetNote>;

  return (
    <div className="widget-analysis">
      <div className="kpis compact">
        {result.kpis.slice(0, 3).map((kpi, i) => (
          <KpiTile key={`${kpi.kind}-${i}`} kpi={kpi} view={view} types={types} format={format} />
        ))}
      </div>
      {view.chart !== "table" ? (
        <Chart
          result={result}
          view={view}
          xType={types.x}
          seriesType={types.series}
          format={format}
          label={describeView(t, view)}
        />
      ) : (
        <table className="pk-table widget-table">
          <caption className="pk-sr-only">{describeView(t, view)}</caption>
          <tbody>
            {result.categories.slice(0, TABLE_ROWS).map((category, i) => (
              <tr key={category || `empty-${i}`}>
                <th scope="row" className="ellipsis">
                  {categoryLabel(t, formatKey(formats, category, types.x), Boolean(view.x))}
                </th>
                <td className="pk-num">{formatNumber(formats, result.totals[i] ?? null, format)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function AnalysisChooser({ onChoose }: { onChoose: (id: string) => void }) {
  const { t } = useI18n();
  const analyses = useAnalyses();
  const items = analyses.data?.items ?? [];
  const [chosen, setChosen] = useState("");

  if (analyses.isSuccess && items.length === 0) {
    return (
      <WidgetNote>
        {t("dash.analysis.none")} <Link to="/analyses">{t("start.analyse")}</Link>
      </WidgetNote>
    );
  }
  return (
    <form
      className="widget-choose"
      onSubmit={(event) => {
        event.preventDefault();
        if (chosen) onChoose(chosen);
      }}
    >
      <Field label={t("dash.analysis.choose")}>
        {(control) => (
          <select {...control} value={chosen} onChange={(event) => setChosen(event.target.value)}>
            <option value="">{t("dash.settings.choose")}</option>
            {items.map((a) => (
              <option key={a.id} value={a.id}>
                {a.title}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Button size="sm" type="submit" disabled={!chosen}>
        {t("dash.analysis.pin")}
      </Button>
    </form>
  );
}
