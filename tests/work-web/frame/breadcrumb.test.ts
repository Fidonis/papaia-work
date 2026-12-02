import { frameCatalog, returnCrumb, showCrumb } from "@/frame/breadcrumb";

import { CATALOG } from "./fixture";

const HEADER = `
  <header class="pk-page-header"><div class="pk-page-header-inner">
    <div class="pk-page-heading"><h1>Analysen</h1></div><div class="pk-actions"></div>
  </div></header>`;

describe("the way back", () => {
  const catalog = frameCatalog(CATALOG);

  it("reads the catalogue with the kit's reader and refuses a broken one", () => {
    expect(catalog?.surfaces.map((surface) => surface.id)).toEqual(["flow", "data"]);
    expect(frameCatalog(null)).toBeNull();
    expect(frameCatalog({ services: [{ id: "x", ui: [{ id: "x", extra: true }] }] })).toBeNull();
    expect(frameCatalog("services")).toBeNull();
  });

  it("names the module and links the object there", () => {
    expect(returnCrumb(catalog, "?from=flow:run:r-17", "de")).toEqual({
      label: "Zurück zu Flow",
      href: "https://flow.example.org/runs/r-17",
    });
    expect(returnCrumb(catalog, "?x=1&from=flow:tasks:-", "en")).toEqual({
      label: "Back to Flow",
      href: "https://flow.example.org/tasks",
    });
  });

  it("shows a stopped module without a link", () => {
    expect(returnCrumb(catalog, "?from=data:analysis:01JCZ8V4N5Q2W3E4R5T6Y7U8I9~3", "de")).toEqual({
      label: "Zurück zu Data",
      href: null,
    });
    expect(returnCrumb(catalog, "?from=data:admin:-", "de")?.label).toBe("Zurück zu Data");
  });

  it.each([
    "",
    "?from=",
    "?from=nobody:run:x",
    "?from=flow:nothing:x",
    "?from=flow:run:-",
    "?from=flow:tasks:x",
    "?from=flow:run:a%2Fb",
    "?from=flow:run:x:y",
    "?from=https://evil.example/x",
    "?from=%2F%2Fevil.example",
    "?from=flow:run:x%0A",
    "?from=data:analysis:x",
    `?from=flow:run:${"a".repeat(65)}`,
  ])("ignores %s", (search) => {
    expect(returnCrumb(catalog, search, "de")).toBeNull();
  });

  it("ignores every value without a catalogue", () => {
    expect(returnCrumb(null, "?from=flow:run:r-17", "de")).toBeNull();
  });

  it("puts the kit's breadcrumb before the h1 and takes it away again", () => {
    document.body.innerHTML = HEADER;
    showCrumb({ label: "Zurück zu Flow", href: "https://flow.example.org/runs/r-17" }, "de");
    const heading = document.querySelector(".pk-page-heading");
    expect(heading?.innerHTML).toBe(
      '<nav class="pk-breadcrumb" aria-label="Brotkrume"><ol><li>' +
        '<a href="https://flow.example.org/runs/r-17">Zurück zu Flow</a></li></ol></nav><h1>Analysen</h1>',
    );
    showCrumb({ label: "Back to Data", href: null }, "en");
    expect(heading?.querySelectorAll("nav")).toHaveLength(1);
    expect(heading?.querySelector("nav")?.getAttribute("aria-label")).toBe("Breadcrumb");
    expect(heading?.querySelector("nav li")?.innerHTML).toBe("<span>Back to Data</span>");
    showCrumb(null, "de");
    expect(heading?.innerHTML).toBe("<h1>Analysen</h1>");
  });

  it("writes a module title as text, never as markup", () => {
    document.body.innerHTML = HEADER;
    showCrumb({ label: "Zurück zu <b>Flow</b>", href: null }, "de");
    expect(document.querySelector(".pk-breadcrumb span")?.innerHTML).toBe("Zurück zu &lt;b&gt;Flow&lt;/b&gt;");
  });
});
