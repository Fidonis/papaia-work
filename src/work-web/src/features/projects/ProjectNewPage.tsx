// A new project: its name and instructions. Files and chats come on its own page.

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { api } from "../../api/client";
import { keys, useProjects } from "../../api/queries";
import type { Project } from "../../api/types";
import { announced } from "../../frame/bridge";
import { Notice } from "../../frame/controls";
import { Loading } from "../../frame/states";
import { useI18n } from "../../i18n";
import { failureOf, type Failure } from "../../lib/errors";
import { ProjectForm, type ProjectText } from "./ProjectForm";

export function ProjectNewPage() {
  const { t } = useI18n();
  const projects = useProjects();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);

  if (projects.isPending) return <Loading />;
  const limit = projects.data?.limit ?? 0;
  const full = Boolean(projects.data) && (projects.data?.items.length ?? 0) >= limit;

  const create = async (text: ProjectText) => {
    setBusy(true);
    setFailure(null);
    try {
      const created = await api<Project>("/api/v1/projects", { method: "POST", body: text });
      queryClient.setQueryData(keys.project(created.id), created);
      void queryClient.invalidateQueries({ queryKey: keys.projects, exact: true });
      void navigate(`/projects/${created.id}`, { state: announced(t("projects.created", { name: created.name })) });
    } catch (error) {
      setFailure(failureOf(error));
      setBusy(false);
    }
  };

  return (
    <section className="page">
      <div className="page-inner narrow">
        {full ? (
          <Notice tone="info">{t("projects.full", { limit: String(limit) })}</Notice>
        ) : (
          <ProjectForm
            initial={{ name: "", instructions: "" }}
            submit={t("projects.create")}
            busy={busy}
            failure={failure}
            onSubmit={(text) => void create(text)}
          >
            <Link className="pk-btn" data-pk-variant="ghost" to="/projects">
              {t("conversations.cancel")}
            </Link>
          </ProjectForm>
        )}
      </div>
    </section>
  );
}
