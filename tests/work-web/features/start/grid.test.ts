import {
  bottom,
  collides,
  compact,
  firstFree,
  isValid,
  moveTo,
  newId,
  readingOrder,
  resizeTo,
  type Placed,
} from "@/features/start/grid";

const place = (id: string, x: number, y: number, w: number, h: number): Placed => ({ id, x, y, w, h });

function at(items: Placed[], id: string): [number, number, number, number] {
  const item = items.find((i) => i.id === id);
  if (!item) throw new Error(id);
  return [item.x, item.y, item.w, item.h];
}

// a a a a b b b b . . . .
// a a a a b b b b . . . .
// c c c c c c c c . . . .
const layout = [place("a", 0, 0, 4, 2), place("b", 4, 0, 4, 2), place("c", 0, 2, 8, 1)];

describe("grid", () => {
  it("detects overlaps, not neighbours", () => {
    expect(collides(place("x", 0, 0, 2, 2), place("y", 1, 1, 2, 2))).toBe(true);
    expect(collides(place("x", 0, 0, 2, 2), place("y", 2, 0, 2, 2))).toBe(false);
    expect(collides(place("x", 0, 0, 2, 2), place("y", 0, 2, 2, 2))).toBe(false);
  });

  it("moves into a free place without touching the others", () => {
    const moved = moveTo(layout, "b", 8, 0);
    expect(at(moved, "b")).toEqual([8, 0, 4, 2]);
    expect(at(moved, "a")).toEqual([0, 0, 4, 2]);
    expect(at(moved, "c")).toEqual([0, 2, 8, 1]);
    expect(isValid(moved)).toBe(true);
  });

  it("pushes the widgets it lands on down, in reading order", () => {
    const moved = moveTo(layout, "c", 2, 0);
    expect(at(moved, "c")).toEqual([2, 0, 8, 1]);
    expect(at(moved, "a")).toEqual([0, 1, 4, 2]);
    expect(at(moved, "b")).toEqual([4, 1, 4, 2]);
    expect(isValid(moved)).toBe(true);
  });

  it("cascades a push through a column", () => {
    const column = [place("a", 0, 0, 4, 2), place("b", 0, 2, 4, 2), place("c", 0, 4, 4, 2), place("d", 4, 0, 4, 2)];
    const moved = moveTo(column, "d", 0, 0);
    expect(at(moved, "d")).toEqual([0, 0, 4, 2]);
    expect(at(moved, "a")).toEqual([0, 2, 4, 2]);
    expect(at(moved, "b")).toEqual([0, 4, 4, 2]);
    expect(at(moved, "c")).toEqual([0, 6, 4, 2]);
  });

  it("keeps a widget on the grid and at most right below the others", () => {
    const moved = moveTo(layout, "b", 11, 40);
    expect(at(moved, "b")).toEqual([8, 3, 4, 2]);
    expect(moveTo(layout, "a", -3, -2)).toEqual(layout);
  });

  it("keeps gaps where the person leaves them", () => {
    const moved = moveTo(layout, "c", 0, 3);
    expect(at(moved, "c")).toEqual([0, 2, 8, 1]); // below the lowest other widget at most
    const gap = moveTo([place("a", 0, 0, 4, 2), place("b", 4, 0, 4, 2)], "b", 4, 2);
    expect(at(gap, "b")).toEqual([4, 2, 4, 2]);
  });

  it("resizes within the grid and the smallest size, pushing others down", () => {
    const wider = resizeTo(layout, "a", 6, 2);
    expect(at(wider, "a")).toEqual([0, 0, 6, 2]);
    expect(at(wider, "b")).toEqual([4, 2, 4, 2]);
    expect(at(wider, "c")).toEqual([0, 4, 8, 1]);
    expect(at(resizeTo(layout, "b", 30, 1), "b")).toEqual([4, 0, 8, 1]);
    expect(at(resizeTo(layout, "a", 1, 1, { w: 3, h: 2 }), "a")).toEqual([0, 0, 3, 2]);
    expect(at(resizeTo(layout, "a", 4, 40), "a")).toEqual([0, 0, 4, 16]);
  });

  it("finds the first free place", () => {
    expect(firstFree(layout, { w: 4, h: 3 })).toEqual({ x: 8, y: 0 });
    expect(firstFree(layout, { w: 6, h: 2 })).toEqual({ x: 0, y: 3 });
    expect(firstFree([], { w: 4, h: 4 })).toEqual({ x: 0, y: 0 });
  });

  it("closes gaps upwards", () => {
    const gappy = [place("a", 0, 3, 4, 2), place("b", 4, 1, 4, 2), place("c", 0, 8, 8, 1)];
    const closed = compact(gappy);
    expect(at(closed, "a")).toEqual([0, 0, 4, 2]);
    expect(at(closed, "b")).toEqual([4, 0, 4, 2]);
    expect(at(closed, "c")).toEqual([0, 2, 8, 1]);
    expect(closed.map((i) => i.id)).toEqual(["a", "b", "c"]);
  });

  it("orders, measures and validates", () => {
    expect(readingOrder([place("b", 4, 0, 1, 1), place("c", 0, 1, 1, 1), place("a", 0, 0, 1, 1)]).map((i) => i.id)).toEqual([
      "a",
      "b",
      "c",
    ]);
    expect(bottom(layout)).toBe(3);
    expect(isValid([place("a", 0, 0, 4, 2), place("b", 2, 1, 4, 2)])).toBe(false);
    expect(isValid([place("a", 10, 0, 4, 2)])).toBe(false);
    expect(newId(layout)).toMatch(/^w-[a-z0-9]+$/);
  });
});
