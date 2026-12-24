import { panelRowActionsLabel } from "@papaia/kit";
import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type DragEvent } from "react";
import { Link, useNavigate } from "react-router";

import { uploadFile } from "../../api/client";
import { keys, useAnalyses, useMe } from "../../api/queries";
import type { Analysis, AnalysisSummary } from "../../api/types";
import { Moment, Num, useFormats } from "../../frame/formats";
import { Icon, SPRITE } from "../../frame/Icon";
import { List, ListRow } from "../../frame/lists";
import { ActionsMenu } from "../../frame/parts";
import { EmptyState, ErrorMessage, Skeleton } from "../../frame/states";
import { useI18n } from "../../i18n";
import { failureOf, type Failure } from "../../lib/errors";
import { DeletionMark, RetentionNote } from "../chat/Retention";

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

  const items = analyses.data?.items;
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
        {error ? <ErrorMessage failure={error} /> : null}
        <p className="privacy">
          <Icon name="lock" size="sm" />
          <span>{t("analyses.privacy")}</span>
        </p>

        <section aria-labelledby="analyses-yours">
          <div className="pk-section-head">
            <h2 id="analyses-yours">{t("analyses.yours")}</h2>
            {items?.length ? (
              <span className="pk-section-count">
                <Num value={items.length} />
              </span>
            ) : null}
          </div>
          <RetentionNote />
          {analyses.isPending ? <Skeleton /> : null}
          {analyses.isError ? (
            <ErrorMessage failure={failureOf(analyses.error)} onRetry={() => void analyses.refetch()} />
          ) : null}
          {items?.length === 0 ? (
            <EmptyState icon="chart-column">{t("analyses.empty")}</EmptyState>
          ) : null}
          {items?.length ? (
            <List label={t("analyses.yours")}>
              {items.map((item) => (
                <AnalysisRow key={item.id} item={item} />
              ))}
            </List>
          ) : null}
        </section>
      </div>
    </section>
  );
}

/** One analysis: its title as link, source, size and change, "Umbenennen" and "Löschen". */
function AnalysisRow({ item }: { item: AnalysisSummary }) {
  const { t, locale } = useI18n();
  const formats = useFormats();
  const me = useMe();
  return (
    <ListRow
      symbol="chart-column"
      primary={
        <Link className="pk-list-link" to={`/analyses/${item.id}`}>
          {item.title}
        </Link>
      }
      meta={
        <>
          <span>{item.source_name}</span>
          {" · "}
          {t("analyses.size", { rows: formats.number(item.row_count), columns: formats.number(item.column_count) })}
          {" · "}
          {t("analyses.updatedAt")} <Moment value={item.updated_at} />{" "}
          <DeletionMark at={item.delete_after} />
        </>
      }
      trail={
        <ActionsMenu
          label={panelRowActionsLabel(item.title, locale)}
          sprite={SPRITE}
          size="sm"
          csrfToken={me.data?.csrf_token ?? ""}
          items={[
            { label: t("analysis.rename"), href: `/analyses/${item.id}/rename` },
            { label: t("dialog.delete"), href: `/analyses/${item.id}/delete`, destructive: true },
          ]}
          link={(action, className) => (
            <Link className={className} data-pk-destructive={action.destructive ? "" : undefined} to={action.href}>
              {action.label}
            </Link>
          )}
        />
      }
    />
  );
}
