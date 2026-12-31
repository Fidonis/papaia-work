// The chats of a project: listed, taken out of it, and an existing one moved in.

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { api } from "../../api/client";
import { keys, useConversations, useFrame } from "../../api/queries";
import type { Project, ProjectChat } from "../../api/types";
import { Button, Field } from "../../frame/controls";
import { Moment } from "../../frame/formats";
import { TableScroll } from "../../frame/lists";
import { rowLabel } from "../../frame/panel";
import { ErrorMessage } from "../../frame/states";
import { useToast } from "../../frame/toasts";
import { useI18n } from "../../i18n";
import { failureOf, type Failure } from "../../lib/errors";

export function ProjectChats({ project }: { project: Project }) {
  const { t } = useI18n();
  const frame = useFrame();
  const toast = useToast();
  const queryClient = useQueryClient();
  const conversations = useConversations();
  const [chosen, setChosen] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const [removed, setRemoved] = useState(0);
  // The row and its button are gone: the focus goes to the heading of the list.
  useEffect(() => {
    if (removed) heading.current?.focus();
  }, [removed]);

  const untitled = frame.data?.untitled ?? "";
  const inProject = new Set(project.chats.map((chat) => chat.id));
  const others = (conversations.data?.items ?? []).filter((conversation) => !inProject.has(conversation.id));

  const changed = async (id: string) => {
    await queryClient.invalidateQueries({ queryKey: keys.project(project.id), exact: true });
    void queryClient.invalidateQueries({ queryKey: keys.projects, exact: true });
    void queryClient.invalidateQueries({ queryKey: keys.conversation(id), exact: true });
  };

  const address = (id: string) =>
    `/api/v1/projects/${encodeURIComponent(project.id)}/chats/${encodeURIComponent(id)}`;

  const run = async (id: string, method: "PUT" | "DELETE", done: () => void) => {
    setBusy(true);
    setFailure(null);
    try {
      await api<void>(address(id), { method });
      await changed(id);
      done();
    } catch (error) {
      setFailure(failureOf(error));
    } finally {
      setBusy(false);
    }
  };

  const add = () => {
    if (!chosen) return;
    void run(chosen, "PUT", () => {
      setChosen("");
      toast("success", t("projects.chats.added"));
    });
  };

  const remove = (chat: ProjectChat) => {
    const title = rowLabel(chat.title, untitled);
    void run(chat.id, "DELETE", () => {
      toast("success", t("projects.chats.removed", { title }));
      setRemoved((count) => count + 1);
    });
  };

  return (
    <section aria-labelledby="project-chats">
      <h2 id="project-chats" ref={heading} tabIndex={-1}>
        {t("projects.chats.title")}
      </h2>
      {project.chats.length ? (
        <TableScroll label={t("projects.chats.title")}>
          <table className="pk-table">
            <thead>
              <tr>
                <th scope="col">{t("conversations.name")}</th>
                <th scope="col">{t("conversations.changed")}</th>
                <th scope="col">{t("projects.chats.actions")}</th>
              </tr>
            </thead>
            <tbody>
              {project.chats.map((chat) => {
                const title = rowLabel(chat.title, untitled);
                return (
                  <tr key={chat.id}>
                    <th scope="row">
                      <Link className="pk-link" to={`/c/${chat.id}`}>
                        {title}
                      </Link>
                    </th>
                    <td>
                      <Moment value={chat.updated_at} />
                    </td>
                    <td>
                      <Button
                        size="sm"
                        variant="ghost"
                        aria-label={t("projects.chats.removeNamed", { title })}
                        disabled={busy}
                        onClick={() => remove(chat)}
                      >
                        {t("projects.chats.remove")}
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </TableScroll>
      ) : (
        <p className="muted">{t("projects.chats.none")}</p>
      )}
      {failure ? <ErrorMessage failure={failure} /> : null}
      {others.length ? (
        <div className="pk-cluster project-add">
          <Field label={t("projects.chats.add")} hint={t("projects.chats.add.hint")}>
            {(control) => (
              <select {...control} value={chosen} onChange={(event) => setChosen(event.target.value)}>
                <option value="">{t("projects.chats.choose")}</option>
                {others.map((conversation) => (
                  <option key={conversation.id} value={conversation.id}>
                    {rowLabel(conversation.title, untitled)}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Button busy={busy} disabled={!chosen} onClick={add}>
            {t("projects.chats.addButton")}
          </Button>
        </div>
      ) : null}
    </section>
  );
}
