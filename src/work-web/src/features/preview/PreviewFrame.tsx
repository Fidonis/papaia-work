// A page a model wrote, shown in a frame that has no origin, runs no script of it and reaches
// nothing on the network (docs/adr/0002-html-preview.md). The frame's document is work-bff's;
// the page goes to it as a message once it says that it is there.

import { useLayoutEffect, useRef } from "react";

export const FRAME_ADDRESS = "/api/v1/preview/frame";

export function PreviewFrame({ html, title }: { html: string; title: string }) {
  const frame = useRef<HTMLIFrameElement>(null);
  // Before the frame's document can arrive and speak.
  useLayoutEffect(() => {
    const onMessage = (event: MessageEvent<unknown>) => {
      const target = frame.current?.contentWindow;
      const data = event.data as { type?: unknown } | null;
      if (!target || event.source !== target || data?.type !== "papaia-preview-ready") return;
      // The frame has no origin to name. What goes is the model's own page.
      target.postMessage({ html }, "*");
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [html]);
  // Scripts run for the frame's own one alone, which its policy names; never "allow-same-origin".
  // Lazy: a narrow screen keeps the panel closed, and a frame loaded unseen may stay unpainted.
  return (
    <iframe ref={frame} className="preview-frame" title={title} sandbox="allow-scripts" loading="lazy" src={FRAME_ADDRESS} />
  );
}
