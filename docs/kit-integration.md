# W3 — papaia-work on papaia-kit: shell, contracts and personal settings

| | |
|---|---|
| **Component** | `papaia-work` (work-web, work-bff). Changes proposed in `papaia-kit`, `papaia-me`, the papaia core and `papaia-manager` (§13) |
| **Status** | Concept, draft of 2026-11-25. Replaces W1's shared UI package (WORK-P11, spike 0c) with papaia-kit, amends W1 §6.2, §8.1 and §8.4 (D29, D31, D32, D38) and W2 D25 (D35). Nothing implemented, nothing filed |
| **Checked against** | `papaia-kit` 0.1.2 (branch `releases/0.1.0`, commit `fd69b66`) and `papaia-work` on branch `feat/mcp-servers` (commit `4206ded`), both on 2026-11-25 |
| **Effort** | Phase 0: M · Phase 1: S · Phase 2: M · Phase 3: L · Phase 4: M · Phase 5: L · Phase 6: S |
| **Depends on** | A kit release with WORK-P25 to WORK-P27; for phase 4 the core service `prefs` and papaia Me with the personal-area contract version 2 |
| **Related** | [W1](concept.md) §6.2 (who owns what), §8 (the workplace), §20 question 11 (papaia Me); [W2](mcp-servers.md) D25 (approval pages) |
| **Mock-up** | [kit-mockup.html](kit-mockup.html): today's version 0.1 next to the same pages in the kit's frame, synthetic data |

> Concept. Facts about other repositories are given with their paths. Where this concept needs a
> change elsewhere, §13 lists it as a proposal; nothing in another repository has been changed.

## Contents

1. [Summary](#1-summary)
2. [Current behaviour](#2-current-behaviour)
3. [Goals and non-goals](#3-goals-and-non-goals)
4. [Decisions](#4-decisions)
5. [Consuming the kit](#5-consuming-the-kit)
6. [The shell document](#6-the-shell-document)
7. [Kit proposal: the module panel](#7-kit-proposal-the-module-panel)
8. [Server contracts](#8-server-contracts)
9. [Preferences and personal settings](#9-preferences-and-personal-settings)
10. [Pages and administration](#10-pages-and-administration)
11. [Look and behaviour](#11-look-and-behaviour)
12. [Checks in CI](#12-checks-in-ci)
13. [Upstream proposals (not filed)](#13-upstream-proposals-not-filed)
14. [Rollout](#14-rollout)
15. [Acceptance criteria](#15-acceptance-criteria)
16. [Risks](#16-risks)
17. [Alternatives considered](#17-alternatives-considered)
18. [Open questions](#18-open-questions)
19. [References](#19-references)

## 1. Summary

papaia-kit is the shared contract package of the platform: schemas, readers and writers for the
shared formats, a Python package `papaia-kit` and a TypeScript package `@papaia/kit`, the user
interface layer (design tokens, the shell, nine patterns, components, fixed texts), the naming
register and the checks every module runs in its CI. It runs no service. No module uses it yet;
papaia-work would be the first console built on it.

The integration has three parts:

- **One frame for the suite.** work-bff serves every HTML document with the kit's shell: brand,
  module switcher, navigation, footer with the account menu, page header. React renders only the
  content in `#pk-main`. The top bar of version 0.1 goes away.
- **Contracts instead of own copies.** Errors, correlation ids, audit rows, the platform halt, the
  catalogue reader and the token exchange come from the kit. The settings that apply to the whole
  suite (language, appearance, time zone) come from the core service `prefs`. The workplace's own
  settings are served to papaia Me through the personal-area contract version 2 and shown there.
- **Checks in CI.** The kit's browser checks (`pk-conform`, `pk-audit`, the design checks) and its
  conformance suites run in papaia-work's CI against a pinned kit release.

One part of the frame does not fit today's kit: the conversation list in the sidebar. The kit's
navigation is a fixed list of rows rendered on the server. This concept keeps the list in the
sidebar and proposes a new zone of the shell for it, the **module panel** (§7, WORK-P27). Under
the kit's rules that is a new major version of the markup contract.

| | Version 0.1 | On the kit |
|---|---|---|
| Frame | top bar, own sidebar, avatar menu | kit shell: sidebar with brand, switcher, navigation, panel, footer; page header with one primary action |
| Suite | no switcher | module switcher from the catalogue, the same in every module |
| Language and appearance | stored in `work-db`, per device in `localStorage` | core service `prefs`, the same for the whole suite |
| Workplace settings | own settings page | declared once, shown in papaia Me |
| Errors | `{"detail": "<code>"}` | `application/problem+json` with `papaia.error/1` and fixed texts |
| Audit, halt, correlation | none | kit writer, guard and header |
| Icons | Tabler (73 symbols) | the kit's sprite, extended by WORK-P26 |
| Phone | drawer (W1 §8.4: bottom bar) | the kit's drawer below 1024 px |
| Browser checks | none | `pk-conform`, `pk-audit`, design checks |

## 2. Current behaviour

### 2.1 Front end

- **Delivery.** nginx serves the single-page application; `index.html` is static
  (`src/work-web/index.html`), and `/api` and `/auth` go to work-bff
  (`docker/nginx/default.conf.template`).
- **Routes** (`src/work-web/src/App.tsx:71-85`): `/`, `/c/:id`, `/analyses`, `/analyses/:id`,
  `/mail/:accountId?/:folderId?/:messageId?`, `/profile`, `/settings`, `/verwaltung/werkzeuge`,
  `/verwaltung/werkzeuge/:id`; `/verbindung` outside the frame.
- **Frame** (`src/work-web/src/layout/`):
  - `Shell.tsx`: a top bar with skip link, drawer and collapse buttons, the logo with "papaia
    Arbeitsplatz", the conversation partner and the avatar menu;
  - `Sidebar.tsx`: "Neues Gespräch", Start, Analysen, Post, the conversations grouped by day with
    rename and delete, Einstellungen at the foot; 200 to 440 px wide by dragging, collapsible to
    symbols, a drawer on phones;
  - `UserMenu.tsx`: name and address, appearance (system, light, dark), language, Profil, "Alle
    Einstellungen", "Verwaltung: Werkzeuge" for administrators, Abmelden.
- **While `/api/v1/me` loads** a full-screen splash; a missing role shows "Kein Zugang" in the same
  splash.
- **Styles.** Nine global stylesheets in `src/work-web/src/styles/`. `tokens.css` already carries
  the colours of the kit's themes (primary `#0a2f4d`, accent `#c8972a`; dark `#2b6fa8` on
  `#101214`) and says that a shared UI package is meant to replace it. Fonts Manrope, IBM Plex Sans
  and JetBrains Mono from `@fontsource-variable`; symbols from `@tabler/icons-react`.
- **Texts.** Own dictionaries `src/work-web/src/i18n/de.ts` and `en.ts`.

### 2.2 Back end

- **Errors** are FastAPI's `{"detail": "<code>"}`; mail errors add `message`; validation errors use
  FastAPI's default list.
- **No middleware**, no correlation id, no audit rows (`work_bff/main.py`).
- **Settings** are a closed model in `work_bff/preferences.py` (`locale`, `theme`,
  `default_model`, `send_on_enter`, `show_reasoning`, `notes_enabled`, `about_me`,
  `answer_style`), stored in `preferences`; the start page layout in `dashboards`; the export at
  `GET /api/v1/me/export` (`papaia.work-export/1`).
- **Catalogue.** `work_bff/mcp/directory.py: read_platform_services` reads
  `platform/services.json` with its own parser and uses only the MCP entries.
- **Sign-out** answers `{"redirect": <end-session URL>}`; the identity provider returns the
  person to `/`, which starts a new sign-in at once.

### 2.3 What the kit provides

| Part | Where in papaia-kit |
|---|---|
| Release files, vendoring, `kit.lock` | `README.md` "Install", "Releases and pinning" |
| Shell markup, zones, measures, account menu | `contract/shell/shell.md`, `py/papaia_kit/ui/shell.py` |
| Tokens, fonts, sprite, stylesheet | `tokens/README.md`, `dist/css/papaia-kit.css`, `dist/icons/sprite.svg` |
| Patterns, components, fixed texts | `contract/patterns/README.md`, `contract/messages/*.yaml` |
| Preferences client | `py/papaia_kit/ui/prefs.py`, `ui/theme-sync.js` |
| Catalogue reader, `from`, visible modules | `contract/catalog-reader.md`, `contract/pages.md`, `js/src/` |
| Personal-area contract version 2 | `contract/me-contract.md`, `schemas/me-contract.v2.schema.json` |
| Errors, audit, halt, exchange, check chain | `contract/errors.yaml`, `contract/audit.md`, `contract/halt.md`, `contract/exchange.md`, `contract/authz.md` |
| Specimen, design checks, accessibility | `contract/specimen.md`, `contract/design-review.md` |
| Naming register | `contract/names.md`, `py/papaia_kit/names/_data.py` |

The naming register does not know `work` yet: `ROLE_MODULES` lists `studio`, `data`, `flow`,
`assist`, `me`, `manager`, `connections` and `prefs`, so the roles `work-user` and `work-admin`
are rejected today. Module error codes exist for `FLOW`, `DATA`, `STUDIO`, `ASSIST`, `ME`,
`CONNECTIONS` and `MCP`. The sprite has 44 symbols; papaia-work uses 73 Tabler symbols, of which
about 25 have a counterpart in the sprite.

## 3. Goals and non-goals

**Goals**

- The workplace looks and behaves like every other module of the suite (W1 R7: "five surfaces
  keep five looks").
- Contracts are read from one pinned kit release, never copied.
- A person sets language and appearance once for the whole suite, and finds the workplace's
  settings in papaia Me next to those of the other modules.
- The kit's checks run in papaia-work's CI from the first pull request that changes a page.

**Non-goals**

- No change to the conversation engine, the analysis computations, the mail module or the MCP
  servers (W2).
- No view modules or bridge (W1 §9); they follow later inside `#pk-main`.
- No rendering of personal settings in papaia-work beyond the transition of §9.4.
- No change in another repository; §13 lists the proposals.

## 4. Decisions

The numbering continues W2.

| # | Decision | Reason |
|---|---|---|
| D28 | papaia-work **consumes a pinned kit release** (vendored files, checksums, `kit.lock`), never a copy of its files. papaia-kit takes the place of the shared UI package of W1 (WORK-P11, spike 0c). | The kit is the package W1 asked for, with the manager's values and the checks. Pinning makes every kit change a visible pull request. |
| D29 | **work-bff serves the HTML documents** with `papaia_kit.ui.render_shell()`. React renders only into `#pk-main`, and tells the frame about route changes through `window.pkShell.update`. | The shell contract requires a document from the module's own server (`shell.md` §2). Rendering the frame in React would need a proof of equal output for every reference input (`shell.md` §10). The person, the catalogue and the preferences are known on the server before the first byte. |
| D30 | **The conversation list stays in the sidebar**, in a new zone of the shell, the module panel (§7), proposed to the kit (WORK-P27). papaia-work adopts the shell only with the kit release that carries it. | People switch between conversations all the time; LibreChat and version 0.1 keep the list in view. A content column would cost the conversation's width on every page. The zone is useful for Flow and Studio too (recent runs, recent apps). |
| D31 | **Language, appearance and time zone come from the core service `prefs`** (`papaia_kit.ui.prefs`). `locale` and `theme` leave `preferences` in `work-db`; `localStorage` keeps only per-device layout. | One setting for the whole suite (`README.md` of the kit, "Language, appearance and time zone"). Amends W1 §6.2. |
| D32 | **The workplace's own settings are shown in papaia Me.** papaia-work declares them as `personal_settings:` (personal-area contract version 2) and serves the module API; papaia Me renders the forms. The settings page of papaia-work goes away where Me is installed. | Answers W1 open question 11 for the workplace. Me shows every module's settings in one place and also holds "Meine Daten". The kit carries the contract and its conformance suite `me-v2`. |
| D33 | **Mail accounts are still added in papaia-work** until the connection registry holds the credentials. Me lists them and deletes them (group role `accounts`). | The personal-area contract has no field type for passwords or tokens (`me-contract.md`, "Field types"), and Microsoft's sign-in needs papaia-work's origin. W1 D11 already sends the credentials to the connection registry. |
| D34 | **The account menu holds exactly the kit's four entries**: Sprache, Mein Bereich, Hilfe, Abmelden. Profile, settings and administration leave it; the profile moves to papaia Me (WORK-P28). | `shell.md` §7: the top-level list has exactly four items, in every module. |
| D35 | **Administration follows the kit's administration map**: *Verwaltung › Werkzeuge* becomes "Anbindungen freischalten" at `/admin/integrations`, with permanent redirects (`308`) from the old paths. The audit log is the manager's, filtered on the workplace. Amends W2 D25 in name and path only. | `contract/admin-map.yaml` is the same for every module; a person finds approvals at the same place everywhere. |
| D36 | **Server contracts from the kit**: the error envelope `papaia.error/1` with `WORK-*` codes, the correlation id, one `papaia.audit/1` row per write, send and delete, the platform halt guard, the catalogue reader and the token exchange client (§8). | Every module fails, logs and stops the same way; the manager's audit log and the halt command cover the workplace. |
| D37 | **Symbols come from the kit's sprite only.** The symbols papaia-work needs and the sprite lacks are added to the kit (WORK-P26); `@tabler/icons-react` is removed. | One drawing style across the suite; the sprite is a registered media file with licence and checksum (`tokens/media.yaml`). |
| D38 | **Phones get the kit's drawer below 1024 px.** The bottom bar of W1 §8.4 is dropped. | The shell defines the narrow layout for every module (`shell.md` §7); a second phone layout would break the reference images. Amends W1 §8.4. |
| D39 | papaia-work is the **surface `work`** ("Arbeitsplatz" / "Workplace") with a symbol of its own, next to `chat` while LibreChat runs. When LibreChat is replaced (W1 D12), the entry `chat` disappears. | The switcher shows only catalogue entries (`shell.md` §5); both surfaces run side by side until the parity matrix of W1 §15 is complete. |
| D40 | **The kit's checks are required checks** of papaia-work's CI from phase 3 on (§12). | `specimen.md` and `design-review.md` make them the module's own gate; without them the look drifts again. |

## 5. Consuming the kit

### 5.1 Files

Each kit release carries a wheel, a source distribution, the npm package, the reference images,
`SHA256SUMS` and `kit.lock`. papaia-work keeps one release:

```text
vendor/papaia-kit/<version>/
  papaia_kit-<version>-py3-none-any.whl
  papaia_kit-<version>.tar.gz
  papaia-kit-<version>.tgz
  papaia-kit-refimg-<version>.tar.gz
  SHA256SUMS
kit.lock
```

A pull request that bumps the kit changes the folder, `kit.lock`, `uv.lock` and the npm lock file
together; CI checks `sha256sum -c SHA256SUMS`.

### 5.2 work-bff

```toml
[project]
dependencies = [..., "papaia-kit==<version>"]

[tool.uv.sources]
papaia-kit = { path = "../../vendor/papaia-kit/<version>/papaia_kit-<version>-py3-none-any.whl" }
```

The licence check (`scripts/licenses.py`) reads the kit's shared policy
(`policy/license-policy.toml`) instead of its own list.

### 5.3 work-web

- `@papaia/kit` as a `file:` dependency on the tarball in the root `package.json`.
- The package ships TypeScript sources with `.ts` import extensions; `tsconfig.json` sets
  `allowImportingTsExtensions` (already possible with `noEmit` and the bundler resolution).
- Used from the package: `readCatalog`, `visibleModules`, `resolveFrom`, `formatMoment`,
  `formatNumber`, `momentHtml`, `KIT_VERSION`, the class names of `classes.ts`.
- The kit has no React components. papaia-work writes its components with the kit's markup and
  classes (`pk-btn`, `pk-card`, `pk-tile`, `pk-list`, `pk-menu`, …), checked by the specimen page.

### 5.4 Images

The work-web image copies `dist/` of the wheel to `/_kit/<version>/` (stylesheet, `shell.js`,
`theme-sync.js`, fonts, sprite). Nothing is loaded from another host. The fontsource packages and
`@tabler/icons-react` leave the front end.

## 6. The shell document

### 6.1 Request flow

1. A document request (any path that is not `/api`, `/auth`, `/assets`, `/_kit/<version>`)
   reaches work-bff. nginx serves `/assets` and `/_kit/<version>` itself.
2. Without a session work-bff answers `303` to `/auth/login?next=<path>`. The browser no longer
   learns this from a `401` of `/api/v1/me`.
3. With a session work-bff reads the catalogue (`ServicesReader`), the person's preferences
   (`prefs.current_preferences`), and the route table (§6.2), and builds the shell input:
   module `work`, person, `locale`, `theme`, `sidebar` (cookie `pk_sidebar`), `csrf_token`, page,
   navigation and the panel.
4. `render_shell()` writes the document; `#pk-main` holds a loading state (pattern 7) and the
   mount point `#work-root`; the Vite manifest names the script and stylesheet of the build.
5. React mounts, loads `/api/v1/me` and the page's data, and replaces the loading state.

A person without `work-user` gets the state page "Kein Zugang" from work-bff inside the frame
(`messages/states.*.yaml`), not a splash.

### 6.2 Route table

work-bff keeps one table, the same that `ui/pages.yaml` lists (§10): path pattern, title key,
current navigation row, primary action and the menu "Weitere Aktionen". The browser's router
renders the same pages. Titles that depend on data (a conversation's title) are set by React
through `pkShell.update({title})` after the data arrived; the document carries the generic title
("Gespräch").

### 6.3 Routes of the kit

| Route | Purpose |
|---|---|
| `POST /_kit/appearance` | light or dark, written to `prefs` with the person's token; `303` back |
| `POST /_kit/language` | `browser`, `de` or `en`, written to `prefs`; `303` back |
| `POST /_kit/sidebar` | `pinned` or `collapsed`, cookie `pk_sidebar` |
| `GET /_kit/signed-out` | the page after sign-out, "Erneut anmelden" |
| `GET /_kit/specimen` | the specimen page for the checks (§12), signed-in persons only |
| `GET /_kit/brand/logo` | the installation's logo from the catalogue's branding |
| `GET /help` | help page of the workplace |

All forms are `POST` with `pk_csrf`, the same token as `X-CSRF-Token` of the API.

### 6.4 The bridge in the browser

- **Route changes.** After each navigation React calls
  `pkShell.update({title, navCurrent, focus})`: `h1`, `<title>`, the current row, focus on `h1`
  and an announcement.
- **Links of the frame.** A click on a same-origin link in the navigation or the panel is taken
  over by the router (no reload); every other link loads normally.
- **Page header actions.** The primary action and "Weitere Aktionen" of a page whose actions
  depend on data are rendered by React into `.pk-actions` through a portal, with the kit's markup
  (`a.pk-btn[data-pk-variant=primary]`, `details.pk-menu`). At most one primary action.
- **Preferences.** `theme-sync.js` switches the appearance at once. The window event
  `pk:preferences` tells React that the language changed in another module; React reloads its
  texts without a page load.
- **Messages.** Toasts and alerts go to `#pk-toasts` with the kit's markup; `shell.js` closes them.

### 6.5 Content Security Policy

The document carries no inline script and no inline style (`shell.md` §2), so `script-src 'self'`
stays. `style-src 'unsafe-inline'` can go once the remaining inline `style` attributes of
version 0.1 (sizes of resized panels, `--sidebar-w`) are replaced by classes; the panel and the
sidebar have fixed widths in the kit.

Done in phase 5: the width of the conversation beside a view moves in steps of 2rem, each a rule
of the stylesheet; folder depths and series colours are classes; what changes continuously (a
widget's place while it is dragged, a chart's tooltip) is a custom property set through the
CSSOM. nginx sends `style-src 'self'`.

## 7. Kit proposal: the module panel

### 7.1 Why

The navigation of the shell is a server-rendered list of rows: "Übersicht", then groups of links
(`shell.md` §3). It has no place for a list that changes while the page is open, and no actions
per row. papaia-work needs both for its conversations; Flow (recent runs) and Studio (recent apps)
have the same kind of list.

### 7.2 Zone

A new zone `panel` between `nav` and `footer`, optional in the input:

```html
<section class="pk-panel" data-pk-zone="panel" aria-labelledby="pk-panel-title">
  <div class="pk-panel-head">
    <h2 id="pk-panel-title" class="pk-panel-title">Gespräche</h2>
    <a class="pk-btn" data-pk-variant="ghost" data-pk-size="small" href="/c">Alle</a>
  </div>
  <div class="pk-panel-body" data-pk-panel-body>
    <h3 id="pk-panel-g1" class="pk-nav-group">Heute</h3>
    <ul aria-labelledby="pk-panel-g1">
      <li class="pk-panel-row">
        <a href="/c/01JD…" aria-current="page">Angebot Musterfirma</a>
        <details class="pk-menu">
          <summary aria-label="Weitere Aktionen für Angebot Musterfirma">…</summary>
          <ul>…Umbenennen · Löschen…</ul>
        </details>
      </li>
    </ul>
  </div>
</section>
```

### 7.3 Rules

- **Input.** `panel: {label, more?: {label, href}, groups: [{label, items: [{label, href,
  current?, actions?: [{label, href, post?, destructive?}]}]}]}`; at most 50 rows in the
  document. Links follow the shell's rule (own path or `https://`).
- **Without script** the server's rows are complete: links work, the actions menu posts forms
  with `pk_csrf`.
- **With script** the module owns the children of `[data-pk-panel-body]` and renders the same
  markup there (a new conversation, a rename). `pkShell.update({panelCurrent})` moves
  `aria-current`; a change of the list is announced in the status region only when the person
  caused it.
- **Layout.** The panel is the only part of the sidebar that scrolls; brand, switcher and
  navigation stay at the top, the footer at the bottom. Rows use the measures of `nav` rows; the
  actions button appears on hover and focus and is always visible on touch screens.
- **Rail.** In the collapsed 64 px rail the panel is hidden; its title becomes a symbol button
  that opens the panel as an overlay, like the switcher's list (`shell.md` §3).
- **Drawer.** Below 1024 px the panel is part of the drawer.
- **Texts.** Group labels by day ("Heute", "Gestern", "Letzte 7 Tage", "Älter") become fixed
  texts of the kit, so every module groups the same way.

### 7.4 Consequences in the kit

The zone changes the markup contract: new reference inputs with a panel, new expected outputs,
new reference images of the sidebar and a new major version (`shell.md` §11). No module consumes
the kit yet, so the change is cheapest now. Until the release exists, papaia-work works on the
phases that do not depend on the frame (§14).

## 8. Server contracts

| Area | Today | With the kit | Kit |
|---|---|---|---|
| Errors | `{"detail": code}`, FastAPI's 422 list | `application/problem+json` with `papaia.error/1`; codes `WORK-<AREA>-<NR>` mapped to classes in `contract/errors.yaml` (WORK-P25); field errors of the patterns; the front end shows the fixed texts of pattern 8 | `papaia_kit.errors` |
| Correlation | none | middleware: `correlation_id_from_headers()` on every request, `correlation_headers()` on every call to LiteLLM, MCP servers, `prefs`, task sources; the id in every error and audit row | `papaia_kit.correlation` |
| Audit | log lines | one `papaia.audit/1` row per write, send and delete, in the transaction of the effect, through `AsyncAuditWriter` and the outbox table `audit_outbox` in `work-db`, delivered to `papaia-audit` over mutual TLS | `papaia_kit.audit` |
| Platform halt | none | `HaltGuard.from_env()` on the read-only folder `state/`; `require(MODEL)` before every LiteLLM call, `require(WRITE \| SEND \| DELETE)` before mail sending, writing MCP tools and deletions; the poll feeds the notice zone of the shell | `papaia_kit.halt` |
| Catalogue | own parser of the MCP entries | `ServicesReader` (hashes, last valid state, changes); MCP entries, `ui[]` for the switcher and the start page tiles, `delegations`, `approvals` | `papaia_kit.catalog` |
| Token exchange | `OIDCClient.exchange` | `papaia_kit.exchange`, one audience per token, scopes only through `exchange_scope` | `papaia_kit.exchange`, `papaia_kit.names` |
| Bearer tokens | none (the browser uses the session) | the module API for papaia Me (§9) checks tokens with `CheckChain` (audience `papaia-work-me`, `azp` allow list) | `papaia_kit.authz` |
| Tasks | none | the start page widget "Offene Aufgaben" through `tasks.collect()` from Flow, Data and Studio | `papaia_kit.tasks` |

Writes that get an audit row in papaia-work: sending a mail, a confirmed writing MCP tool, deleting
a conversation, an analysis or a mail account, deleting all data of a kind, every approval and
change under "Anbindungen freischalten", every write of the module API for papaia Me. The rows
name objects and fields, never contents (`contract/audit.md`).

## 9. Preferences and personal settings

### 9.1 What goes where

| Setting today | Owner on the kit | Field in papaia Me |
|---|---|---|
| `locale` | core service `prefs` | Me's own group "Sprache und Region" |
| `theme` | core service `prefs` | the same group; the footer button switches light and dark |
| `default_model` | papaia-work | `choice` with `options: runtime` (the models the person may use) |
| `send_on_enter` | papaia-work | `boolean` |
| `show_reasoning` | papaia-work | `boolean` |
| `notes_enabled` | papaia-work | `boolean` |
| `about_me` | papaia-work | `multiline_text`, `max_length: 2000`, `content: true` |
| `answer_style` | papaia-work | `multiline_text`, `max_length: 2000`, `content: true` |
| default tools (W2 §10.5) | papaia-work | `multi_choice` with `options: runtime` |
| mail accounts | papaia-work (D33) | collection with role `accounts`: name, address, kind as read-only fields; operation `delete` |
| start page layout | papaia-work | not a setting; stays in the workplace ("Anpassen" on the start page) |

### 9.2 Declaration

```yaml
personal_settings:
  api: 2
  module: papaia-work
  title: {de: "Arbeitsplatz", en: "Workplace"}
  exposes: work.me
  data:
    summary: /api/me/data/summary
    export: /api/me/data/export
    erasure: self
    categories:
      - {id: conversations, erasure: self, erasure_endpoint: /api/me/data/conversations/erase}
      - {id: analyses, erasure: self, erasure_endpoint: /api/me/data/analyses/erase}
      - {id: mail_accounts, erasure: self, erasure_endpoint: /api/me/data/mail-accounts/erase}
  groups:
    - id: conversation
      title: {de: "Gespräch", en: "Conversation"}
      data_class: personal
      settings:
        - {key: default_model, type: choice, options: runtime,
           title: {de: "Standardmodell", en: "Default model"}}
        - {key: send_on_enter, type: boolean, default: true,
           title: {de: "Mit Enter senden", en: "Send with Enter"}}
        - {key: show_reasoning, type: boolean, default: false,
           title: {de: "Denkschritte zeigen", en: "Show reasoning"}}
        - {key: default_tools, type: multi_choice, options: runtime,
           title: {de: "Werkzeuge in neuen Gesprächen", en: "Tools in new conversations"}}
    - id: notes
      title: {de: "Notizen für das Modell", en: "Notes for the model"}
      data_class: personal
      settings:
        - {key: notes_enabled, type: boolean, default: false,
           title: {de: "Notizen verwenden", en: "Use notes"}}
        - {key: about_me, type: multiline_text, max_length: 2000, content: true,
           title: {de: "Über mich", en: "About me"}}
        - {key: answer_style, type: multiline_text, max_length: 2000, content: true,
           title: {de: "Antwortstil", en: "Answer style"}}
    - id: mail_accounts
      kind: collection
      role: accounts
      title: {de: "Postfächer", en: "Mailboxes"}
      data_class: personal
      item:
        fields:
          - {key: name, type: text, max_length: 80, editable: false, title: {de: "Name", en: "Name"}}
          - {key: address, type: text, max_length: 254, editable: false,
             title: {de: "Adresse", en: "Address"}}
      operations: [delete]
```

The text is a draft for the shape. The declaration is
`src/work-bff/work_bff/me/personal-settings.yaml`, which follows
`schemas/me-contract.v2.schema.json` and its checks beyond the schema
([development.md](development.md#personal-settings-in-papaia-me)).

### 9.3 Module API

- **Where.** work-bff serves `{base}` = `/api/me/settings` with the `exposes` entry `work.me` of
  kind `me`, audience `papaia-work-me`, identity `[person]`.
- **Who calls.** Only papaia Me, with a token exchanged for `papaia-work-me`. `CheckChain` checks
  it; the browser's session cookie is not accepted on these routes.
- **What it serves.** Read all groups with ETags, replace a settings group with `If-Match` and
  `Idempotency-Key`, delete an item of `mail_accounts`, undo within 15 s, the data summary, the
  export (today's `papaia.work-export/1` under the exit export schema) and the deletion of the
  categories with receipts. One audit row per write, naming group and keys, never values.
- **Proof.** The kit's suite `me-v2` runs in-process in the tests
  (`tests/work-bff/test_me_conformance.py`).

### 9.4 Without papaia Me

A catalogue without `me` means: no "Mein Bereich" in the account menu (`shell.md` §7) and nowhere
to change the workplace's settings. Until open question 1 is decided, papaia-work keeps its
settings page for that case only, without the group "Darstellung", reached through a row
"Einstellungen" in the navigation. Where Me is installed the row is absent and `/settings` answers
`308` to Me's page of the workplace.

## 10. Pages and administration

### 10.1 Navigation

| Zone | Content |
|---|---|
| `nav` | "Übersicht" (`/`, the start page); group *Arbeiten*: Analysen, Post (with the mail module), later Aufgaben and Wissen (W1 §8.1); group *Verwaltung* for `work-admin`: Anbindungen freischalten, Audit-Log (in Manager) |
| `panel` | *Gespräche*: the person's conversations by day, "Alle" to `/c` |
| `footer` | the kit's footer: sidebar, appearance, account menu |
| page header | per page; on a conversation the primary action "Neues Gespräch" and "Weitere Aktionen" (Umbenennen, Als Text exportieren, Löschen) |

### 10.2 Paths

| Today | On the kit | Kind (`pages.yaml`) |
|---|---|---|
| `/` | `/` | `liste` |
| `/c/:id` | `/c/:id` | `formular` |
| – | `/c` (all conversations) | `tabelle` |
| `/analyses`, `/analyses/:id` | unchanged | `tabelle`, `formular` |
| `/mail/…` | unchanged | `liste`, `formular` |
| `/settings` | Me (`308`), or the fallback of §9.4 | `formular` |
| `/profile` | Me (`308`, WORK-P28) | – |
| – | `/connections` "Konten und Anmeldungen" (mailboxes and sign-ins at tools, also with Me) | `formular` |
| `/verwaltung/werkzeuge` | `/admin/integrations` (`308`) | `tabelle` |
| `/verwaltung/werkzeuge/:id` | `/admin/integrations/:id` (`308`) | `formular`, `zerstörend` |
| `/verbindung` | unchanged, outside the frame (the page a provider's sign-in returns to) | – |
| – | `/help`, `/_kit/specimen`, state page "Kein Zugang" | `zustand` |

`ui/pages.yaml` lists every page with its kinds, the guided paths and `signed_off_by`
(`contract/pages.md` §3).

### 10.3 Targets and the return parameter

The catalogue entry `ui[]` of papaia-work names the targets `conversation` (`/c/{id}`),
`analysis` (`/analyses/{id}`), `mail` (`/mail`) and `admin` (`/admin/integrations`). Links from
other modules carry `?from=<module>:<target>:<key>`; papaia-work resolves it with `resolveFrom`
and shows "Zurück zu <module>" in the breadcrumb.

## 11. Look and behaviour

### 11.1 Look

| Version 0.1 | On the kit |
|---|---|
| top bar with logo, conversation partner and avatar | no top bar; the brand at the top of the sidebar shows the installation's name and logo from the catalogue and links to Mein Bereich |
| no switcher | the module switcher under the brand: the modules the person may use, in the same order as everywhere |
| sidebar 200 to 440 px, collapsible to symbols | 256 px; collapsible to the 64 px rail; no dragging |
| "Neues Gespräch" as a button in the sidebar | primary action in the page header; on the start page the prompt box starts a conversation |
| conversations in the sidebar | conversations in the panel (§7), with the actions menu per row |
| page titles inside the content | page header: breadcrumb, `h1`, one primary action, "Weitere Aktionen" |
| white page ground | page ground `#f3f5f7` (dark `#101214`), cards and tables on white (dark `#17191c`) |
| JetBrains Mono | IBM Plex Mono; Manrope and IBM Plex Sans stay |
| Tabler symbols | the kit's sprite (D37) |
| own buttons, cards, dialogs | the kit's components and patterns; gaps on the 4 px scale, at least 8 px between controls, paragraphs at most 80 characters |
| phone: drawer, planned bottom bar | drawer below 1024 px, opened from the page header's menu button |
| full-screen splash while loading | the frame at once, a loading state inside the content |

### 11.2 Behaviour

- **One setting for the suite.** Changing language or appearance in the workplace changes it in
  Studio, Flow and Me too, and a change there reaches the workplace the next time its tab shows.
  "System" as appearance is chosen in Mein Bereich; the footer button switches light and dark.
- **Settings in Mein Bereich.** "Einstellungen" leaves the workplace (D32); the account menu leads
  to Mein Bereich, where the workplace's groups stand next to the other modules'. "Meine Daten"
  shows what the workplace keeps, exports it and deletes it.
- **Profile in Mein Bereich** (D34).
- **Approvals** under "Anbindungen freischalten", the same name and place as in every module.
- **Errors and states** read the same in every module: the fixed texts of the patterns and of the
  five states (not installed, stopped, no access, not found, session expired), with the
  correlation id to quote.
- **Platform halt.** While the platform is halted a notice stands under the page header; sending,
  mail and writing tools are refused with the halt's text, reading still works.
- **Sign-out** ends on the kit's page "Abgemeldet" with "Erneut anmelden", instead of a new
  sign-in at once.
- **Start page.** "Ihre Dienste" shows the suite's modules as tiles from the catalogue (open, no
  access, stopped); "Offene Aufgaben" shows the person's tasks from Flow, Data and Studio.
- **Coming back.** A link from Flow or Studio shows "Zurück zu Flow" in the breadcrumb.
- **Audit.** The manager's audit log lists the workplace's writes, filtered on the module.

### 11.3 What stays

The conversation with streaming, tool lines and confirmation cards; the conversation panel beside
analyses and mail; the analysis computations and SVG charts (their series colours move from
`--series-1` to `--series-8` onto the kit's `--pk-chart-0` to `--pk-chart-6` and `--pk-chart-other`,
so an eighth series becomes "other"); the mail module; the tools menu of W2; the free grid of the
start page, drawn with the kit's cards; sign-in and sessions in work-bff.

## 12. Checks in CI

| Job | Command | From phase |
|---|---|---|
| Kit files | `sha256sum -c SHA256SUMS` in `vendor/papaia-kit/<version>/` | 1 |
| Licences | `papaia-kit licenses check` against the kit's policy (replaces `scripts/licenses.py`) | 1 |
| Words | `papaia-kit repo words` (denied terms) and the glossary check of the user-facing texts | 1 |
| Conformance | `papaia-kit conformance catalog-consumer`, `halt`, `static`; `me-v2` from phase 4 | 2 |
| UI | `pk-conform` (specimen, zones, tokens, reference images) and `pk-audit` (WCAG 2.1 A/AA, both themes) in the Playwright container of the pinned version | 3 |
| Design | `pk-conform --design` over the pages of `ui/pages.yaml` | 5 |

Known accessibility findings below `serious` stand in `a11y-known.yaml` with a ticket. The
specimen page `/_kit/specimen` is built from papaia-work's own React components.

## 13. Upstream proposals (not filed)

The numbering continues W2 §14.

| ID | Repository | Proposal |
|---|---|---|
| WORK-P25 | `Fidonis/papaia-kit` | Register the workplace: `work` in `ROLE_MODULES`; client `papaia-work`; audience `papaia-work-me` and its exchange scope; roles `work-user` and `work-admin`; error codes `WORK-*` in `contract/errors.yaml`; switcher id `work` in the reference catalogues |
| WORK-P26 | `Fidonis/papaia-kit` | Sprite symbols for the workplace, from Lucide: `work` (module symbol), `mail`, `mail-open`, `send`, `paperclip`, `forward`, `reply-all`, `undo-2`, `upload`, `file-text`, `file-spreadsheet`, `folder`, `archive`, `table`, `chart-column`, `chart-line`, `presentation`, `layout-dashboard`, `layout-grid`, `list`, `funnel`, `pin`, `flag`, `history`, `rotate-ccw`, `house`, `settings`, `key`, `shield-check`, `server`, `plug`, `plug-zap`, `unplug`, `cloud`, `code`, `database`, `sparkles`, `sticky-note`, `message-square-plus`, `messages-square`, `square-pen`, `square` (stop), `grip-vertical`, `chevron-left`, `chevron-up`, `arrow-left`, `arrow-up-right`, `arrow-down-right`, `arrow-up-to-line`, `octagon-alert` |
| WORK-P27 | `Fidonis/papaia-kit` | The module panel (§7): zone `panel`, input, markup, `pkShell.update({panelCurrent})`, fixed day-group texts, reference inputs and images; a new major version |
| WORK-P28 | `Fidonis/papaia-me` | Render the workplace's declaration; a page "Konto" with the identity provider's profile claims and the link to the account console, which papaia-work's `/profile` redirects to |
| WORK-P29 | `Fidonis/papaia` | Profile `work` (W1 WORK-P02) on the kit: the folder `state/` mounted read-only (`PAPAIA_HALT_DIR`); exchange of the client `papaia-work` for `papaia-prefs` and the task sources; an audit client certificate for work-bff; the `ui[]` entry `work` with its targets and the `exposes` entry `work.me` in the profile's `exposes.yaml` |
| WORK-P30 | `Fidonis/papaia-manager` | The audit log filters on the module `work`; the workplace's tile links to "Anbindungen freischalten" instead of *Verwaltung › Werkzeuge* (amends WORK-P23) |

## 14. Rollout

| Phase | Content | Effort | Depends on |
|---|---|---|---|
| 0 — Kit | WORK-P25 to WORK-P27 in papaia-kit, kit release | M | – |
| 1 — Pin the kit | vendored release, `kit.lock`, Python and npm dependencies, licence and word checks; no visible change | S | a kit release (0.1.2 is enough for this phase) |
| 2 — Server contracts | error envelope and fixed texts, correlation id, audit writer and outbox, halt guard, catalogue reader, exchange client, conformance suites | M | phase 1; for delivery of audit rows `papaia-audit` |
| 3 — Frame | document route in work-bff, routes of the kit, nginx and images, bridge in the browser, panel, specimen page, `pk-conform` and `pk-audit` | L | phase 0 (panel) |
| 4 — Preferences and Me | `prefs` for language and appearance, the declaration and module API for papaia Me, `me-v2`, settings fallback (§9.4), profile redirect | M | `prefs` and papaia Me with contract version 2 (WORK-P28, WORK-P29) |
| 5 — Components | buttons, forms, tables, cards, tiles, lists, menus, dialogs, toasts and states on the kit's markup; formats of pattern 9; sprite instead of Tabler; design checks | L | phase 3 |
| 6 — Pages and administration | `ui/pages.yaml`, `/admin/integrations` with redirects, targets in the catalogue, `?from=` | S | phase 3 |

Phases 1 and 2 can start at once; nothing in them changes what a person sees except error texts.

## 15. Acceptance criteria

- `pk-conform` and `pk-audit` pass in both themes for every page of `ui/pages.yaml` reachable
  without neighbours, and `pk-conform --design` passes at 1440 × 900 and 390 × 844.
- Every document of papaia-work passes the structure checks of `pk-conform` (zones once and in
  order, one `main`, one `h1`, skip link first, `<meta name="papaia-kit">` equal to the pinned
  version).
- Changing the appearance in papaia-work changes it in another module's tab after it is shown
  again, and the other way round.
- A setting changed in papaia Me is in effect in the next conversation; the conformance suite
  `me-v2` passes.
- With the platform halted, sending a message is refused with `PK-HALT-001` within 10 s and the
  notice stands in the frame.
- Every write named in §8 leaves exactly one audit row with the request's correlation id.
- No file of papaia-work defines a colour, font or radius outside the kit's tokens, the chart
  series included.

## 16. Risks

| # | Risk | Measure |
|---|---|---|
| R1 | The panel proposal is not accepted, or comes late. | Phases 1 and 2 do not need it. As a fallback the list moves into a column of the conversation pages (§17). |
| R2 | The kit's TypeScript sources do not build with papaia-work's TypeScript 7 and Vite. | Check in phase 1 with a build that imports every export; the kit's own tests run on TypeScript 5.9. |
| R3 | Server-rendered documents add a round trip to work-bff for every page load. | The document holds no data of the page; catalogue and preferences are cached in the session (`prefs` etag, `ServicesReader` 30 s). |
| R4 | The design checks fail on the conversation: long lines of Markdown, wide tables, code blocks. | The message column keeps the 80-character measure; tables and code scroll in their own container (allowed by `reflow`). |
| R5 | Installations without papaia Me lose the workplace's settings. | The fallback of §9.4 until open question 1 is decided. |
| R6 | A kit major version every time the shell grows. | Pin per release, compatibility matrix `contract/versions.yaml`; papaia-work bumps in one pull request with the reference images. |

## 17. Alternatives considered

| Alternative | Why not |
|---|---|
| React renders the frame itself | It must produce the same normalised markup as `render_shell()` for every reference input and follow every kit release by hand; the person and the catalogue are on the server anyway. |
| Conversations in a column of the conversation pages | Keeps the kit unchanged, but costs width on every conversation and hides the list on the start page, analyses and mail. Kept as the fallback of R1. |
| A page "Alle Gespräche" only | One click more for every switch; the most frequent action of the workplace. The page exists in addition (`/c`). |
| Keep the settings page in papaia-work | A person would find language in Me, the default model in the workplace and notifications in Flow. Kept only for installations without Me (§9.4). |
| Keep Tabler next to the sprite | Two drawing styles side by side, and media without the kit's register of licence and checksum. |

## 18. Open questions

1. **Settings without papaia Me.** Is papaia Me a requirement of the profile `work`, or does the
   fallback page of §9.4 stay for good?
2. **Name in the switcher.** "Arbeitsplatz" next to "Chat" while both run; and once LibreChat is
   gone, does the workplace take the name "Chat"?
3. **Conversation partner.** The top bar showed the partner. Does the choice move into the
   composer, or into the page header of a conversation?
4. **Panel and Flow.** Does Flow want the panel for its recent runs in the same kit release, so
   that the zone is shaped by two modules?
5. **Kit version.** Does the panel come with the first major release (1.0.0), together with the
   decision to publish the kit?

## 19. References

- papaia-kit: `README.md`; `contract/shell/shell.md`; `contract/pages.md`;
  `contract/specimen.md`; `contract/design-review.md`; `contract/me-contract.md`;
  `contract/halt.md`; `contract/audit.md`; `contract/names.md`; `contract/catalog-reader.md`;
  `tokens/README.md`.
- papaia-work: [W1](concept.md), [W2](mcp-servers.md), [development.md](development.md),
  `src/work-web/src/layout/`, `src/work-web/src/styles/tokens.css`,
  `src/work-bff/work_bff/preferences.py`, `src/work-bff/work_bff/mcp/directory.py`.
