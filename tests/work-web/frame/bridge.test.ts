import { fillHref, findPage, shellState, takenOver } from "@/frame/bridge";

import { FRAME } from "./fixture";

describe("findPage", () => {
  it("matches a path as work-bff does: one segment per parameter, nothing more", () => {
    expect(findPage(FRAME.pages, "/")?.page.path).toBe("/");
    expect(findPage(FRAME.pages, "/c/k3w9")).toEqual({ page: FRAME.pages[2], params: { id: "k3w9" } });
    expect(findPage(FRAME.pages, "/mail/a/INBOX%2FSent")?.params).toEqual({ account: "a", folder: "INBOX%2FSent" });
    expect(findPage(FRAME.pages, "/c/k3w9/other")).toBeNull();
    expect(findPage(FRAME.pages, "/c/")).toBeNull();
    expect(findPage(FRAME.pages, "/nowhere")).toBeNull();
  });

  it("fills the parameters into a link of the route table", () => {
    expect(fillHref("/c/{id}/rename", { id: "k3w9" })).toBe("/c/k3w9/rename");
  });
});

describe("shellState", () => {
  it("gives title, navigation row and panel row of a page", () => {
    expect(shellState(FRAME, "/analyses/7")).toEqual({ title: "Analyse", navCurrent: "/analyses", panelCurrent: null });
    expect(shellState(FRAME, "/c/k3w9")).toEqual({ title: "Gespräch", navCurrent: "/c/k3w9", panelCurrent: "/c/k3w9" });
    expect(shellState(FRAME, "/c/k3w9/rename").panelCurrent).toBe("/c/k3w9");
  });

  it("takes the title from the data where there is one", () => {
    expect(shellState(FRAME, "/c/k3w9", "Quartalszahlen").title).toBe("Quartalszahlen");
  });

  it("names the state not found for a path that is no page", () => {
    expect(shellState(FRAME, "/nowhere")).toEqual({
      title: "Nicht gefunden oder nicht erlaubt",
      navCurrent: "/nowhere",
      panelCurrent: null,
    });
  });
});

describe("takenOver", () => {
  function click(html: string, init: MouseEventInit = {}): string | null {
    document.body.innerHTML = html;
    const link = document.querySelector("a");
    let result: string | null = "not clicked";
    link?.addEventListener("click", (event) => {
      result = takenOver(event, FRAME.pages);
      event.preventDefault();
    });
    link?.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, button: 0, ...init }));
    return result;
  }

  it("takes plain clicks on pages in the navigation and the panel", () => {
    expect(click('<nav data-pk-zone="nav"><a href="/analyses">Analysen</a></nav>')).toBe("/analyses");
    expect(click('<section data-pk-zone="panel"><a href="/c/k3w9"><span>Bericht</span></a></section>')).toBe(
      "/c/k3w9",
    );
  });

  it("leaves modified clicks, other targets, other zones and other pages to the browser", () => {
    const nav = (link: string) => `<nav data-pk-zone="nav">${link}</nav>`;
    expect(click(nav('<a href="/analyses">A</a>'), { ctrlKey: true })).toBeNull();
    expect(click(nav('<a href="/analyses">A</a>'), { metaKey: true })).toBeNull();
    expect(click(nav('<a href="/analyses">A</a>'), { shiftKey: true })).toBeNull();
    expect(click(nav('<a href="/analyses" target="_blank">A</a>'))).toBeNull();
    expect(click(nav('<a href="/api/v1/conversations/x/export">A</a>'))).toBeNull();
    expect(click(nav('<a href="https://chat.example.org/">A</a>'))).toBeNull();
    expect(click('<div data-pk-zone="switcher"><a href="/analyses">A</a></div>')).toBeNull();
    expect(click('<div data-pk-zone="footer"><a href="/help">Hilfe</a></div>')).toBeNull();
  });
});
