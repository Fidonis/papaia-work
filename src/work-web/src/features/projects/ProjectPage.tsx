// One project: a new chat in it, its instructions, its files and its chats.

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useParams } from "react-router";

import { api, ApiError } from "../../api/client";
import { keys, useMe, useModels, useProject, useSettings } from "../../api/queries";
import type { Project } from "../../api/types";
import { announced } from "../../frame/bridge";
import { Button } from "../../frame/controls";
import { ConfirmDialog } from "../../frame/dialog";
import { useFrameTitle } from "../../frame/FrameBridge";
import { NotFound } from "../../frame/parts";
import { ErrorMessage, Loading } from "../../frame/states";
import { useToast } from "../../frame/toasts";
import { useI18n } from "../../i18n";
import { highestClass } from "../../lib/dataClasses";
import { failureOf, type Failure } from "../../lib/errors";
import { Composer } from "../chat/Composer";
import { currentModel, type Attachment } from "../chat/files";
import { ModelSelect } from "../chat/ModelSelect";
import { useStartConversation } from "../chat/useStartConversation";
import { ProjectChats } from "./ProjectChats";
import { ProjectFiles } from "./ProjectFiles";
import { ProjectForm, type ProjectText } from "./ProjectForm";

export function ProjectPage() {
  const { id = "" } = useParams<{ id: string }>();
  const project = useProject(id);
  useFrameTitle(project.data?.name);

  // Only what never arrived: a failed reload must not take the form and what was typed away.
  if (project.isLoadingError) {
    const failure = failureOf(project.error);
    if (project.error instanceof ApiError && project.error.status === 404) {
      return <NotFound correlationId={failure.correlationId} />;
    }
    return <ErrorMessage failure={failure} onRetry={() => void project.refetch()} />;
  }
  if (!project.data) return <Loading />;
  // A new address is a new page: nothing typed for one project stays for another.
  return <Content key={project.data.id} project={project.data} />;
}

function Content({ project }: { project: Project }) {
  const { t } = useI18n();
  return (
    <section className="page">
      <div className="page-inner project-page">
        <p className="pk-lead">{t("projects.page.lead")}</p>
        <NewChat project={project} />
        <Details project={project} />
        <ProjectFiles project={project} />
        <ProjectChats project={project} />
        <Remove project={project} />
      </div>
    </section>
  );
}

/** A first question that starts a chat in the project. */
function NewChat({ project }: { project: Project }) {
  const { t } = useI18n();
  const me = useMe();
  const settings = useSettings();
  const models = useModels();
  const { start, creating, error, unsent } = useStartConversation();
  const [model, setModel] = useState<string | null>(settings.default_model);
  const [attached, setAttached] = useState(0);
  // With a file, of the project or attached here, the chat gets the class of files.
  const dataClass =
    attached || project.files.length
      ? highestClass([models.data?.text_class, models.data?.file_class])
      : undefined;
  const chosen = currentModel(models.data, model);

  const send = (text: string, files?: Attachment[]) => {
    const body: Record<string, unknown> = { project: project.id, ...(model ? { model } : {}) };
    void start(body, model, text, files);
  };

  return (
    <section aria-labelledby="project-new-chat">
      <h2 id="project-new-chat">{t("projects.newChat")}</h2>
      <Composer
        partnerName={me.data?.partner_name ?? "papaia"}
        busy={creating}
        onSend={send}
        onStop={() => undefined}
        sendOnEnter={settings.send_on_enter}
        files={me.data?.files}
        seesPictures={!models.data || Boolean(chosen && models.data.vision?.includes(chosen))}
        onFiles={setAttached}
        restore={unsent}
        partner={<ModelSelect value={model} onChange={setModel} dataClass={dataClass} />}
      />
      {error ? <ErrorMessage failure={error} /> : null}
    </section>
  );
}

function Details({ project }: { project: Project }) {
  const { t } = useI18n();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);

  const save = async (text: ProjectText) => {
    setBusy(true);
    setFailure(null);
    try {
      const saved = await api<Project>(`/api/v1/projects/${encodeURIComponent(project.id)}`, {
        method: "PUT",
        body: text,
      });
      queryClient.setQueryData(keys.project(project.id), saved);
      void queryClient.invalidateQueries({ queryKey: keys.projects, exact: true });
      toast("success", t("projects.saved"));
    } catch (error) {
      setFailure(failureOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-labelledby="project-details">
      <h2 id="project-details">{t("projects.details")}</h2>
      <ProjectForm
        initial={project}
        submit={t("conversations.save")}
        busy={busy}
        failure={failure}
        onSubmit={(text) => void save(text)}
      />
    </section>
  );
}

function Remove({ project }: { project: Project }) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [asked, setAsked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);

  const remove = async () => {
    setBusy(true);
    setFailure(null);
    try {
      await api<void>(`/api/v1/projects/${encodeURIComponent(project.id)}`, { method: "DELETE" });
      queryClient.removeQueries({ queryKey: keys.project(project.id), exact: true });
      await queryClient.invalidateQueries({ queryKey: keys.projects, exact: true });
      // The chats go on without the project.
      void queryClient.invalidateQueries({ queryKey: ["conversation"] });
      void navigate("/projects", { state: announced(t("projects.deleted", { name: project.name })) });
    } catch (error) {
      setFailure(failureOf(error));
      setBusy(false);
      setAsked(false);
    }
  };

  return (
    <section aria-labelledby="project-delete">
      <h2 id="project-delete">{t("projects.delete")}</h2>
      <p className="muted">{t("projects.delete.text")}</p>
      {failure ? <ErrorMessage failure={failure} /> : null}
      <Button variant="danger" onClick={() => setAsked(true)}>
        {t("projects.delete")}
      </Button>
      {asked ? (
        <ConfirmDialog
          id="project-delete-dialog"
          title={t("projects.delete.title", { name: project.name })}
          text={t("projects.delete.text")}
          confirm={t("projects.delete")}
          busy={busy}
          onCancel={() => setAsked(false)}
          onConfirm={() => void remove()}
        />
      ) : null}
    </section>
  );
}
