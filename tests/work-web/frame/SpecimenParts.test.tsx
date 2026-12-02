import { act } from "@testing-library/react";
import { createRoot, type Root } from "react-dom/client";

import { SPECIMEN_PARTS, SpecimenParts } from "@/frame/SpecimenParts";
import { I18nProvider } from "@/i18n";

import { fixture } from "./markup";

// The kit's reference content as work-bff writes it into /_kit/specimen (specimen_body("de")).
const BODY = fixture("specimen-body.de.html");
const TOKEN = "token-of-the-session";

function hooks(): string[] {
  return [...document.querySelectorAll("[data-pk-specimen]")].map((el) => el.getAttribute("data-pk-specimen") ?? "").sort();
}

function section(hook: string): Element {
  return document.querySelector(`[data-pk-specimen="${hook}"]`)!;
}

interface Bone {
  tag: string;
  class: string | null;
  type: string | null;
  open: boolean;
  data: string[];
  children: Bone[];
}

/** Tags, classes, types and the kit's data attributes of the children: what the styles read. */
function skeleton(node: Element): Bone[] {
  return [...node.children].map((child) => ({
    tag: child.tagName.toLowerCase(),
    class: child.getAttribute("class"),
    type: child.getAttribute("type"),
    open: child.hasAttribute("open"),
    // data-pk-symbol only marks symbols for the kit's own checks; no style of these reads it.
    data: [...child.attributes]
      .filter((attr) => attr.name.startsWith("data-pk-") && attr.name !== "data-pk-symbol")
      .map((attr) => `${attr.name}=${attr.value}`)
      .sort(),
    children: skeleton(child),
  }));
}

let root: Root | null = null;

function mount(): { before: string[]; written: Record<string, Bone[]> } {
  document.documentElement.lang = "de";
  document.body.innerHTML = `
    <aside id="pk-sidebar"><form method="post" action="/_kit/sidebar"><input type="hidden" name="pk_csrf" value="${TOKEN}"></form></aside>
    <main id="pk-main" tabindex="-1">${BODY}<div id="work-specimen" hidden></div></main>`;
  const before = hooks();
  const written = Object.fromEntries(SPECIMEN_PARTS.map((hook) => [hook, skeleton(section(hook))]));
  root = createRoot(document.getElementById("work-specimen")!);
  act(() => {
    root!.render(
      <I18nProvider>
        <SpecimenParts />
      </I18nProvider>,
    );
  });
  return { before, written };
}

afterEach(() => {
  act(() => root?.unmount());
  root = null;
  document.body.innerHTML = "";
});

describe("the specimen page", () => {
  it("keeps every hook of the kit's content exactly once", () => {
    const { before } = mount();
    expect(before.length).toBeGreaterThan(60);
    expect(new Set(before).size).toBe(before.length);
    expect(hooks()).toEqual(before);
  });

  it("shows the workplace's components with the kit's markup", () => {
    const { written } = mount();
    for (const hook of SPECIMEN_PARTS) expect(skeleton(section(hook)), hook).toEqual(written[hook]);
    // Pattern 9 marks a number with <data value> where the kit's reference has a span.
    expect(section("number").tagName).toBe("DATA");
    expect(section("number")).toHaveAttribute("value", "1234567.5");
    expect(section("number")).toHaveTextContent(/^1\.234\.567,5$/);
    expect(section("datetime").parentElement).toHaveTextContent(/^Sa\., 07\.03\.2026, 14:05$/);
    expect(section("list").textContent).toContain("Protokoll Teamrunde");
    expect(section("toast-success")).toHaveTextContent("Gespeichert.");
    expect(section("error").textContent).toContain("PK-SPECIMEN-0001");
    expect(section("loading")).toHaveTextContent(/^Wird geladen …$/);
    const menu = section("menu-open");
    expect(menu.textContent).toContain("Als Text exportieren");
    expect(menu.textContent).not.toContain("Als CSV exportieren");
    expect(menu.querySelector("summary")).toHaveAttribute("aria-label", "Weitere Aktionen");
    const dialog = section("dialog-destructive");
    expect(dialog.querySelector("#work-sp-delete-title")).toHaveTextContent("„Protokoll Teamrunde“ löschen?");
    expect(dialog.querySelector("#work-sp-delete-text")).toHaveTextContent("„Protokoll Teamrunde“ wird endgültig gelöscht.");
  });

  it("leaves every other section as the kit wrote it", () => {
    mount();
    const kit = document.createElement("template");
    kit.innerHTML = BODY;
    for (const element of kit.content.querySelectorAll("[data-pk-specimen]")) {
      const hook = element.getAttribute("data-pk-specimen") ?? "";
      if ((SPECIMEN_PARTS as readonly string[]).includes(hook)) continue;
      expect(section(hook).outerHTML, hook).toBe(element.outerHTML);
    }
  });

  it("posts its forms with the token of the frame's forms", () => {
    mount();
    const fields = [...document.querySelectorAll<HTMLInputElement>('[data-pk-specimen="menu-open"] input[name="pk_csrf"]')];
    expect(fields.map((field) => field.value)).toEqual([TOKEN]);
  });
});
