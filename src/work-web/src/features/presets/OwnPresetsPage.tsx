// The person's own presets: the list, the way to use, change, copy and delete each of them.
// Nobody else sees it.

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { api } from "../../api/client";
import { keys, useOwnPresets } from "../../api/queries";
import { Button, Notice } from "../../frame/controls";
import { ConfirmDialog } from "../../frame/dialog";
import { Icon } from "../../frame/Icon";
import { TableScroll } from "../../frame/lists";
import { EmptyState, ErrorMessage, Skeleton } from "../../frame/states";
import { useToast } from "../../frame/toasts";
import { useI18n, type MessageKey } from "../../i18n";
import { failureOf, type Failure } from "../../lib/errors";

interface Asked {
  id: string;
  title: string;
}

export function OwnPresetsPage() {
  const { t } = useI18n();
  const presets = useOwnPresets();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [asked, setAsked] = useState<Asked | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const lead = useRef<HTMLParagraphElement>(null);
  const [removed, setRemoved] = useState(0);
  // The row and its buttons are gone: the focus goes back to the top of the list.
  useEffect(() => {
    if (removed) lead.current?.focus();
  }, [removed]);

  const remove = async ({ id, title }: Asked) => {
    setBusy(true);
    setFailure(null);
    try {
      await api<void>(`/api/v1/own-presets/${encodeURIComponent(id)}`, { method: "DELETE" });
      queryClient.removeQueries({ queryKey: keys.preset(id), exact: true });
      queryClient.removeQueries({ queryKey: keys.ownPreset(id), exact: true });
      await queryClient.invalidateQueries({ queryKey: keys.ownPresets, exact: true });
      void queryClient.invalidateQueries({ queryKey: keys.presets, exact: true });
      toast("success", t("presets.deleted", { title }));
      setRemoved((count) => count + 1);
    } catch (error) {
      setFailure(failureOf(error));
    } finally {
      setBusy(false);
      setAsked(null);
    }
  };

  const enabled = Boolean(presets.data?.enabled);
  const items = presets.data?.items ?? [];
  const limit = presets.data?.limit ?? 0;
  const full = enabled && items.length >= limit;
  const named = (action: MessageKey, title: string) => t("presets.rowAction", { action: t(action), title });

  return (
    <section className="page">
      <div className="page-inner">
        <p className="pk-lead" ref={lead} tabIndex={-1}>
          {t("presets.mine.lead")}
        </p>
        {presets.data && !enabled ? <Notice tone="warning">{t("presets.mine.off")}</Notice> : null}
        {full ? <Notice tone="info">{t("presets.mine.full", { limit: String(limit) })}</Notice> : null}
        {failure ? <ErrorMessage failure={failure} /> : null}
        <div className="pk-cluster preset-actions">
          {enabled && !full ? (
            <Link to="/presets/new" className="pk-btn" data-pk-variant="primary">
              <Icon name="plus" />
              {t("presets.mine.new")}
            </Link>
          ) : null}
        </div>
        {presets.isPending ? (
          <Skeleton lines={3} />
        ) : presets.isError ? (
          <ErrorMessage failure={failureOf(presets.error)} onRetry={() => void presets.refetch()} />
        ) : items.length ? (
          <TableScroll label={t("presets.col.title")}>
            <table className="pk-table">
              <thead>
                <tr>
                  <th scope="col">{t("presets.col.title")}</th>
                  <th scope="col">{t("presets.col.description")}</th>
                  <th scope="col">{t("presets.col.actions")}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((preset) => (
                  <tr key={preset.id}>
                    <th scope="row">{preset.title}</th>
                    <td>{preset.description}</td>
                    <td>
                      <div className="pk-cluster">
                        {enabled ? (
                          <>
                            <Link
                              to={`/presets/${preset.id}`}
                              className="pk-btn"
                              data-pk-variant="secondary"
                              data-pk-size="sm"
                              aria-label={named("presets.use", preset.title)}
                            >
                              {t("presets.use")}
                            </Link>
                            <Link
                              to={`/presets/${preset.id}/edit`}
                              className="pk-btn"
                              data-pk-variant="ghost"
                              data-pk-size="sm"
                              aria-label={named("presets.edit", preset.title)}
                            >
                              {t("presets.edit")}
                            </Link>
                            {full ? null : (
                              <Link
                                to={`/presets/new?copy=${encodeURIComponent(preset.id)}`}
                                className="pk-btn"
                                data-pk-variant="ghost"
                                data-pk-size="sm"
                                aria-label={named("presets.copy", preset.title)}
                              >
                                {t("presets.copy")}
                              </Link>
                            )}
                          </>
                        ) : null}
                        <Button
                          size="sm"
                          variant="ghost"
                          aria-label={named("presets.delete", preset.title)}
                          onClick={() => setAsked(preset)}
                        >
                          {t("presets.delete")}
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableScroll>
        ) : (
          <EmptyState icon="sparkles">{t("presets.mine.empty")}</EmptyState>
        )}
        {asked ? (
          <ConfirmDialog
            id="preset-delete"
            title={t("presets.delete.title", { title: asked.title })}
            text={t("presets.delete.text")}
            confirm={t("presets.delete")}
            busy={busy}
            onCancel={() => setAsked(null)}
            onConfirm={() => void remove(asked)}
          />
        ) : null}
      </div>
    </section>
  );
}
