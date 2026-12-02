import type { Frame } from "@/api/types";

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
  pages: [
    { path: "/", title: "Übersicht", nav: "/", panel_param: null, primary_action: null, more_actions: [] },
    {
      path: "/c",
      title: "Gespräche",
      nav: null,
      panel_param: null,
      primary_action: { label: "Neues Gespräch", href: "/", post: false, destructive: false },
      more_actions: [],
    },
    {
      path: "/c/{id}",
      title: "Gespräch",
      nav: null,
      panel_param: "id",
      primary_action: { label: "Neues Gespräch", href: "/", post: false, destructive: false },
      more_actions: [
        { label: "Umbenennen", href: "/c/{id}/rename", post: false, destructive: false },
        { label: "Als Text exportieren", href: "/api/v1/conversations/{id}/export", post: false, destructive: false },
        { label: "Löschen", href: "/c/{id}/delete", post: false, destructive: true },
      ],
    },
    { path: "/c/{id}/rename", title: "Gespräch umbenennen", nav: null, panel_param: "id", primary_action: null, more_actions: [] },
    { path: "/analyses", title: "Analysen", nav: "/analyses", panel_param: null, primary_action: null, more_actions: [] },
    { path: "/analyses/{id}", title: "Analyse", nav: "/analyses", panel_param: null, primary_action: null, more_actions: [] },
    { path: "/mail/{account}/{folder}", title: "Post", nav: "/mail", panel_param: null, primary_action: null, more_actions: [] },
    { path: "/profile", title: "Profil", nav: null, panel_param: null, primary_action: null, more_actions: [] },
  ],
};
