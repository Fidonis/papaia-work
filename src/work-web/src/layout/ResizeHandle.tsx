// Panels whose width the person sets by dragging their edge (the navigation, the conversation
// beside a view). The width is remembered per panel on this device.

import { useCallback, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

const STEP = 16;
const BIG_STEP = 64;

function clamp(value: number, min: number, max: number): number {
  return Math.round(Math.min(max, Math.max(min, value)));
}

function rememberedWidth(key: string): number | null {
  try {
    const value = Number(localStorage.getItem(key));
    return Number.isFinite(value) && value > 0 ? value : null;
  } catch {
    return null; // storage blocked
  }
}

export interface StoredWidth {
  width: number;
  min: number;
  max: number;
  /** While dragging: changes the width without storing it. */
  resize: (width: number) => void;
  /** Stores the width the person ended with. */
  commit: () => void;
  reset: () => void;
}

export function useStoredWidth(key: string, fallback: number, min: number, max: number): StoredWidth {
  const [width, setWidth] = useState(() => clamp(rememberedWidth(key) ?? fallback, min, max));
  const latest = useRef(width);

  const store = useCallback(
    (value: number | null) => {
      try {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, String(value));
      } catch {
        // storage blocked: the width lasts for this page only
      }
    },
    [key],
  );

  const resize = useCallback(
    (value: number) => {
      latest.current = clamp(value, min, max);
      setWidth(latest.current);
    },
    [min, max],
  );
  const commit = useCallback(() => store(latest.current), [store]);
  const reset = useCallback(() => {
    latest.current = clamp(fallback, min, max);
    setWidth(latest.current);
    store(null);
  }, [fallback, min, max, store]);

  return { width, min, max, resize, commit, reset };
}

interface Props {
  /** The panel's edge the handle sits on; dragging away from the panel makes it wider. */
  edge: "left" | "right";
  size: StoredWidth;
  label: string;
  hint: string;
}

/** A vertical separator that resizes its panel: pointer, touch and arrow keys. */
export function ResizeHandle({ edge, size, label, hint }: Props) {
  const start = useRef<{ x: number; width: number } | null>(null);
  const grow = edge === "right" ? 1 : -1;

  const end = () => {
    if (!start.current) return;
    start.current = null;
    document.body.classList.remove("resizing");
    size.commit();
  };

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    start.current = { x: event.clientX, width: size.width };
    document.body.classList.add("resizing");
  };

  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    if (!start.current) return;
    size.resize(start.current.width + grow * (event.clientX - start.current.x));
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = event.shiftKey ? BIG_STEP : STEP;
    let next: number | null = null;
    if (event.key === "ArrowRight") next = size.width + grow * step;
    else if (event.key === "ArrowLeft") next = size.width - grow * step;
    else if (event.key === "Home") next = size.min;
    else if (event.key === "End") next = size.max;
    if (next === null) return;
    event.preventDefault();
    size.resize(next);
    size.commit();
  };

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuemin={size.min}
      aria-valuemax={size.max}
      aria-valuenow={size.width}
      tabIndex={0}
      title={hint}
      className={`resize-handle ${edge}`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={end}
      onPointerCancel={end}
      onLostPointerCapture={end}
      onKeyDown={onKeyDown}
      onDoubleClick={size.reset}
    />
  );
}
