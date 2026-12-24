// Reading an answer aloud: work-bff makes the audio of one part of the answer at a time, from the
// stored answer. Start, pause and resume are one button, which keeps the keyboard's focus; stop
// is a second one. One answer is read at a time, and nothing is kept.

import { useEffect, useId, useRef, useState } from "react";

import { speechPart, type SpeechPart } from "../../api/client";
import { Button } from "../../frame/controls";
import { useI18n, type MessageKey } from "../../i18n";
import { CLASS_EXCEEDED, ErrorText, failureOf, failureParts, type Failure } from "../../lib/errors";

type Phase = "idle" | "loading" | "playing" | "paused";
type Problem = { key: MessageKey; failure?: Failure };

interface Session {
  abort: AbortController;
  stopped: boolean;
  audio: HTMLAudioElement;
  url?: string;
  /** The part after the one playing, asked for in advance. */
  next?: Promise<SpeechPart>;
}

// Stops the answer being read, so that only one is read.
let stopOther: (() => void) | null = null;

/** A WAV file of one silent sample: played in the click, it lets a browser that allows sound
 * only from a click (Safari) play the answer once it has arrived. */
function silence(): Blob {
  const bytes = new Uint8Array(46);
  const view = new DataView(bytes.buffer);
  const text = (at: number, value: string) => bytes.set(new TextEncoder().encode(value), at);
  text(0, "RIFF");
  view.setUint32(4, 38, true);
  text(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, 8000, true);
  view.setUint32(28, 16000, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, "data");
  view.setUint32(40, 2, true);
  return new Blob([bytes], { type: "audio/wav" });
}

function forget(session: Session) {
  if (session.url) URL.revokeObjectURL(session.url);
  session.url = undefined;
}

function source(session: Session, audio: Blob) {
  forget(session);
  session.url = URL.createObjectURL(audio);
  session.audio.src = session.url;
}

function end(session: Session) {
  session.stopped = true;
  session.abort.abort();
  session.audio.onended = null;
  session.audio.onerror = null;
  session.audio.pause();
  forget(session);
}

export function ReadAloud({ conversationId, messageId }: { conversationId: string; messageId: string }) {
  const { t, locale } = useI18n();
  const [phase, setPhase] = useState<Phase>("idle");
  const [problem, setProblem] = useState<Problem | null>(null);
  // Sound has started once: from then on the status is not repeated for every part.
  const [started, setStarted] = useState(false);
  const running = useRef<Session | null>(null);
  const main = useId();

  const stop = useRef(() => {
    if (running.current) end(running.current);
    running.current = null;
    setPhase("idle");
    setStarted(false);
  }).current;

  // Leaving the conversation stops the audio.
  useEffect(
    () => () => {
      if (running.current) end(running.current);
    },
    [],
  );

  const fail = (session: Session, error?: unknown) => {
    if (session.stopped) return;
    stop();
    const failure = error === undefined ? undefined : failureOf(error);
    setProblem({ key: failure?.code === CLASS_EXCEEDED ? "voice.read.class" : "voice.read.failed", failure });
  };

  const resume = async (session: Session) => {
    try {
      await session.audio.play();
      if (session.stopped) return;
      setStarted(true);
      setPhase("playing");
    } catch (error) {
      // The browser wants a click for it: the button says "resume". Anything else, such as
      // audio it cannot play, is a failure.
      if (!(error instanceof DOMException && error.name === "NotAllowedError")) fail(session);
      else if (!session.stopped) setPhase("paused");
    }
  };

  const read = async (session: Session, part: number) => {
    setPhase("loading");
    const ask = () => speechPart(conversationId, messageId, part, locale, session.abort.signal);
    try {
      const found = await (session.next ?? ask());
      if (session.stopped) return;
      session.next = undefined;
      if (!found.audio) {
        stop();
        return setProblem({ key: "voice.read.nothing" });
      }
      source(session, found.audio);
      const more = part + 1 < found.parts;
      session.audio.onended = () => (more ? void read(session, part + 1) : stop());
      session.audio.onerror = () => fail(session);
      if (more) {
        session.next = speechPart(conversationId, messageId, part + 1, locale, session.abort.signal);
        // It is awaited when its turn comes; until then a failure is not unhandled.
        session.next.catch(() => undefined);
      }
      await resume(session);
    } catch (error) {
      fail(session, error);
    }
  };

  const start = () => {
    stopOther?.();
    stopOther = stop;
    setProblem(null);
    const session: Session = { abort: new AbortController(), stopped: false, audio: new Audio() };
    running.current = session;
    source(session, silence());
    void Promise.resolve(session.audio.play()).catch(() => undefined);
    void read(session, 0);
  };

  const toggle = () => {
    const session = running.current;
    if (!session) return start();
    if (phase === "playing") {
      session.audio.pause();
      setPhase("paused");
    } else if (phase === "paused") {
      void resume(session);
    }
  };

  const label = {
    idle: t("voice.read"),
    loading: t("voice.read.loading"),
    playing: t("voice.read.pause"),
    paused: t("voice.read.resume"),
  }[phase];
  const status =
    phase === "paused"
      ? t("voice.read.paused")
      : phase === "playing" || started
        ? t("voice.read.playing")
        : phase === "loading"
          ? t("voice.read.loading")
          : "";
  const failure = problem?.failure;
  const halted = failure?.code === "PK-HALT-001";
  const reference = failure?.correlationId ? failureParts(failure, locale, t).at(-1) : null;
  return (
    <>
      <Button id={main} variant="ghost" size="sm" aria-busy={phase === "loading" || undefined} onClick={toggle}>
        {label}
      </Button>
      {phase === "idle" ? null : (
        <Button
          variant="ghost"
          size="sm"
          icon="square"
          onClick={() => {
            stop();
            document.getElementById(main)?.focus();
          }}
        >
          {t("voice.read.stop")}
        </Button>
      )}
      <span className="pk-sr-only" role="status">
        {status}
      </span>
      {problem ? (
        <span className="file-hint" role="alert">
          {halted && failure ? (
            <ErrorText failure={failure} />
          ) : (
            <>
              {t(problem.key)}
              {reference ? <span className="error-ref"> {reference}</span> : null}
            </>
          )}
        </span>
      ) : null}
    </>
  );
}
