import { ApiError } from "@/api/client";
import type { MailMessage } from "@/api/types";
import { translate, type MessageKey } from "@/i18n";
import {
  initials,
  isExternal,
  linkify,
  mailErrorText,
  parseAddresses,
  parseMailDraft,
  quoteBody,
  replyRecipients,
  replySubject,
} from "@/features/mail/mailText";

const t = (key: MessageKey, params?: Record<string, string>) => translate("de", key, params);

function message(overrides: Partial<MailMessage> = {}): MailMessage {
  return {
    id: "1",
    subject: "Lieferverzug",
    sender: { name: "Bernd Brandt", email: "bernd.brandt@lieferant.example" },
    to: [
      { name: "Lena Vogt", email: "lena.vogt@muster.example" },
      { name: "", email: "einkauf@muster.example" },
    ],
    cc: [{ name: "", email: "lager@lieferant.example" }],
    reply_to: [],
    date: "2026-11-20T08:12:00Z",
    unread: false,
    flagged: false,
    answered: false,
    has_attachments: false,
    size: 100,
    preview: "",
    body: "Guten Tag,\n> alt\nGrüße",
    body_source: "text",
    truncated: false,
    too_large: false,
    attachments: [],
    ...overrides,
  };
}

describe("parseAddresses", () => {
  it("accepts lists with names and separators and reports the rest", () => {
    expect(parseAddresses("a@x.example, Bernd <B@Y.example>; a@x.example\n kein-mail ,")).toEqual({
      valid: ["a@x.example", "B@Y.example"],
      invalid: ["kein-mail"],
    });
  });
});

describe("replies", () => {
  it("does not stack prefixes", () => {
    expect(replySubject("Re: AW: Angebot", "AW:")).toBe("AW: Angebot");
    expect(replySubject("WG: Termin", "Re:")).toBe("Re: Termin");
    expect(replySubject("", "AW:")).toBe("AW:");
  });

  it("answers the sender, everyone else in Cc for reply all, never oneself", () => {
    const own = "lena.vogt@muster.example";
    expect(replyRecipients(message(), own, false)).toEqual({ to: ["bernd.brandt@lieferant.example"], cc: [] });
    expect(replyRecipients(message(), own, true)).toEqual({
      to: ["bernd.brandt@lieferant.example"],
      cc: ["einkauf@muster.example", "lager@lieferant.example"],
    });
    const replyTo = message({ reply_to: [{ name: "", email: "noreply-desk@lieferant.example" }] });
    expect(replyRecipients(replyTo, own, false).to).toEqual(["noreply-desk@lieferant.example"]);
    const sent = message({ sender: { name: "Lena", email: own } });
    expect(replyRecipients(sent, own, false).to).toEqual(["einkauf@muster.example"]);
  });

  it("quotes the answered mail", () => {
    const quoted = quoteBody(message(), t, "de");
    expect(quoted.split("\n").slice(1)).toEqual(["> Guten Tag,", ">> alt", "> Grüße"]);
    expect(quoted.split("\n")[0]).toContain("Bernd Brandt");
  });
});

describe("parseMailDraft", () => {
  it("takes known fields only and checks the addresses", () => {
    const draft = parseMailDraft(
      JSON.stringify({
        reply: true,
        to: ["Bernd <bernd.brandt@lieferant.example>", "kaputt"],
        cc: "einkauf@muster.example",
        subject: "AW: Lieferverzug\r\nBcc: x@example.org",
        body: "Guten Tag,\r\n\r\neinverstanden.\r\n",
        send: true,
      }),
    );
    expect(draft).toEqual({
      reply: true,
      to: ["bernd.brandt@lieferant.example"],
      cc: ["einkauf@muster.example"],
      subject: "AW: Lieferverzug Bcc: x@example.org",
      body: "Guten Tag,\n\neinverstanden.",
    });
  });

  it("refuses what is not a draft", () => {
    expect(parseMailDraft("not json")).toBeNull();
    expect(parseMailDraft("[1, 2]")).toBeNull();
    expect(parseMailDraft(JSON.stringify({ to: ["a@b.example"], body: "  " }))).toBeNull();
    expect(parseMailDraft(JSON.stringify({ body: "Hallo", reply: "yes" }))?.reply).toBe(false);
  });
});

describe("helpers", () => {
  it("flags recipients outside the account's domain", () => {
    expect(isExternal("x@lieferant.example", "lena@muster.example")).toBe(true);
    expect(isExternal("x@MUSTER.example", "lena@muster.example")).toBe(false);
  });

  it("shows initials", () => {
    expect(initials({ name: "Bernd Brandt", email: "" })).toBe("BB");
    expect(initials({ name: "", email: "info@lieferant.example" })).toBe("IL");
    expect(initials(null)).toBe("?");
  });

  it("links only http(s) addresses and leaves sentence punctuation outside", () => {
    expect(linkify("Siehe https://a.example/x?y=1. Und javascript:alert(1)")).toEqual([
      { kind: "text", text: "Siehe " },
      { kind: "link", text: "https://a.example/x?y=1" },
      { kind: "text", text: ". Und javascript:alert(1)" },
    ]);
  });

  it("translates mail errors and adds the server's words", () => {
    expect(mailErrorText(t, new ApiError(422, "auth_failed", "Invalid credentials"))).toBe(
      `${t("mail.error.auth_failed")} (Invalid credentials)`,
    );
    expect(mailErrorText(t, new ApiError(404, "not_found"))).toBe(t("error.not_found"));
    expect(mailErrorText(t, new ApiError(500, "weird"))).toBe(t("error.unknown"));
    expect(mailErrorText(t, new TypeError("fetch"))).toBe(t("error.network"));
  });
});
