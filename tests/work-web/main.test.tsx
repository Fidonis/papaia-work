import { waitFor } from "@testing-library/react";

// The entry mounts into #work-root, which work-bff writes into the frame's main region with the
// kit's loading state; the first render replaces that state.
describe("main", () => {
  beforeEach(() => {
    vi.resetModules();
    // /api/v1/me never answers here: the front end shows its own loading state.
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => undefined)));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    document.body.innerHTML = "";
  });

  it("mounts into #work-root of the frame", async () => {
    document.documentElement.lang = "de";
    document.body.innerHTML =
      '<main id="pk-main"><div id="work-root"><p id="from-server">server</p></div></main><div id="root"></div>';
    await import("@/main");
    await waitFor(() => expect(document.getElementById("from-server")).toBeNull());
    const root = document.getElementById("work-root");
    expect(root?.querySelector('[data-pk-state="loading"]')).toHaveTextContent("Wird geladen …");
    expect(document.getElementById("root")?.childElementCount).toBe(0);
  });

  it("does nothing on a page without the mount point", async () => {
    document.body.innerHTML = '<main id="pk-main"><div class="pk-state-page"><p>x</p></div></main>';
    await import("@/main");
    expect(document.querySelector("main")?.innerHTML).toBe('<div class="pk-state-page"><p>x</p></div>');
  });
});
