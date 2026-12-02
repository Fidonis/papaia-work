// Failures as a person reads them (the kit's pattern 8): what happened with its consequence,
// what to do, and the reference ("Kennung") that support asks for. The texts are rebuilt from
// code and class with the kit's displayTextFor; texts received from a server are never shown.

import { classForCode, displayTextFor, isValidCorrelationId, type ErrorEnvelope } from "@papaia/kit";
import { useCallback } from "react";

import { ApiError, localEnvelope } from "../api/client";
import { useI18n, type Locale, type MessageKey } from "../i18n";

/**
 * A failure as the views keep it: the envelope code and class and, when the failure happened
 * on this page, the correlation id (failures stored with an answer have none).
 */
export interface Failure {
  code: string;
  errorClass?: string | null;
  correlationId?: string | null;
  /** The envelope as work-bff sent it, for a failed request. */
  envelope?: ErrorEnvelope;
}

/** The browser's own failure: the connection broke before work-bff answered. */
export const NETWORK = "network";

export function failureOf(error: unknown): Failure {
  if (error instanceof ApiError) {
    const { envelope } = error;
    return { code: envelope.code, errorClass: envelope.errorClass, correlationId: envelope.correlationId, envelope };
  }
  return { code: NETWORK };
}

/** A sign-in at a provider that did not complete: the envelope code and the correlation id of
 * the return, from the query of the page it returned to. */
export function redirectFailure(code: string, ref: string | null | undefined): Failure {
  return { code, correlationId: isValidCorrelationId(ref) ? ref : null };
}

/** A failure kept with a stored answer or tool line; without a code, the kit's generic one. */
export function storedFailure(
  code: string | null | undefined,
  errorClass?: string | null,
  correlationId?: string | null,
): Failure {
  return { code: code || "PK-INTERNAL-001", errorClass, correlationId };
}

/**
 * The parts of the message: part 1 (what happened and its consequence), part 2 (what to do)
 * and part 3 (the reference), the last only where the correlation id is known.
 */
export function failureParts(failure: Failure, locale: Locale, t: (key: MessageKey) => string): string[] {
  if (failure.code === NETWORK) return [t("error.network")];
  const text = displayTextOf(failure, locale);
  return failure.correlationId ? [...text.parts] : [text.part1, text.todo];
}

function displayTextOf(failure: Failure, locale: Locale) {
  const envelope = failure.envelope ?? {
    ...localEnvelope(failure.code, failure.correlationId ?? ""),
    // A well-formed code this browser does not know yet gets the texts of its class.
    errorClass: failure.errorClass || classForCode(failure.code),
  };
  return displayTextFor(envelope, { lang: locale });
}

/** The parts of pattern 8 one by one: what happened, its consequence and what to do. */
export interface FailureText {
  what: string;
  consequence: string | null;
  todo: string | null;
}

export function failureText(failure: Failure, locale: Locale, t: (key: MessageKey) => string): FailureText {
  if (failure.code === NETWORK) return { what: t("error.network"), consequence: null, todo: null };
  const text = displayTextOf(failure, locale);
  return { what: text.what, consequence: text.consequence, todo: text.todo };
}

/** The message of a failure in one line; the reference is set apart. */
export function ErrorText({ failure }: { failure: Failure }) {
  const { t, locale } = useI18n();
  const parts = failureParts(failure, locale, t);
  return (
    <span className="error-text">
      {parts.map((part, index) => (
        <span key={index} className={index === 2 ? "error-ref" : undefined}>
          {index > 0 ? " " : null}
          {part}
        </span>
      ))}
    </span>
  );
}

/** For views that keep a message as text: the parts of a caught error, joined. */
export function useErrorText(): (error: unknown) => string {
  const { t, locale } = useI18n();
  return useCallback((error: unknown) => failureParts(failureOf(error), locale, t).join(" "), [locale, t]);
}
