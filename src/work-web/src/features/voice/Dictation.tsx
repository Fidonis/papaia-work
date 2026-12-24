// Dictation at the composer: the person records, the text is put into the field, and they check
// and send it themselves. The recording goes to work-bff only and is dropped once its text is
// there; the microphone is asked for when the button is pressed. The browser's own speech
// recognition is never used.

import { useEffect, useId, useRef, useState } from "react";

import { dictate } from "../../api/client";
import { Button } from "../../frame/controls";
import { useI18n, type MessageKey } from "../../i18n";
import { CLASS_EXCEEDED, ErrorText, failureOf, failureParts, type Failure } from "../../lib/errors";

// What browsers record in, the small ones first.
const TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
const BITS_PER_SECOND = 32_000;

type Phase = "idle" | "asking" | "recording" | "transcribing";
type Problem = { key: MessageKey; failure?: Failure };

interface Options {
  maxSeconds: number;
  conversationId?: string;
}

interface Session {
  abort: AbortController;
  discarded: boolean;
  stream?: MediaStream;
  recorder?: MediaRecorder;
  timer?: number;
}

function release(session: Session) {
  window.clearTimeout(session.timer);
  for (const track of session.stream?.getTracks() ?? []) track.stop();
}

function discardSession(session: Session) {
  session.discarded = true;
  session.abort.abort();
  if (session.recorder && session.recorder.state !== "inactive") session.recorder.stop();
  release(session);
}

function microphoneProblem(error: unknown): MessageKey {
  const name = error instanceof DOMException ? error.name : "";
  if (name === "NotAllowedError" || name === "SecurityError") return "voice.mic.denied";
  if (name === "NotFoundError") return "voice.mic.missing";
  return "voice.mic.failed";
}

export function useDictation(options: Options | undefined, onText: (text: string) => void) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [problem, setProblem] = useState<Problem | null>(null);
  const [inserted, setInserted] = useState(false);
  const running = useRef<Session | null>(null);

  // Leaving the page or the conversation stops the microphone and drops the recording.
  useEffect(
    () => () => {
      if (running.current) discardSession(running.current);
    },
    [],
  );

  const fail = (key: MessageKey, failure?: Failure) => {
    setPhase("idle");
    setProblem({ key, failure });
  };

  const transcribe = async (session: Session, recording: Blob) => {
    if (!recording.size) return fail("voice.dictate.empty");
    setPhase("transcribing");
    try {
      const text = await dictate(recording, options?.conversationId, session.abort.signal);
      if (session.discarded) return;
      if (!text) return fail("voice.dictate.empty");
      setPhase("idle");
      setInserted(true);
      onText(text);
    } catch (error) {
      if (session.discarded) return;
      const failure = failureOf(error);
      fail(failure.code === CLASS_EXCEEDED ? "voice.dictate.class" : "voice.dictate.failed", failure);
    }
  };

  const start = async () => {
    setProblem(null);
    setInserted(false);
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      return fail(window.isSecureContext === false ? "voice.mic.insecure" : "voice.mic.unsupported");
    }
    const session: Session = { abort: new AbortController(), discarded: false };
    running.current = session;
    setPhase("asking");
    try {
      session.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (error) {
      if (!session.discarded) fail(microphoneProblem(error));
      return;
    }
    // Discarded while the browser asked.
    if (session.discarded) return release(session);
    const type = TYPES.find((candidate) => MediaRecorder.isTypeSupported(candidate));
    const chunks: Blob[] = [];
    try {
      const recorder = new MediaRecorder(session.stream, {
        ...(type ? { mimeType: type } : {}),
        audioBitsPerSecond: BITS_PER_SECOND,
      });
      recorder.ondataavailable = (event) => {
        if (event.data.size) chunks.push(event.data);
      };
      recorder.onerror = () => {
        discardSession(session);
        fail("voice.mic.failed");
      };
      recorder.onstop = () => {
        release(session);
        if (session.discarded) return;
        const recorded = recorder.mimeType || type || "audio/webm";
        void transcribe(session, new Blob(chunks, { type: recorded }));
      };
      recorder.start();
      session.recorder = recorder;
    } catch {
      release(session);
      return fail("voice.mic.failed");
    }
    session.timer = window.setTimeout(finish, (options?.maxSeconds ?? 0) * 1000);
    setPhase("recording");
  };

  const finish = () => {
    const recorder = running.current?.recorder;
    if (recorder && recorder.state !== "inactive") recorder.stop();
  };

  const discard = () => {
    if (running.current) discardSession(running.current);
    setPhase("idle");
  };

  return { phase, problem, inserted, maxSeconds: options?.maxSeconds ?? 0, start, finish, discard };
}

export type Voice = ReturnType<typeof useDictation>;

/** The buttons in the composer's row. The first one stays the same element through all phases,
 * so the keyboard's focus stays on it. */
export function DictateButtons({ voice }: { voice: Voice }) {
  const { t } = useI18n();
  const main = useId();
  const { phase } = voice;
  const label =
    phase === "recording"
      ? t("voice.dictate.stop")
      : phase === "transcribing"
        ? t("voice.dictate.transcribing")
        : t("voice.dictate");
  return (
    <>
      <Button
        id={main}
        variant="ghost"
        size="sm"
        icon={phase === "recording" ? "square" : undefined}
        aria-busy={phase === "asking" || phase === "transcribing" || undefined}
        onClick={() => {
          if (phase === "idle") void voice.start();
          else if (phase === "recording") voice.finish();
        }}
      >
        {label}
      </Button>
      {phase === "idle" ? null : (
        <Button
          variant="ghost"
          size="sm"
          onClick={() => {
            voice.discard();
            document.getElementById(main)?.focus();
          }}
        >
          {t("voice.dictate.discard")}
        </Button>
      )}
    </>
  );
}

/** What dictation is doing, said to assistive technology as well, and what went wrong. */
export function DictationStatus({ voice }: { voice: Voice }) {
  const { t, locale } = useI18n();
  const { phase, problem, inserted } = voice;
  const status =
    phase === "asking"
      ? t("voice.dictate.asking")
      : phase === "recording"
        ? t("voice.dictate.recording", { seconds: String(voice.maxSeconds) })
        : phase === "transcribing"
          ? t("voice.dictate.transcribing")
          : inserted
            ? t("voice.dictate.done")
            : "";
  const failure = problem?.failure;
  // A halted platform says so itself; every other failure of the service gets the words of
  // dictation, with the reference support asks for.
  const halted = failure?.code === "PK-HALT-001";
  const reference = failure?.correlationId ? failureParts(failure, locale, t).at(-1) : null;
  return (
    <>
      <p className={status ? "file-hint" : "pk-sr-only"} role="status">
        {status}
      </p>
      {problem ? (
        <p className="file-hint" role="alert">
          {halted && failure ? (
            <ErrorText failure={failure} />
          ) : (
            <>
              {t(problem.key)}
              {reference ? <span className="error-ref"> {reference}</span> : null}
            </>
          )}
        </p>
      ) : null}
    </>
  );
}
