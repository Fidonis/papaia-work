// The files of a project: they apply to every chat in it. Uploaded one after the other, since
// reading one can take a while.

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { api, uploadProjectFile } from "../../api/client";
import { keys, useMe } from "../../api/queries";
import type { FileInfo, Project } from "../../api/types";
import { Button, Notice } from "../../frame/controls";
import { ConfirmDialog } from "../../frame/dialog";
import { Icon } from "../../frame/Icon";
import { ErrorMessage } from "../../frame/states";
import { useToast } from "../../frame/toasts";
import { useI18n } from "../../i18n";
import { failureOf, type Failure } from "../../lib/errors";
import { fileErrorKey, shownName } from "../chat/files";

interface Refused {
  name: string;
  failure: Failure;
}

export function ProjectFiles({ project }: { project: Project }) {
  const { t } = useI18n();
  const me = useMe();
  const toast = useToast();
  const queryClient = useQueryClient();
  const picker = useRef<HTMLInputElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const stop = useRef<AbortController | null>(null);
  const [reading, setReading] = useState<string | null>(null);
  const [refused, setRefused] = useState<Refused[]>([]);
  const [asked, setAsked] = useState<FileInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [removed, setRemoved] = useState(0);
  // Leaving the page stops an upload that is running.
  useEffect(() => () => stop.current?.abort(), []);
  // The row and its button are gone: the focus goes to the heading of the list.
  useEffect(() => {
    if (removed) heading.current?.focus();
  }, [removed]);

  const limits = me.data?.files;
  const full = project.files.length >= project.files_limit;
  const reload = () => queryClient.invalidateQueries({ queryKey: keys.project(project.id), exact: true });

  const add = async (files: File[]) => {
    const controller = new AbortController();
    stop.current = controller;
    setRefused([]);
    for (const file of files) {
      const name = shownName(file.name);
      setReading(name);
      try {
        await uploadProjectFile(project.id, file, controller.signal);
        await reload();
      } catch (error) {
        if (controller.signal.aborted) return;
        setRefused((old) => [...old, { name, failure: failureOf(error) }]);
      }
    }
    setReading(null);
    void queryClient.invalidateQueries({ queryKey: keys.projects, exact: true });
  };

  const remove = async (file: FileInfo) => {
    setBusy(true);
    setFailure(null);
    try {
      await api<void>(`/api/v1/projects/${encodeURIComponent(project.id)}/files/${encodeURIComponent(file.id)}`, {
        method: "DELETE",
      });
      await reload();
      void queryClient.invalidateQueries({ queryKey: keys.projects, exact: true });
      toast("success", t("projects.files.deleted", { name: file.name }));
      setRemoved((count) => count + 1);
    } catch (error) {
      setFailure(failureOf(error));
    } finally {
      setBusy(false);
      setAsked(null);
    }
  };

  return (
    <section aria-labelledby="project-files">
      <h2 id="project-files" ref={heading} tabIndex={-1}>
        {t("projects.files.title")}
      </h2>
      <p className="muted">{t("projects.files.hint", { limit: String(project.files_limit) })}</p>
      {project.files.length ? (
        <ul className="project-files">
          {project.files.map((file) => (
            <li key={file.id} className="pk-cluster">
              <a
                className="pk-link"
                href={`/api/v1/projects/${project.id}/files/${file.id}`}
                download={file.name}
                aria-label={t("files.download", { name: file.name })}
              >
                <Icon name="file-text" />
                {file.name}
              </a>
              {file.chars === 0 ? <span className="muted">{t("projects.files.empty")}</span> : null}
              <Button
                size="sm"
                variant="ghost"
                aria-label={t("projects.files.deleteNamed", { name: file.name })}
                onClick={() => setAsked(file)}
              >
                {t("projects.files.delete")}
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
      {failure ? <ErrorMessage failure={failure} /> : null}
      {refused.map(({ name, failure: why }) => {
        const key = fileErrorKey(why.envelope?.contractCode);
        return key ? (
          <Notice key={name} tone="error">
            {`${name}: ${t(key)}`}
          </Notice>
        ) : (
          <ErrorMessage key={name} failure={why} />
        );
      })}
      <p role="status" className="muted">
        {reading ? t("projects.files.reading", { name: reading }) : ""}
      </p>
      {limits ? (
        <div className="pk-cluster">
          <input
            ref={picker}
            type="file"
            multiple
            hidden
            aria-label={t("projects.files.add")}
            onChange={(event) => {
              const files = [...(event.target.files ?? [])];
              event.target.value = "";
              if (files.length) void add(files);
            }}
          />
          <Button icon="paperclip" disabled={full} busy={reading !== null} onClick={() => picker.current?.click()}>
            {t("projects.files.add")}
          </Button>
        </div>
      ) : null}
      {asked ? (
        <ConfirmDialog
          id="project-file-delete"
          title={t("projects.files.delete.title", { name: asked.name })}
          text={t("projects.files.delete.text")}
          confirm={t("projects.files.delete")}
          busy={busy}
          onCancel={() => setAsked(null)}
          onConfirm={() => void remove(asked)}
        />
      ) : null}
    </section>
  );
}
