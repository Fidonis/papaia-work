// The way back to the module a link came from (kit contract/pages.md §1).
//
// A link from another module carries ?from=<module>:<target>:<key>. The kit's resolveFrom reads it
// against the platform catalogue that GET /api/v1/frame hands over (its user interface entries,
// checked again by the kit's readCatalog) and gives the address of the object in that module; the
// page header then shows "Zurück zu <module>" in the kit's breadcrumb, as work-bff writes it into
// the first document. A stopped module gets the crumb without a link. Any other value (unknown
// module or target, a wrong key, an address) is ignored: no breadcrumb, no message.

import { readCatalog, resolveFrom, SHELL_TEXTS, type Catalog } from "@papaia/kit";

type Lang = "de" | "en";

/** One crumb of the page header; without `href` it is shown as text. */
export interface Crumb {
  label: string;
  href: string | null;
}

/** The catalogue as the kit's reader checks it; null without one or when it is refused. */
export function frameCatalog(raw: unknown): Catalog | null {
  if (raw === null || raw === undefined) return null;
  try {
    return readCatalog(raw);
  } catch {
    return null;
  }
}

function shellText(lang: Lang, key: string): string {
  return SHELL_TEXTS[lang][key] ?? SHELL_TEXTS.de[key] ?? "";
}

/** "Zurück zu <module>" for the `from` parameter of `search`, or null to show none. */
export function returnCrumb(catalog: Catalog | null, search: string, lang: Lang): Crumb | null {
  if (!catalog) return null;
  const target = resolveFrom(catalog, new URLSearchParams(search).get("from"));
  if (!target) return null;
  return {
    label: shellText(lang, "back_to").replace("{module}", target.title[lang]),
    href: target.running ? target.url : null,
  };
}

/**
 * Puts `crumb` into the page header with the kit's markup, before the h1
 * (`nav.pk-breadcrumb[aria-label] > ol > li > a`, or `span` without a link), or removes the
 * breadcrumb for null.
 */
export function showCrumb(crumb: Crumb | null, lang: Lang, root: ParentNode = document): void {
  const heading = root.querySelector(".pk-page-header .pk-page-heading");
  if (!heading) return;
  for (const old of heading.querySelectorAll(":scope > nav.pk-breadcrumb")) old.remove();
  if (!crumb) return;
  const nav = document.createElement("nav");
  nav.className = "pk-breadcrumb";
  nav.setAttribute("aria-label", shellText(lang, "breadcrumb"));
  const list = document.createElement("ol");
  const item = document.createElement("li");
  const label = document.createElement(crumb.href ? "a" : "span");
  if (crumb.href) label.setAttribute("href", crumb.href);
  label.textContent = crumb.label;
  item.append(label);
  list.append(item);
  nav.append(list);
  heading.prepend(nav);
}
