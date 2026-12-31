// The project a conversation belongs to, above its messages: the way to it and out of it.

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { api } from "../../api/client";
import { keys } from "../../api/queries";
import type { Conversation, ProjectRef } from "../../api/types";
import { Button } from "../../frame/controls";
import { ErrorMessage } from "../../frame/states";
import { useToast } from "../../frame/toasts";
import { useI18n } from "../../i18n";
import { failureOf, type Failure } from "../../lib/errors";

export function ProjectNote({ project, conversationId }: { project: ProjectRef; conversationId: string }) {
  const { t } = useI18n();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);

  const leave = async () => {
    setBusy(true);
    setFailure(null);
    try {
      await api<void>(
        `/api/v1/projects/${encodeURIComponent(project.id)}/chats/${encodeURIComponent(conversationId)}`,
        { method: "DELETE" },
      );
      queryClient.setQueryData<Conversation>(keys.conversation(conversationId), (old) =>
        old ? { ...old, project: null } : old,
      );
      void queryClient.invalidateQueries({ queryKey: keys.projects });
      toast("success", t("projects.note.left", { name: project.name }));
    } catch (error) {
      setFailure(failureOf(error));
      setBusy(false);
    }
  };

  return (
    <div className="project-note">
      <div className="pk-cluster">
        <p className="muted">
          {t("projects.note")}{" "}
          <Link className="pk-link" to={`/projects/${project.id}`}>
            {project.name}
          </Link>
        </p>
        <Button size="sm" variant="ghost" busy={busy} onClick={() => void leave()}>
          {t("projects.note.leave")}
        </Button>
      </div>
      {failure ? <ErrorMessage failure={failure} /> : null}
    </div>
  );
}
