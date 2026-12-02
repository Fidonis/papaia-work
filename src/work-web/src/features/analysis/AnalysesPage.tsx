import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type DragEvent } from "react";
import { Link, useNavigate } from "react-router";

import { api, uploadFile } from "../../api/client";
import { keys, useAnalyses, useMe } from "../../api/queries";
import type { Analysis, AnalysisList, AnalysisSummary } from "../../api/types";
import { IconButton, Notice } from "../../frame/controls";
import { Icon } from "../../frame/Icon";
import { useI18n } from "../../i18n";
import { ErrorText, failureOf, type Failure } from "../../lib/errors";
import { formatDateTime, formatNumber } from "./format";

const ACCEPT = ".csv,.tsv,.txt,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

export function AnalysesPage() {
  const { t, locale } = useI18n();
  const me = useMe();
  const analyses = useAnalyses();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<Failure | null>(null);

  const partner = me.data?.partner_name ?? "papaia";

  const upload = async (file: File | undefined) => {
    if (!file || busy) return;
    setBusy(true);
    setError(null);
    try {
      const params = new URLSearchParams({ filename: file.name, locale });
      const created = await uploadFile<Analysis>(`/api/v1/analyses?${params}`, file);
      queryClient.setQueryData<Analysis>(keys.analysis(created.id), created);
      void queryClient.invalidateQueries({ queryKey: keys.analyses });
      navigate(`/analyses/${created.id}`);
    } catch (err) {
      setError(failureOf(err));
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  };

  const onDrop = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault();
    setDragging(false);
    void upload(event.dataTransfer.files[0]);
  };

  return (
    <section className="page">
      <div className="page-inner">
        <p className="pk-lead">{t("analyses.lead", { partner })}</p>

        <label
          className={dragging ? "dropzone over" : "dropzone"}
          aria-busy={busy}
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
        >
          <input
            ref={input}
            type="file"
            accept={ACCEPT}
            className="pk-sr-only"
            disabled={busy}
            onChange={(event) => void upload(event.target.files?.[0])}
          />
          <Icon name="upload" size="lg" />
          <b>{busy ? t("analyses.reading") : t("analyses.drop")}</b>
          <small>{t("analyses.formats")}</small>
        </label>
        {error ? (
          <Notice tone="error">
            <ErrorText failure={error} />
          </Notice>
        ) : null}
        <p className="privacy">
          <Icon name="lock" size="sm" />
          <span>{t("analyses.privacy")}</span>
        </p>

        <h2 className="section-title">{t("analyses.yours")}</h2>
        {analyses.isSuccess && analyses.data.items.length === 0 ? (
          <p className="muted">{t("analyses.empty")}</p>
        ) : null}
        <ul className="cards">
          {analyses.data?.items.map((item) => <AnalysisCard key={item.id} item={item} />)}
        </ul>
      </div>
    </section>
  );
}

function AnalysisCard({ item }: { item: AnalysisSummary }) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();

  const remove = async () => {
    if (!window.confirm(t("analyses.confirmDelete", { title: item.title }))) return;
    await api(`/api/v1/analyses/${item.id}`, { method: "DELETE" });
    queryClient.setQueryData<AnalysisList>(keys.analyses, (list) =>
      list ? { items: list.items.filter((a) => a.id !== item.id) } : list,
    );
    queryClient.removeQueries({ queryKey: keys.analysis(item.id) });
  };

  return (
    <li className="pk-card analysis-card">
      <Link to={`/analyses/${item.id}`} className="analysis-link">
        <Icon name="chart-column" />
        <span className="analysis-meta">
          <b className="ellipsis">{item.title}</b>
          <small className="ellipsis">
            <Icon name="file-spreadsheet" size="sm" /> {item.source_name}
          </small>
          <small>
            {t("analyses.size", {
              rows: formatNumber(locale, item.row_count),
              columns: formatNumber(locale, item.column_count),
            })}
            {" · "}
            {t("analyses.updated", { date: formatDateTime(locale, item.updated_at) })}
          </small>
        </span>
      </Link>
      <IconButton
        label={`${t("analyses.delete")}: ${item.title}`}
        icon="trash-2"
        title={t("analyses.delete")}
        onClick={() => void remove()}
      />
    </li>
  );
}
