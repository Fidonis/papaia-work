// The grid of the start page: pure functions on places, shared by pointer, keyboard and tests.
//
// Widgets sit on a grid of COLUMNS columns and rows of one height. A place is free: gaps stay
// where the person leaves them. When a widget is moved or resized onto others, it keeps the
// place it was given and the others move down just far enough, in reading order.

export const COLUMNS = 12;
export const MAX_HEIGHT = 16;
export const MAX_WIDGETS = 24;

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Placed extends Rect {
  id: string;
}

export interface Size {
  w: number;
  h: number;
}

export function collides(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

/** Top to bottom, left to right: the order of the stacked layout and of the tab stops. */
export function readingOrder<T extends Placed>(items: readonly T[]): T[] {
  return [...items].sort((a, b) => a.y - b.y || a.x - b.x);
}

/** The first row below every widget. */
export function bottom(items: readonly Rect[]): number {
  return items.reduce((max, item) => Math.max(max, item.y + item.h), 0);
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

/**
 * Keeps `fixedId` where it is and moves every widget that now overlaps another one down, below
 * the widget it hits. Returns the widgets in their original order.
 */
export function settle<T extends Placed>(items: readonly T[], fixedId: string): T[] {
  const fixed = items.find((item) => item.id === fixedId);
  if (!fixed) return [...items];
  const placed: T[] = [fixed];
  for (const item of readingOrder(items.filter((i) => i.id !== fixedId))) {
    let y = item.y;
    for (;;) {
      const hit = placed.find((p) => collides({ ...item, y }, p));
      if (!hit) break;
      y = hit.y + hit.h;
    }
    placed.push(y === item.y ? item : { ...item, y });
  }
  const byId = new Map(placed.map((p) => [p.id, p]));
  return items.map((item) => byId.get(item.id) ?? item);
}

/** Moves a widget to a cell; it may go at most directly below the lowest other widget. */
export function moveTo<T extends Placed>(items: readonly T[], id: string, x: number, y: number): T[] {
  const item = items.find((i) => i.id === id);
  if (!item) return [...items];
  const others = items.filter((i) => i.id !== id);
  const target = {
    ...item,
    x: clamp(Math.round(x), 0, COLUMNS - item.w),
    y: clamp(Math.round(y), 0, bottom(others)),
  };
  if (target.x === item.x && target.y === item.y) return [...items];
  return settle(
    items.map((i) => (i.id === id ? target : i)),
    id,
  );
}

/** Resizes a widget from its top left corner, within the grid and its kind's smallest size. */
export function resizeTo<T extends Placed>(
  items: readonly T[],
  id: string,
  w: number,
  h: number,
  min: Size = { w: 1, h: 1 },
): T[] {
  const item = items.find((i) => i.id === id);
  if (!item) return [...items];
  const target = {
    ...item,
    w: clamp(Math.round(w), Math.min(min.w, COLUMNS - item.x), COLUMNS - item.x),
    h: clamp(Math.round(h), min.h, MAX_HEIGHT),
  };
  if (target.w === item.w && target.h === item.h) return [...items];
  return settle(
    items.map((i) => (i.id === id ? target : i)),
    id,
  );
}

/** The first free place for a new widget: the highest row, then the leftmost column. */
export function firstFree(items: readonly Rect[], size: Size): { x: number; y: number } {
  const w = Math.min(size.w, COLUMNS);
  const last = bottom(items);
  for (let y = 0; y <= last; y++) {
    for (let x = 0; x + w <= COLUMNS; x++) {
      const rect = { x, y, w, h: size.h };
      if (!items.some((item) => collides(rect, item))) return { x, y };
    }
  }
  return { x: 0, y: last };
}

/** Closes the gaps: every widget moves up as far as it can, in reading order. */
export function compact<T extends Placed>(items: readonly T[]): T[] {
  const placed: T[] = [];
  for (const item of readingOrder(items)) {
    let y = item.y;
    while (y > 0 && !placed.some((p) => collides({ ...item, y: y - 1 }, p))) y--;
    placed.push(y === item.y ? item : { ...item, y });
  }
  const byId = new Map(placed.map((p) => [p.id, p]));
  return items.map((item) => byId.get(item.id) ?? item);
}

/** True when no two widgets overlap and all stay on the grid. */
export function isValid(items: readonly Placed[]): boolean {
  return items.every(
    (item, i) =>
      item.x >= 0 &&
      item.y >= 0 &&
      item.w >= 1 &&
      item.h >= 1 &&
      item.x + item.w <= COLUMNS &&
      item.h <= MAX_HEIGHT &&
      items.slice(i + 1).every((other) => !collides(item, other)),
  );
}

/** A new widget id, unique on the page. */
export function newId(items: readonly Placed[]): string {
  const taken = new Set(items.map((i) => i.id));
  for (;;) {
    const id = `w-${Math.random().toString(36).slice(2, 10)}`;
    if (!taken.has(id)) return id;
  }
}
