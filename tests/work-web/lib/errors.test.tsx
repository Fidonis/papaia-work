import { parseEnvelope } from "@papaia/kit";
import { render, screen } from "@testing-library/react";

import { ApiError } from "@/api/client";
import { I18nProvider, translate, type MessageKey } from "@/i18n";
import { CLASS_EXCEEDED, ErrorText, NETWORK, failureOf, failureParts, redirectFailure, storedFailure } from "@/lib/errors";

const CID = "work-test-0001";
const de = (key: MessageKey) => translate("de", key);
const en = (key: MessageKey) => translate("en", key);

function received(overrides: Record<string, unknown> = {}): ApiError {
  const envelope = parseEnvelope({
    type: "https://schemas.papaia.dev/errors/upstream_unavailable",
    title: "Dienst nicht erreichbar",
    status: 502,
    code: "WORK-CHAT-003",
    class: "upstream_unavailable",
    // Not the catalogue's text: the browser must not show it.
    message: "Diese Zeile kommt vom Server.",
    hint: "Auch diese Zeile kommt vom Server.",
    correlation_id: CID,
    retryable: true,
    ...overrides,
  });
  return new ApiError(envelope.status, envelope);
}

describe("failureParts", () => {
  it("rebuilds the three parts from code and class, never from the received texts", () => {
    const parts = failureParts(failureOf(received()), "de", de);
    expect(parts).toEqual([
      "Das gewählte Modell hat keine Antwort geliefert.",
      "Versuchen Sie es mit einem anderen Modell erneut.",
      `Kennung: ${CID}`,
    ]);
    expect(parts.join(" ")).not.toContain("vom Server");
  });

  it("follows the person's language", () => {
    expect(failureParts(storedFailure("WORK-MCP-004", "invalid_input", CID), "en", en)).toEqual([
      "The function could not carry out the request.",
      "Rephrase your request in the conversation.",
      `Reference: ${CID}`,
    ]);
  });

  it("leaves out the reference where no correlation id is known", () => {
    expect(failureParts(storedFailure("WORK-MCP-004", "invalid_input"), "de", de)).toEqual([
      "Die Funktion konnte die Anfrage nicht ausführen.",
      "Formulieren Sie Ihre Anfrage im Gespräch anders.",
    ]);
    expect(failureParts(redirectFailure("WORK-AUTH-002", "not valid!"), "de", de)).toHaveLength(2);
  });

  it("gives a well-formed unknown code the texts of its class", () => {
    const unknown = failureParts(storedFailure("WORK-CHAT-099", "conflict", CID), "de", de);
    const kit = failureParts(storedFailure("PK-CONFLICT-001", "conflict", CID), "de", de);
    expect(unknown).toEqual(kit);
    // Without a code, the kit's generic text.
    expect(failureParts(storedFailure(null), "de", de)[0]).toBe("Etwas ist unerwartet schiefgegangen.");
  });

  it("keeps the browser's own text for a broken connection", () => {
    expect(failureParts(failureOf(new TypeError("Failed to fetch")), "de", de)).toEqual([de("error.network")]);
    expect(failureParts({ code: NETWORK }, "en", en)).toEqual([en("error.network")]);
  });

  it("reads a sign-in that did not complete from the redirect", () => {
    expect(failureParts(redirectFailure("WORK-AUTH-002", CID), "de", de)).toEqual([
      "Die Anmeldung wurde nicht abgeschlossen. Es wurde nichts geändert.",
      "Starten Sie die Anmeldung erneut.",
      `Kennung: ${CID}`,
    ]);
  });
});

describe("ErrorText", () => {
  it("shows the reference as part 3", () => {
    render(
      <I18nProvider locale="de">
        <ErrorText failure={failureOf(received())} />
      </I18nProvider>,
    );
    expect(screen.getByText(`Kennung: ${CID}`)).toHaveClass("error-ref");
    expect(screen.queryByText(/vom Server/)).not.toBeInTheDocument();
  });
});

describe("a refusal by data class", () => {
  const tDe = (key: MessageKey, params?: Record<string, string>) => translate("de", key, params);
  const tEn = (key: MessageKey, params?: Record<string, string>) => translate("en", key, params);

  it("names the class of the request after part 1", () => {
    const plain = failureParts(storedFailure(CLASS_EXCEEDED, "class_exceeded", CID), "de", tDe);
    const named = failureParts(
      storedFailure(CLASS_EXCEEDED, "class_exceeded", CID, "professional_secret"),
      "de",
      tDe,
    );
    expect(named).toEqual([plain[0], "Datenklasse der Anfrage: Berufsgeheimnis (§ 203 StGB).", ...plain.slice(1)]);
    expect(
      failureParts(storedFailure(CLASS_EXCEEDED, "class_exceeded", null, "special"), "en", tEn)[1],
    ).toBe("Data class of the request: Special categories (GDPR Art. 9).");
  });

  it("names a class only for a refusal by class and only from the scale", () => {
    const other = storedFailure("WORK-CHAT-003", "upstream_unavailable", CID, "personal");
    expect(failureParts(other, "de", tDe)).toHaveLength(3);
    const odd = storedFailure(CLASS_EXCEEDED, "class_exceeded", CID, "Personal");
    expect(failureParts(odd, "de", tDe)).toHaveLength(3);
  });

  it("names the class of a refused request of the page", () => {
    const refused = received({
      type: "https://schemas.papaia.dev/errors/class_exceeded",
      status: 403,
      code: CLASS_EXCEEDED,
      class: "class_exceeded",
      retryable: false,
    });
    expect(failureParts(failureOf(refused, "employee"), "de", tDe)[1]).toBe(
      "Datenklasse der Anfrage: Beschäftigtendaten.",
    );
  });

  it("keeps the reference last", () => {
    render(
      <I18nProvider locale="de">
        <ErrorText failure={storedFailure(CLASS_EXCEEDED, "class_exceeded", CID, "internal")} />
      </I18nProvider>,
    );
    expect(screen.getByText("Datenklasse der Anfrage: Intern.")).not.toHaveClass("error-ref");
    expect(screen.getByText(`Kennung: ${CID}`)).toHaveClass("error-ref");
  });
});
