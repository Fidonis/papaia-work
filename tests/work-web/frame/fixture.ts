import type { Frame, FramePage } from "@/api/types";

function page(path: string, title: string, fields: Partial<FramePage> = {}): FramePage {
  return { path, title, nav: null, panel_param: null, primary_action: null, more_actions: [], dialog: false, ...fields };
}

const NEW = { label: "Neues Gespräch", href: "/", post: false, destructive: false };

// The user interface entries of a catalogue as GET /api/v1/frame hands them over.
export const CATALOG = {
  services: [
    {
      id: "flow.console",
      state: "running",
      ui: [
        {
          id: "flow",
          title: { de: "Flow", en: "Flow" },
          icon: "flow",
          order: 40,
          host_key: "flow",
          path: "/",
          public_url: "https://flow.example.org/",
          visible_for_roles: ["flow-member"],
          targets: { run: { pattern: "/runs/{run_id}", after_done: "/runs" }, tasks: { pattern: "/tasks" } },
          opens_in: "same_tab",
        },
      ],
    },
    {
      id: "data",
      state: "stopped",
      ui: [
        {
          id: "data",
          title: { de: "Data", en: "Data" },
          icon: "data",
          order: 30,
          public_url: "https://data.example.org/",
          visible_for_roles: [],
          targets: { analysis: { pattern: "/analyses/{analysis_id}/v/{version}" } },
          admin_url: "/admin/integrations",
          opens_in: "same_tab",
        },
      ],
    },
  ],
};

/** The route table as GET /api/v1/frame answers it, in German (a part of it). */
export const FRAME: Frame = {
  lang: "de",
  sprite: "/_kit/0.2.0/icons/sprite.svg",
  more_label: "Weitere Aktionen",
  not_found: {
    title: "Nicht gefunden oder nicht erlaubt",
    text: "Diese Seite gibt es nicht, oder Sie dürfen sie nicht sehen.",
    todo: "Prüfen Sie den Verweis oder fragen Sie die Person, die ihn geschickt hat.",
  },
  untitled: "Unbenanntes Gespräch",
  time_zone: "Europe/Berlin",
  panel: { rename: "Umbenennen", delete: "Löschen" },
  pages: [
    page("/", "Übersicht", { nav: "/" }),
    page("/c", "Gespräche", { primary_action: NEW }),
    page("/c/{id}", "Gespräch", {
      panel_param: "id",
      primary_action: NEW,
      more_actions: [
        { label: "Umbenennen", href: "/c/{id}/rename", post: false, destructive: false },
        { label: "Als Text exportieren", href: "/api/v1/conversations/{id}/export", post: false, destructive: false },
        { label: "Löschen", href: "/c/{id}/delete", post: false, destructive: true },
      ],
    }),
    page("/c/{id}/rename", "Gespräch umbenennen", { panel_param: "id" }),
    page("/c/{id}/delete", "Gespräch löschen", { panel_param: "id", dialog: true }),
    page("/analyses", "Analysen", { nav: "/analyses" }),
    page("/analyses/{id}", "Analyse", { nav: "/analyses" }),
    page("/mail/{account}/{folder}", "Post", { nav: "/mail" }),
    page("/profile", "Profil"),
  ],
};
