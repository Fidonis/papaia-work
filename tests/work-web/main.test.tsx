import { act, waitFor } from "@testing-library/react";

import { mountWork, type Mounted } from "@/mount";

// The entry mounts into #work-root, which work-bff writes into the frame's main region with the
// kit's loading state; the first render replaces that state. Every test unmounts what it
// mounted, and each mount has a query cache of its own, so no test sees another's tree.
describe("mountWork", () => {
  let mounted: Mounted | null = null;

  beforeEach(() => {
    // /api/v1/me never answers here: the front end shows its own loading state.
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => undefined)));
  });

  afterEach(() => {
    act(() => mounted?.unmount());
    mounted = null;
    vi.unstubAllGlobals();
    document.body.innerHTML = "";
  });

  it("mounts into #work-root of the frame", async () => {
    document.documentElement.lang = "de";
    document.body.innerHTML =
      '<main id="pk-main"><div id="work-root"><p id="from-server">server</p></div></main><div id="root"></div>';
    act(() => {
      mounted = mountWork();
    });
    await waitFor(() => expect(document.getElementById("from-server")).toBeNull());
    const root = document.getElementById("work-root");
    await waitFor(() => expect(root?.querySelector('[data-pk-state="loading"]')).not.toBeNull());
    expect(document.getElementById("root")?.childElementCount).toBe(0);
  });

  it("takes its tree away again on unmount", async () => {
    document.body.innerHTML = '<main id="pk-main"><div id="work-root"></div></main>';
    act(() => {
      mounted = mountWork();
    });
    await waitFor(() => expect(document.getElementById("work-root")?.childElementCount).toBeGreaterThan(0));
    act(() => mounted?.unmount());
    mounted = null;
    expect(document.getElementById("work-root")?.childElementCount).toBe(0);
  });

  it("renders its sections of the specimen page before the page has loaded", () => {
    document.documentElement.lang = "de";
    document.body.innerHTML = `<main id="pk-main">
      <div data-pk-specimen="menu-open"><p id="from-kit">kit</p></div>
      <div data-pk-specimen="dialog-destructive"><p>kit</p></div>
      <div id="work-specimen" hidden></div></main>`;
    act(() => {
      mounted = mountWork();
    });
    // No waiting: the kit's browser check reads the page once it has loaded.
    expect(document.getElementById("from-kit")).toBeNull();
    expect(document.querySelector('[data-pk-specimen="menu-open"] details.pk-menu[open]')).not.toBeNull();
    expect(document.querySelector('[data-pk-specimen="dialog-destructive"] dialog.pk-dialog[open]')).not.toBeNull();
    expect(document.getElementById("work-specimen")?.childElementCount).toBe(0);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("does nothing on a page without the mount point", () => {
    document.body.innerHTML = '<main id="pk-main"><div class="pk-state-page"><p>x</p></div></main>';
    act(() => {
      mounted = mountWork();
    });
    expect(mounted).toBeNull();
    expect(document.querySelector("main")?.innerHTML).toBe('<div class="pk-state-page"><p>x</p></div>');
  });
});

describe("main", () => {
  afterEach(() => {
    vi.doUnmock("@/mount");
    vi.resetModules();
  });

  it("mounts the front end once", async () => {
    const mount = vi.fn(() => null);
    vi.doMock("@/mount", () => ({ mountWork: mount }));
    await import("@/main");
    expect(mount).toHaveBeenCalledTimes(1);
  });
});
