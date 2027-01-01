import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";

import { matchRoutes } from "react-router";

import { LeaveFor, appRoutes } from "@/App";
import { ServerAdminPage } from "@/features/admin/ServerAdminPage";
import { ProfilePage } from "@/features/profile/ProfilePage";
import { ConnectionsPage } from "@/features/settings/ConnectionsPage";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { NotFound } from "@/frame/parts";

// Vitest runs in the workspace src/work-web.
const ROOT = resolve(process.cwd(), "../..");
const SRC = join(ROOT, "src/work-web/src");

/** The paths of ui/pages.yaml, the page list work-bff's route table is checked against. */
function listedPaths(): string[] {
  const text = readFileSync(join(ROOT, "ui/pages.yaml"), "utf-8");
  return [...text.matchAll(/\bpath: "?([^",]+)"?/g)].map((m) => m[1]!.trim()).filter((p) => p.startsWith("/"));
}

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? sources(path) : /\.tsx?$/.test(name) ? [path] : [];
  });
}

describe("the pages of the front end", () => {
  const routes = appRoutes({ admin: true, mail: true, telemetry: true });

  it("are the pages of ui/pages.yaml", () => {
    const listed = listedPaths();
    expect(listed.length).toBeGreaterThan(15);
    for (const path of listed) {
      const concrete = path.replace(/\{[a-z_]+\}/g, "x");
      const found = matchRoutes(routes, concrete);
      expect(found?.at(-1)?.route.path, path).not.toBe("*");
    }
    // And every route of the front end is a page of the list.
    const patterns = listed.map((path) => new RegExp(`^${path.replace(/\{[a-z_]+\}/g, "[^/]+")}$`));
    for (const route of routes) {
      if (route.path === "*") continue;
      const concrete = route.index ? "/" : `/${(route.path ?? "").replace(/\/:[A-Za-z]+\?/g, "").replace(/:[A-Za-z]+/g, "x")}`;
      expect(
        patterns.some((pattern) => pattern.test(concrete)),
        concrete,
      ).toBe(true);
    }
  });

  it("keep no old path of the administration", () => {
    for (const path of ["/verwaltung/werkzeuge", "/verwaltung/werkzeuge/x"]) {
      expect(matchRoutes(routes, path)?.at(-1)?.route.path, path).toBe("*");
    }
    const element = matchRoutes(routes, "/admin/integrations/x")?.at(-1)?.route.element as { type?: unknown };
    expect(element.type).toBe(ServerAdminPage);
  });

  it("leave the settings and the profile to papaia Me where it is installed", () => {
    const element = (routes: ReturnType<typeof appRoutes>, path: string) =>
      matchRoutes(routes, path)?.at(-1)?.route.element as { type?: unknown; props?: { href?: string } } | undefined;
    const mePages = { settings: "https://me.example.test/groups/papaia-work", profile: "https://me.example.test/account" };
    const withMe = appRoutes({ admin: false, mail: true, mePages });
    expect(element(withMe, "/settings")?.type).toBe(LeaveFor);
    expect(element(withMe, "/settings")?.props?.href).toBe(mePages.settings);
    expect(element(withMe, "/profile")?.props?.href).toBe(mePages.profile);
    // Mailboxes and sign-ins at tools stay in the workplace.
    expect(element(withMe, "/connections")?.type).toBe(ConnectionsPage);
    expect(element(routes, "/settings")?.type).toBe(SettingsPage);
    expect(element(routes, "/profile")?.type).toBe(ProfilePage);
    expect(element(routes, "/connections")?.type).toBe(ConnectionsPage);
  });

  it("are not found without their right, as work-bff answers them", () => {
    const limited = appRoutes({ admin: false, mail: false });
    for (const path of ["/admin/integrations", "/admin/integrations/x", "/admin/presets", "/admin/presets/x", "/admin/telemetry", "/mail/a/b"]) {
      const element = matchRoutes(limited, path)?.at(-1)?.route.element as { type?: unknown } | undefined;
      expect(element?.type, path).toBe(NotFound);
    }
  });
});

describe("the frame replaces the own layout", () => {
  const files = sources(SRC);
  const text = (path: string) => readFileSync(path, "utf-8");

  it("keeps nothing of the old layout: the kit's side panel replaced the resize handle", () => {
    expect(existsSync(join(SRC, "layout"))).toBe(false);
  });

  it("references no removed part", () => {
    const removed = /layout\/(Shell|Sidebar|UserMenu|ResizeHandle)|lib\/theme|theme-init|signOut\(|work\.(theme|locale|nav\.collapsed|size\.nav|size\.chat|chat\.)|data-chat-w|getElementById\("root"\)/;
    expect(files.filter((path) => removed.test(text(path))).map((path) => path.slice(SRC.length))).toEqual([]);
  });

  it("leaves the one h1 to the frame's page header", () => {
    expect(files.filter((path) => /<h1[\s>]/.test(text(path))).map((path) => path.slice(SRC.length))).toEqual([]);
  });
});
