import "@testing-library/jest-dom/vitest";

// jsdom has no layout: everything that is observed counts as completely in view. A test of the
// opposite puts its own in place (features/debug/Debug.test.tsx).
class InView implements Partial<IntersectionObserver> {
  constructor(private readonly tell: IntersectionObserverCallback) {}
  observe(target: Element): void {
    const entry = { target, isIntersecting: true, intersectionRatio: 1 } as unknown as IntersectionObserverEntry;
    this.tell([entry], this as unknown as IntersectionObserver);
  }
  disconnect(): void {}
}

if (typeof IntersectionObserver === "undefined") {
  Object.assign(globalThis, { IntersectionObserver: InView });
}
