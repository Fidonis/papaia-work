// The HTML pages in the answers of a conversation: closed fenced blocks of the language html.

const OPENING = /^ {0,3}(`{3,}|~{3,})[ \t]*([^\s`]*)/;

/** The contents of the closed html blocks of a Markdown text, in their order. */
export function htmlBlocks(markdown: string): string[] {
  const found: string[] = [];
  let fence: { mark: string; html: boolean; lines: string[] } | null = null;
  for (const line of markdown.split(/\r?\n/)) {
    if (!fence) {
      const opening = OPENING.exec(line);
      if (opening) {
        const language = (opening[2] ?? "").toLowerCase();
        fence = { mark: opening[1] ?? "", html: language === "html" || language === "htm", lines: [] };
      }
      continue;
    }
    const closing = line.trim();
    if (closing.startsWith(fence.mark) && closing === closing.charAt(0).repeat(closing.length)) {
      if (fence.html) found.push(fence.lines.join("\n"));
      fence = null;
    } else {
      fence.lines.push(line);
    }
  }
  return found;
}

/** A whole page, not a snippet that explains something. */
export function isPage(html: string): boolean {
  return /<(!doctype\s+html|html[\s/>]|head[\s/>]|body[\s/>])/i.test(html);
}

export interface Page {
  /** The answer it stands in. */
  messageId: string;
  html: string;
}

/** The newest whole page of the answers; null without one. */
export function latestPage(messages: readonly { id: string; role: string; content: string }[]): Page | null {
  for (let at = messages.length - 1; at >= 0; at -= 1) {
    const message = messages[at];
    if (message?.role !== "assistant") continue;
    const html = htmlBlocks(message.content).filter(isPage).at(-1);
    if (html !== undefined) return { messageId: message.id, html };
  }
  return null;
}
