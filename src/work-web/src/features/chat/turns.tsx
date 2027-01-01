// Running conversation steps, kept outside the pages so that a step keeps streaming while
// the person moves to another conversation and back.

import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { createContext, useContext, useMemo, useSyncExternalStore, type ReactNode } from "react";

import { errorFrom, headers, newCorrelationId, signIn, uploadConversationFile } from "../../api/client";
import { keys, withConversation } from "../../api/queries";
import { readEvents } from "../../api/sse";
import type { Conversation, ConversationList, FileNote, Message, ToolLine, ToolPick } from "../../api/types";
import { NOTICE_HEADER, shownNotices } from "../debug/shown";
import { NETWORK, failureOf, storedFailure, type Failure } from "../../lib/errors";
import { shownName, type Attachment } from "./files";

export type LiveStatus = "streaming" | "stopped" | "failed" | "complete";

export interface LiveTurn {
  conversationId: string;
  regenerate: boolean;
  /** The own message sent again with new text: it replaces itself and everything after it. */
  editOf: string | null;
  content: string | null;
  model: string | null;
  userMessage: Message | null;
  assistantId: string | null;
  text: string;
  reasoning: string;
  status: LiveStatus;
  error: Failure | null;
  /** True once work-bff stored the step (turn.started). */
  stored: boolean;
  /** Tool calls of this answer, as they happen. */
  tools: ToolLine[];
  /** A server that needs the person to sign in at its provider (connection.required). */
  connection: { serverId: string; server: string } | null;
  /** The file being uploaded before the message is sent. */
  uploading: { name: string; index: number; count: number } | null;
  /** A file the upload failed on. */
  failedFile: string | null;
  /** The message with its files was not sent; it is not shown in the conversation. */
  notSent: boolean;
  /** The text and files of a message that was not sent, for the composer to take back. */
  restore: Draft | null;
  /** The files the model got only in part (turn.started). */
  fileNotes: FileNote[];
  /** The tool servers chosen for the question (turn.started). */
  toolPicks: ToolPick[];
}

/** A message with files as the composer held it. */
export interface Draft {
  nonce: number;
  text: string;
  files: Attachment[];
}

export interface StartTurn {
  conversationId: string;
  content?: string;
  model?: string | null;
  locale: string;
  /** Further fields of the request, e.g. what the person has open beside the conversation. */
  extra?: Record<string, unknown>;
  /** Files of the message: uploaded first, then sent with it. */
  files?: Attachment[];
  /** Sends `content` as the new text of an own message; `lastMessageId` is the newest
   * message the person saw. */
  edit?: { messageId: string; lastMessageId: string };
  /** The notices of debug on the page when the person sent it; those of now without it. */
  notices?: string[];
}

export interface Decide {
  conversationId: string;
  actionId: string;
  decision: "confirm" | "decline";
  locale: string;
}

type Listener = () => void;

let drafts = 0;

const NOTHING_YET = {
  assistantId: null,
  text: "",
  reasoning: "",
  status: "streaming" as const,
  error: null,
  stored: false,
  tools: [],
  connection: null,
  uploading: null,
  failedFile: null,
  notSent: false,
  restore: null,
  fileNotes: [],
  toolPicks: [],
};

export class TurnStore {
  private turns = new Map<string, LiveTurn>();
  private controllers = new Map<string, AbortController>();
  private listeners = new Set<Listener>();
  private queryClient: QueryClient;

  constructor(queryClient: QueryClient) {
    this.queryClient = queryClient;
  }

  subscribe = (listener: Listener): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  get(conversationId: string | undefined): LiveTurn | undefined {
    return conversationId ? this.turns.get(conversationId) : undefined;
  }

  isRunning(conversationId: string | undefined): boolean {
    return this.get(conversationId)?.status === "streaming";
  }

  private set(turn: LiveTurn | undefined, conversationId: string): void {
    if (turn) this.turns.set(conversationId, turn);
    else this.turns.delete(conversationId);
    for (const listener of this.listeners) listener();
  }

  private update(conversationId: string, patch: Partial<LiveTurn>): void {
    const current = this.turns.get(conversationId);
    if (current) this.set({ ...current, ...patch }, conversationId);
  }

  stop(conversationId: string): void {
    this.controllers.get(conversationId)?.abort();
  }

  dismiss(conversationId: string): void {
    if (!this.isRunning(conversationId)) this.set(undefined, conversationId);
  }

  /** The composer has taken the draft back. */
  restored(conversationId: string): void {
    this.update(conversationId, { restore: null });
  }

  async start({
    conversationId,
    content,
    model,
    locale,
    extra,
    edit,
    files = [],
    // Now and not once the files are uploaded: a notice that comes up meanwhile was not seen.
    notices = shownNotices(),
  }: StartTurn): Promise<void> {
    if (this.isRunning(conversationId)) return;
    const regenerate = content === undefined;
    const now = new Date().toISOString();
    this.set(
      {
        conversationId,
        regenerate,
        editOf: edit?.messageId ?? null,
        content: content ?? null,
        model: model ?? null,
        userMessage: regenerate
          ? null
          : {
              id: edit?.messageId ?? `pending-${now}`,
              role: "user",
              content: content ?? "",
              reasoning: null,
              status: "complete",
              error: null,
              model: null,
              created_at: now,
              files: files.map(({ file }) => ({ name: shownName(file.name), size: file.size })),
            },
        ...NOTHING_YET,
      },
      conversationId,
    );

    const controller = new AbortController();
    this.controllers.set(conversationId, controller);
    let attachments = files;
    if (files.length) {
      const uploaded = await this.upload(conversationId, content ?? "", files, controller);
      if (!uploaded) return;
      attachments = uploaded;
    }
    const path = edit ? `messages/${edit.messageId}/edit` : regenerate ? "regenerate" : "messages";
    const body = regenerate
      ? { ...extra, model: model ?? null, locale }
      : {
          ...extra,
          content,
          model: model ?? null,
          locale,
          ...(attachments.length ? { files: attachments.map((a) => a.uploaded?.id) } : {}),
        };
    await this.stream(
      conversationId,
      path,
      edit ? { ...body, last_message_id: edit.lastMessageId } : body,
      controller,
      attachments.length ? { text: content ?? "", files: attachments } : undefined,
      notices,
    );
  }

  /** Uploads the files one after the other. A file that fails or a stop sends nothing: the
   * draft goes back to the composer and null is returned. */
  private async upload(
    conversationId: string,
    text: string,
    files: Attachment[],
    controller: AbortController,
  ): Promise<Attachment[] | null> {
    const done = [...files];
    for (const [index, attachment] of files.entries()) {
      if (attachment.uploaded) continue;
      this.update(conversationId, {
        uploading: { name: shownName(attachment.file.name), index: index + 1, count: files.length },
      });
      try {
        const uploaded = await uploadConversationFile(conversationId, attachment.file, controller.signal);
        done[index] = { ...attachment, uploaded, conversationId, failure: undefined };
      } catch (error) {
        const stopped = controller.signal.aborted;
        const failure = stopped ? null : failureOf(error);
        if (failure) done[index] = { ...attachment, failure };
        this.controllers.delete(conversationId);
        this.update(conversationId, {
          status: stopped ? "stopped" : "failed",
          error: failure,
          uploading: null,
          failedFile: stopped ? null : shownName(attachment.file.name),
          notSent: true,
          restore: { nonce: ++drafts, text, files: done },
        });
        return null;
      }
    }
    this.update(conversationId, { uploading: null });
    return done;
  }

  /** The person's decision on a write waiting in the conversation (concept W1 §7.4). */
  async decide({ conversationId, actionId, decision, locale }: Decide): Promise<void> {
    if (this.isRunning(conversationId)) return;
    this.set(
      {
        conversationId,
        regenerate: false,
        editOf: null,
        content: null,
        model: null,
        userMessage: null,
        ...NOTHING_YET,
      },
      conversationId,
    );
    const controller = new AbortController();
    this.controllers.set(conversationId, controller);
    await this.stream(conversationId, `actions/${actionId}`, { decision, locale }, controller);
  }

  private async stream(
    conversationId: string,
    path: string,
    body: unknown,
    controller: AbortController,
    draft?: Omit<Draft, "nonce">,
    notices: string[] = [],
  ): Promise<void> {
    let finished = false;
    const correlationId = newCorrelationId();
    try {
      const response = await fetch(`/api/v1/conversations/${conversationId}/${path}`, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          ...headers("POST", true, correlationId),
          Accept: "text/event-stream",
          ...(notices.length ? { [NOTICE_HEADER]: notices.join(",") } : {}),
        },
        body: JSON.stringify(body),
        signal: controller.signal,
      });
      if (response.status === 401) signIn();
      if (!response.ok || !response.body) {
        const error = await errorFrom(response, correlationId);
        this.update(conversationId, { status: "failed", error: failureOf(error) });
        return;
      }
      for await (const { event, data } of readEvents(response.body)) {
        finished = this.apply(conversationId, event, data as Record<string, unknown>) || finished;
      }
      if (!finished) this.update(conversationId, { status: "failed", error: { code: NETWORK } });
    } catch (error) {
      if (controller.signal.aborted) {
        this.update(conversationId, { status: "stopped" });
      } else {
        console.warn("conversation step failed", error);
        this.update(conversationId, { status: "failed", error: { code: NETWORK } });
      }
    } finally {
      this.controllers.delete(conversationId);
      this.keepDraft(conversationId, draft);
      await this.settle(conversationId);
    }
  }

  /** A message with files that was refused: its text and files go back to the composer. */
  private keepDraft(conversationId: string, draft: Omit<Draft, "nonce"> | undefined): void {
    const turn = this.turns.get(conversationId);
    if (!draft || !turn || turn.stored || turn.status !== "failed") return;
    // A file that is gone is uploaded again.
    const gone = turn.error?.envelope?.contractCode === "file_missing";
    const files = gone ? draft.files.map((a) => ({ ...a, uploaded: undefined })) : draft.files;
    this.update(conversationId, { notSent: true, restore: { nonce: ++drafts, text: draft.text, files } });
  }

  /** Applies one event; returns true when the step ended on the server. */
  private apply(conversationId: string, event: string, data: Record<string, unknown>): boolean {
    const turn = this.turns.get(conversationId);
    if (!turn) return false;
    switch (event) {
      case "turn.started":
        this.update(conversationId, {
          stored: true,
          assistantId: String(data.assistant_message_id),
          userMessage: (data.user_message as Message | null) ?? turn.userMessage,
          model: (data.model as string) ?? turn.model,
          fileNotes: (data.file_notes as FileNote[] | undefined) ?? [],
          toolPicks: (data.tool_picks as ToolPick[] | undefined) ?? [],
        });
        // A server asking for a sign-in: the list must not call it connected any more.
        if ((data.tool_picks as ToolPick[] | undefined)?.some((pick) => pick.sign_in)) {
          void this.queryClient.invalidateQueries({ queryKey: keys.mcpServers });
        }
        this.touchInCache(conversationId);
        return false;
      case "conversation.updated":
        this.renameInCache(conversationId, String(data.title ?? ""));
        return false;
      case "reasoning.delta":
        this.update(conversationId, { reasoning: turn.reasoning + String(data.delta ?? "") });
        return false;
      case "text.delta":
        this.update(conversationId, { text: turn.text + String(data.delta ?? "") });
        return false;
      case "text.done":
        this.update(conversationId, { text: String(data.text ?? turn.text) });
        return false;
      case "tool.started":
      case "confirm.requested":
        this.update(conversationId, { tools: [...turn.tools, data as unknown as ToolLine] });
        return false;
      case "tool.finished":
      case "confirm.resolved":
        this.patchTool(conversationId, String(data.id), {
          status: data.status as ToolLine["status"],
          ...(data.error !== undefined ? { error: text(data.error) } : {}),
          ...(data.error_class !== undefined ? { error_class: text(data.error_class) } : {}),
          ...(data.correlation_id !== undefined ? { correlation_id: text(data.correlation_id) } : {}),
          ...(data.data_class ? { data_class: String(data.data_class) } : {}),
          ...(data.sources ? { sources: data.sources as ToolLine["sources"] } : {}),
          ...(data.calculation ? { calculation: data.calculation as ToolLine["calculation"] } : {}),
          ...(data.sandbox ? { sandbox: data.sandbox as ToolLine["sandbox"] } : {}),
        });
        return false;
      case "connection.required":
        this.update(conversationId, {
          connection: { serverId: String(data.server_id), server: String(data.server ?? "") },
        });
        return false;
      case "turn.finished":
        this.update(conversationId, { status: "complete" });
        return true;
      case "turn.failed":
        // The envelope's code and class with the correlation id of this request, and the
        // data class of the refused call (named with a refusal by class).
        this.update(conversationId, {
          status: "failed",
          error: storedFailure(text(data.code), text(data.class), text(data.correlation_id), text(data.data_class)),
        });
        return true;
      default:
        return false;
    }
  }

  /** A tool line changed: in the live answer, or in a stored answer (a confirmed write). */
  private patchTool(conversationId: string, toolId: string, patch: Partial<ToolLine>): void {
    const turn = this.turns.get(conversationId);
    if (turn?.tools.some((line) => line.id === toolId)) {
      this.update(conversationId, {
        tools: turn.tools.map((line) => (line.id === toolId ? { ...line, ...patch } : line)),
      });
      return;
    }
    this.queryClient.setQueryData<Conversation>(keys.conversation(conversationId), (old) =>
      old
        ? {
            ...old,
            messages: old.messages.map((message) => ({
              ...message,
              tools: message.tools?.map((line) =>
                line.id === toolId ? { ...line, ...patch, action_id: null } : line,
              ),
            })),
          }
        : old,
    );
  }

  /** A new step moves the conversation to the top of the list, in the panel to "Heute". */
  private touchInCache(conversationId: string): void {
    this.queryClient.setQueryData<ConversationList>(keys.conversations, (list) => {
      const found = list?.items.find((c) => c.id === conversationId);
      return found ? withConversation(list, { ...found, updated_at: new Date().toISOString() }) : list;
    });
  }

  private renameInCache(conversationId: string, title: string): void {
    this.queryClient.setQueryData<ConversationList>(keys.conversations, (list) =>
      list
        ? { items: list.items.map((c) => (c.id === conversationId ? { ...c, title } : c)) }
        : list,
    );
    this.queryClient.setQueryData<Conversation>(keys.conversation(conversationId), (old) =>
      old ? { ...old, title } : old,
    );
  }

  /** Once the server holds the result, show the stored messages instead of the live copy. */
  private async settle(conversationId: string): Promise<void> {
    const turn = this.turns.get(conversationId);
    if (!turn) return;
    if (!turn.stored && turn.status === "failed") {
      // Nothing stored: keep the note. A refused edit may have met a newer conversation.
      if (turn.editOf) await this.queryClient.invalidateQueries({ queryKey: keys.conversation(conversationId) });
      return;
    }
    if (turn.status === "stopped") {
      // The server stores the partial answer when it notices the closed connection.
      await new Promise((resolve) => setTimeout(resolve, 400));
    }
    await Promise.all([
      this.queryClient.invalidateQueries({ queryKey: keys.conversation(conversationId) }),
      this.queryClient.invalidateQueries({ queryKey: keys.conversations }),
      // Under debug of all own conversations the first answer draws the number.
      this.queryClient.invalidateQueries({ queryKey: keys.conversationDebug(conversationId) }),
    ]);
    if (!this.isRunning(conversationId)) this.set(undefined, conversationId);
  }
}

function text(value: unknown): string | null {
  return typeof value === "string" && value ? value : null;
}

const TurnContext = createContext<TurnStore | null>(null);

export function TurnProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const store = useMemo(() => new TurnStore(queryClient), [queryClient]);
  return <TurnContext.Provider value={store}>{children}</TurnContext.Provider>;
}

export function useTurns(): TurnStore {
  const store = useContext(TurnContext);
  if (!store) throw new Error("useTurns outside TurnProvider");
  return store;
}

export function useLiveTurn(conversationId: string | undefined): LiveTurn | undefined {
  const store = useTurns();
  return useSyncExternalStore(store.subscribe, () => store.get(conversationId));
}

export function useIsRunning(conversationId: string): boolean {
  const store = useTurns();
  return useSyncExternalStore(store.subscribe, () => store.isRunning(conversationId));
}
