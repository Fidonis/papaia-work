import { useQueryClient } from "@tanstack/react-query";
import {
  IconAlertTriangle,
  IconChartBar,
  IconFileSpreadsheet,
  IconLock,
  IconTrash,
  IconUpload,
} from "@tabler/icons-react";
import { useEffect, useRef, useState, type DragEvent } from "react";
import { Link, useNavigate } from "react-router";

import { ApiError, api, uploadFile } from "../../api/client";
import { keys, useAnalyses, useMe } from "../../api/queries";
import type { Analysis, AnalysisList, AnalysisSummary } from "../../api/types";
import { useI18n } from "../../i18n";
import { errorText } from "../chat/MessageView";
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
  const [error, setError] = useState<string | null>(null);

  const partner = me.data?.partner_name ?? "papaia";

  useEffect(() => {
    document.title = `${t("analyses.title")} · ${t("app.name")} ${t("app.area")}`;
  }, [t]);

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
      setError(err instanceof ApiError ? err.detail : "network");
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
    <section className="page" aria-labelledby="analyses-title">
      <div className="page-inner">
        <h1 id="analyses-title" className="page-title">
          {t("analyses.title")}
        </h1>
        <p className="lead">{t("analyses.lead", { partner })}</p>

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
            className="sr-only"
            disabled={busy}
            onChange={(event) => void upload(event.target.files?.[0])}
          />
          <IconUpload size={22} aria-hidden />
          <b>{busy ? t("analyses.reading") : t("analyses.drop")}</b>
          <small>{t("analyses.formats")}</small>
        </label>
        {error ? (
          <p className="alert error" role="alert">
            <IconAlertTriangle size={16} aria-hidden />
            <span>{errorText(t, error)}</span>
          </p>
        ) : null}
        <p className="privacy">
          <IconLock size={14} aria-hidden />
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
    <li className="card analysis-card">
      <Link to={`/analyses/${item.id}`} className="analysis-link">
        <IconChartBar size={18} aria-hidden />
        <span className="analysis-meta">
          <b className="ellipsis">{item.title}</b>
          <small className="ellipsis">
            <IconFileSpreadsheet size={12} aria-hidden /> {item.source_name}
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
      <button
        type="button"
        className="icon-btn sm"
        aria-label={`${t("analyses.delete")}: ${item.title}`}
        title={t("analyses.delete")}
        onClick={() => void remove()}
      >
        <IconTrash size={16} aria-hidden />
      </button>
    </li>
  );
}
