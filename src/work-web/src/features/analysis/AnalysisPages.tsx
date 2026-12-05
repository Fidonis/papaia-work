// The pages behind the header actions of an analysis and the row actions of the list
// /analyses: renaming one (/analyses/:id/rename) and deleting one with its conversation
// (/analyses/:id/delete, the kit's pattern 5). A change updates the cached analysis and list; the
// next page confirms it with a toast. "Abbrechen" goes back to where the person came from.

import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";

import { api } from "../../api/client";
import { keys, useAnalysis, useMe } from "../../api/queries";
import type { Analysis, AnalysisList } from "../../api/types";
import { announced } from "../../frame/bridge";
import { Button, Field } from "../../frame/controls";
import { DestructiveDialog } from "../../frame/dialog";
import { NotFound } from "../../frame/parts";
import { ErrorMessage, Loading } from "../../frame/states";
import { useI18n } from "../../i18n";
import { failureOf, type Failure } from "../../lib/errors";

/** Back to the page the person came from, or to the analysis on a page opened directly. */
function useBack(id: string): () => void {
  const navigate = useNavigate();
  const location = useLocation();
  return () => {
    if (location.key !== "default") void navigate(-1);
    else void navigate(`/analyses/${id}`);
  };
}

function useStore() {
  const queryClient = useQueryClient();
  return {
    renamed: (updated: Analysis) => {
      queryClient.setQueryData<Analysis>(keys.analysis(updated.id), updated);
      queryClient.setQueryData<AnalysisList>(keys.analyses, (list) =>
        list ? { items: list.items.map((a) => (a.id === updated.id ? { ...a, ...updated } : a)) } : list,
      );
    },
    deleted: (id: string) => {
      queryClient.setQueryData<AnalysisList>(keys.analyses, (list) =>
        list ? { items: list.items.filter((a) => a.id !== id) } : list,
      );
      queryClient.removeQueries({ queryKey: keys.analysis(id), exact: true });
      // Its conversation went with it.
      void queryClient.invalidateQueries({ queryKey: keys.conversations });
    },
  };
}

/** /analyses/:id/rename: a new title for the analysis. */
export function AnalysisRenamePage() {
  const { id = "" } = useParams<{ id: string }>();
  const { t } = useI18n();
  const navigate = useNavigate();
  const analysis = useAnalysis(id);
  const store = useStore();
  const back = useBack(id);
  const [title, setTitle] = useState<string | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);

  if (analysis.isError) return <NotFound correlationId={failureOf(analysis.error).correlationId} />;
  if (!analysis.data) return <Loading />;
  const value = title ?? analysis.data.title;

  const save = async (event: FormEvent) => {
    event.preventDefault();
    const next = value.trim();
    if (!next) return;
    try {
      const updated = await api<Analysis>(`/api/v1/analyses/${id}`, { method: "PATCH", body: { title: next } });
      store.renamed(updated);
      void navigate(`/analyses/${id}`, { state: announced(t("panel.renamed", { title: updated.title })) });
    } catch (error) {
      setFailure(failureOf(error));
    }
  };

  return (
    <section className="page">
      <form className="page-inner narrow" onSubmit={(event) => void save(event)}>
        <Field label={t("analysis.renameLabel")} required>
          {(control) => (
            <input {...control} value={value} maxLength={200} autoFocus onChange={(event) => setTitle(event.target.value)} />
          )}
        </Field>
        {failure ? <ErrorMessage failure={failure} /> : null}
        <div className="pk-form-actions">
          <Button variant="primary" type="submit">
            {t("conversations.save")}
          </Button>
          <Link
            className="pk-btn"
            data-pk-variant="ghost"
            to={`/analyses/${id}`}
            onClick={(event) => {
              event.preventDefault();
              back();
            }}
          >
            {t("conversations.cancel")}
          </Link>
        </div>
      </form>
    </section>
  );
}

/** /analyses/:id/delete: deleting the analysis and its conversation for good (pattern 5). */
export function AnalysisDeletePage() {
  const { id = "" } = useParams<{ id: string }>();
  const { t } = useI18n();
  const navigate = useNavigate();
  const me = useMe();
  const analysis = useAnalysis(id);
  const store = useStore();
  const back = useBack(id);
  const [failure, setFailure] = useState<Failure | null>(null);

  if (analysis.isError) return <NotFound correlationId={failureOf(analysis.error).correlationId} />;
  if (!analysis.data) return <Loading />;
  const label = analysis.data.title;

  const remove = async () => {
    try {
      await api(`/api/v1/analyses/${id}`, { method: "DELETE" });
      store.deleted(id);
      void navigate("/analyses", { state: announced(t("panel.deleted", { title: label })) });
    } catch (error) {
      setFailure(failureOf(error));
    }
  };

  return (
    <section className="page">
      <div className="page-inner narrow">
        <DestructiveDialog
          id="work-delete"
          object={label}
          csrfToken={me.data?.csrf_token ?? ""}
          failure={failure ? <ErrorMessage failure={failure} /> : null}
          onCancel={back}
          onDelete={() => void remove()}
        />
      </div>
    </section>
  );
}
