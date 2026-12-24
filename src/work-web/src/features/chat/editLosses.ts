// What sending an edited message removes: every message after it. The person is told before
// when that is more than one answer, or a write that ran or may have run; a write stays done at
// its server whatever happens to the conversation.

import type { Message, ToolLine } from "../../api/types";

/** A write the platform halt refused never reached its server. */
const HALTED = "PK-HALT-001";

export interface EditLosses {
  /** The answers that go: one for the edited message and one for each later message. */
  answers: number;
  /** Writes that ran. */
  ran: ToolLine[];
  /** Writes that may have run: they failed or were stopped on the way. */
  mayHaveRun: ToolLine[];
  /** Names of the files of later messages; they are deleted with them. */
  files: string[];
}

function mayHaveRun(line: ToolLine): boolean {
  if (line.status === "failed" || line.status === "stopped") return line.error !== HALTED;
  if (line.status === "confirmed" || line.status === "running") return true;
  // A confirmed write stopped while it ran keeps "pending", with nothing left to decide.
  return line.status === "pending" && !line.action_id;
}

export function editLosses(messages: Message[], messageId: string): EditLosses {
  const at = messages.findIndex((m) => m.id === messageId);
  const later = at < 0 ? [] : messages.slice(at + 1);
  const writes = later.flatMap((m) => m.tools ?? []).filter((line) => line.access === "write");
  return {
    // Counted by the person's messages: an answer with a decided write has two parts.
    answers: 1 + later.filter((m) => m.role === "user").length,
    ran: writes.filter((line) => line.status === "done"),
    mayHaveRun: writes.filter(mayHaveRun),
    files: later.flatMap((m) => m.files ?? []).map((file) => file.name),
  };
}

/** Whether the person is asked before the message is sent. */
export function needsNotice({ answers, ran, mayHaveRun }: EditLosses): boolean {
  return answers > 1 || ran.length > 0 || mayHaveRun.length > 0;
}
