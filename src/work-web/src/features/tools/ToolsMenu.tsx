// "Werkzeuge" in the composer (concept W2 §10.1): the approved servers the person may use,
// switched on per conversation and shown as chips above the input.
//
// The picker works on a selection it is given. `useConversationTools` binds it to a stored
// conversation (the chat page, the conversation beside an analysis or the mailbox);
// `useDraftTools` holds it for the start page, where the conversation does not exist yet and
// the selection is sent along when it is created.
//
// A server whose data class is below the conversation's is not offered (work-bff decides,
// `engine/classes.py`), nor is a writing tool whose own class is below it; the chips and the menu
// say which and why.

import { useQueryClient } from "@tanstack/react-query";
import { useLayoutEffect, useMemo, useRef, useState } from "react";

import { ApiError, api } from "../../api/client";
import { keys, useMcpServers, useMe, useModels, useSaveSettings, useSelection, useSettings } from "../../api/queries";
import type { McpServer, McpToolBrief, Selection, SelectionItem, ToolPick } from "../../api/types";
import { Badge, Button, Check, IconButton, Notice } from "../../frame/controls";
import { Icon } from "../../frame/Icon";
import { List, ListRow } from "../../frame/lists";
import { Popover } from "../../frame/parts";
import { useToast } from "../../frame/toasts";
import { useI18n, type MessageKey } from "../../i18n";
import { isDataClass, routeTakes } from "../../lib/dataClasses";
import { FILES_ID, isBuiltin, serverTitle, toolTitle } from "./builtin";
import { connectServer } from "./connect";

const STATE_KEYS: Record<McpServer["state"], MessageKey> = {
  connected: "tools.state.connected",
  sign_in: "tools.state.sign_in",
  unreachable: "tools.state.unreachable",
  error: "tools.state.error",
  unavailable: "tools.state.unavailable",
  request: "tools.state.request",
  requested: "tools.state.requested",
};

/** What the lists say about the state of an entry. */
export function stateKey(server: McpServer): MessageKey {
  if (server.id === FILES_ID) return "tools.state.files";
  return isBuiltin(server.id) ? "tools.state.builtin" : STATE_KEYS[server.state];
}

/** Tools a selection switches on. */
export function countTools(servers: McpServer[], items: SelectionItem[]): number {
  let count = 0;
  for (const item of items) {
    const server = servers.find((s) => s.id === item.server_id);
    if (server) count += item.tools ? item.tools.length : server.tools.length;
  }
  return count;
}

/** The tools switched on that do not take the class of the conversation. */
function withheldTools(server: McpServer, items: SelectionItem[], held: string | null | undefined): McpToolBrief[] {
  const chosen = items.find((item) => item.server_id === server.id)?.tools;
  return server.tools.filter((tool) => (!chosen || chosen.includes(tool.name)) && !routeTakes(tool.max_class, held));
}

/** The servers a new conversation starts with: the person's own default, else the
 * administrator's (concept W2 §10.2). */
export function defaultSelection(servers: McpServer[]): SelectionItem[] {
  return servers
    .filter((s) => s.state === "connected" && (s.personal_default ?? s.default_on))
    .map((s) => ({ server_id: s.id, tools: null }));
}

/** The nearest ancestor that clips its content (a scrolling area); null: the viewport. */
function clippingParent(element: HTMLElement): HTMLElement | null {
  for (let node = element.parentElement; node; node = node.parentElement) {
    const { overflowY } = window.getComputedStyle(node);
    if (overflowY === "auto" || overflowY === "scroll" || overflowY === "hidden") return node;
  }
  return null;
}

/** Whether the menu opens below its button: when it does not fit above it inside the clipping
 * area (the composer at the top of the start page), and there is more room below. */
export function opensBelow(button: DOMRect, area: { top: number; bottom: number }, height: number): boolean {
  const above = button.top - area.top;
  const below = area.bottom - button.bottom;
  return above < height + 8 && below > above;
}

/** A selection and the way to change it. */
export interface ToolSelection {
  /** The servers switched on, with automatic choice also those chosen for the last question. */
  items: SelectionItem[];
  /** Servers are chosen for each question as well. */
  auto?: boolean;
  /** The ids in `items` that are there only because they were chosen for the last question. */
  picked?: string[];
  /** Saves what is switched on; without `auto` it is the person's own choice from now on. */
  save: (next: SelectionItem[], auto?: boolean) => Promise<void>;
  /** Nothing chosen and the servers not loaded yet: the items say nothing about the defaults. */
  pending?: boolean;
}

/** `picks`: what was chosen for the last question of the conversation. */
export function useConversationTools(conversationId: string, enabled = true, picks?: ToolPick[]): ToolSelection {
  const queryClient = useQueryClient();
  const selection = useSelection(conversationId, enabled);
  const auto = Boolean(selection.data?.auto);
  const { items, picked } = useMemo(() => {
    const stored = selection.data?.items ?? [];
    const picked = (auto ? (picks ?? []) : [])
      .filter((p) => !p.reason && !p.sign_in && !stored.some((i) => i.server_id === p.server_id))
      .map((p) => p.server_id);
    return { items: [...stored, ...picked.map((server_id) => ({ server_id, tools: null }))], picked };
  }, [selection.data, auto, picks]);
  const save = async (chosen: SelectionItem[], keepAuto = false) => {
    // While servers are chosen automatically, what was chosen stays for its answer only. A
    // chosen one the person has narrowed to single tools is theirs.
    const own = chosen.filter((i) => i.tools !== null || !picked.includes(i.server_id));
    const next = keepAuto ? own : chosen;
    const previous = selection.data;
    queryClient.setQueryData<Selection>(keys.selection(conversationId), { items: next, auto: keepAuto });
    const put = (items: SelectionItem[]) =>
      api<Selection>(`/api/v1/conversations/${conversationId}/servers`, {
        method: "PUT",
        body: { items, auto: keepAuto },
      });
    try {
      const saved = await put(next).catch((error: unknown) => {
        // Beside what is switched on, the chosen ones may exceed the tool limit: then they
        // end with the choice.
        const tooMany = error instanceof ApiError && error.code === "WORK-MCP-002";
        if (!tooMany || own.length === next.length) throw error;
        return put(own);
      });
      queryClient.setQueryData(keys.selection(conversationId), saved);
    } catch (error) {
      queryClient.setQueryData(keys.selection(conversationId), previous);
      throw error;
    }
  };
  return { items, auto, picked, save };
}

/** The selection of a conversation that does not exist yet; it starts with the defaults.
 * `changed`: the person chose something, so work-bff must be told. */
export function useDraftTools(): ToolSelection & { auto: boolean; changed: boolean } {
  const servers = useMcpServers();
  const settings = useSettings();
  const [chosen, setChosen] = useState<{ items: SelectionItem[]; auto: boolean } | null>(null);
  const items = useMemo(
    () => chosen?.items ?? defaultSelection(servers.data?.items ?? []),
    [chosen, servers.data],
  );
  return {
    items,
    auto: chosen?.auto ?? settings.auto_tools,
    save: async (next, auto = false) => {
      setChosen({ items: next, auto });
    },
    pending: chosen === null && !servers.data,
    changed: chosen !== null,
  };
}

/** Whether there is a server the automatic choice may pick. */
function choosable(servers: McpServer[] | undefined): boolean {
  return Boolean(servers?.some((s) => s.auto_pick));
}

/**
 * The data class the servers are measured against: the conversation's, and for one that has
 * none yet the class of what a person types. With the title of a class for the texts.
 */
function useConversationClass(dataClass: string | null | undefined) {
  const { t } = useI18n();
  const models = useModels();
  const held = dataClass ?? models.data?.text_class;
  const title = (value: string) => (isDataClass(value) ? t(`dataClass.${value}`) : value);
  return { held, title };
}

interface ChipsProps {
  selection: ToolSelection;
  /** The data class of the conversation; without it the class of what a person types. */
  dataClass?: string | null;
}

export function ToolChips({ selection, dataClass }: ChipsProps) {
  const { t } = useI18n();
  const servers = useMcpServers();
  const { held, title } = useConversationClass(dataClass);
  const { items, save } = selection;
  const auto = selection.auto && choosable(servers.data?.items);
  const active = items
    .map((item) => servers.data?.items.find((s) => s.id === item.server_id))
    .filter((s): s is McpServer => Boolean(s));
  const withheld = active.filter((server) => !routeTakes(server.max_class, held));
  // A server that takes the conversation may hold writing tools that do not.
  const partly = active
    .filter((server) => !withheld.includes(server))
    .map((server) => ({ server, tools: withheldTools(server, items, held) }))
    .filter(({ tools }) => tools.length);
  // The web search says why it is off also where the conversation did not start with it, as
  // the one beside an uploaded table.
  const search = servers.data?.items.find((s) => s.web_search);
  const searchOff =
    search &&
    !routeTakes(search.max_class, held) &&
    (active.includes(search) || (search.personal_default ?? search.default_on));
  if (!active.length && !searchOff && !auto) return null;
  return (
    <>
      <ul className="tool-chips" aria-label={t("tools.active")}>
        {auto ? (
          <li>
            <Badge icon="plug">{t("tools.autoChip")}</Badge>
          </li>
        ) : null}
        {active.map((server) => (
          <li key={server.id}>
            <Badge
              tone={server.state === "connected" && !withheld.includes(server) ? "neutral" : "warning"}
              icon="plug"
            >
              {serverTitle(server, t)}
              {server.external ? <span className="tool-ext">{t("tools.external")}</span> : null}
            </Badge>
            <IconButton
              label={t("tools.remove", { server: serverTitle(server, t) })}
              icon="close"
              onClick={() =>
                void save(
                  items.filter((i) => i.server_id !== server.id),
                  Boolean(selection.auto) && isBuiltin(server.id),
                )
              }
            />
          </li>
        ))}
      </ul>
      {withheld
        .filter((server) => !server.web_search)
        .map((server) => (
          <Notice key={server.id} tone="warning">
            {t("tools.withheld", {
              server: server.title,
              held: title(held ?? ""),
              max: title(server.max_class),
            })}
          </Notice>
        ))}
      {partly.map(({ server, tools }) => (
        <Notice key={server.id} tone="warning">
          {t("tools.withheldTools", {
            server: serverTitle(server, t),
            tools: tools.map((tool) => toolTitle(server.id, tool, t)).join(", "),
            held: title(held ?? ""),
          })}
        </Notice>
      ))}
      {searchOff ? (
        <Notice tone="warning">
          {t("tools.withheldSearch", { held: title(held ?? ""), max: title(search.max_class) })}
        </Notice>
      ) : null}
    </>
  );
}

interface MenuProps extends ChipsProps {
  model: string | null;
}

export function ToolsMenu({ selection, model, dataClass }: MenuProps) {
  const { t } = useI18n();
  const { held, title } = useConversationClass(dataClass);
  const queryClient = useQueryClient();
  const me = useMe();
  const models = useModels();
  const servers = useMcpServers();
  const saveSettings = useSaveSettings();
  const { items, save, auto = false, picked = [] } = selection;
  const [open, setOpen] = useState(false);
  const [single, setSingle] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [below, setBelow] = useState(false);
  const toast = useToast();
  const root = useRef<HTMLDivElement>(null);

  // Measured before the browser paints, so the menu never flashes on the clipped side.
  useLayoutEffect(() => {
    const menu = root.current?.querySelector<HTMLElement>(".pk-menu-panel");
    const anchor = root.current?.querySelector("summary");
    if (!open || !menu || !anchor) return;
    const parent = root.current ? clippingParent(root.current) : null;
    const area = parent?.getBoundingClientRect() ?? { top: 0, bottom: window.innerHeight };
    setBelow(opensBelow(anchor.getBoundingClientRect(), area, menu.offsetHeight));
  }, [open, single]);

  const list = servers.data;
  if (!list?.items.length) return null;
  const noTools = Boolean(model && models.data?.no_tools?.includes(model));
  const count = countTools(list.items, items);
  const isOn = (id: string) => items.some((i) => i.server_id === id);

  // Switching a server oneself ends the automatic choice; the calculation tools are not
  // part of it.
  const run = async (next: SelectionItem[], keepAuto = false) => {
    setNotice(null);
    try {
      await save(next, keepAuto);
    } catch {
      setNotice(t("tools.saveFailed"));
    }
  };
  const toggle = (server: McpServer) =>
    void run(
      isOn(server.id)
        ? items.filter((i) => i.server_id !== server.id)
        : [...items, { server_id: server.id, tools: null }],
      auto && isBuiltin(server.id),
    );
  const toggleTool = (server: McpServer, name: string) => {
    const item = items.find((i) => i.server_id === server.id);
    const all = server.tools.map((tool) => tool.name);
    const current = item?.tools ?? all;
    const next = current.includes(name) ? current.filter((n) => n !== name) : [...current, name];
    const rest = items.filter((i) => i.server_id !== server.id);
    void run(
      next.length ? [...rest, { server_id: server.id, tools: next.length === all.length ? null : next }] : rest,
      auto && isBuiltin(server.id),
    );
  };
  const connect = async (server: McpServer) => {
    setNotice(null);
    try {
      const { result } = await connectServer(server.id);
      await queryClient.invalidateQueries({ queryKey: keys.mcpServers });
      if (result === "connected") {
        if (!isOn(server.id)) await run([...items, { server_id: server.id, tools: null }]);
      } else if (result !== "closed") {
        setNotice(t("tools.connectFailed"));
      }
    } catch {
      setNotice(t("tools.connectFailed"));
    }
  };
  const requestAccess = async (server: McpServer) => {
    await api(`/api/v1/mcp/servers/${server.id}/access-request`, { method: "POST", body: { reason: "" } });
    await queryClient.invalidateQueries({ queryKey: keys.mcpServers });
  };
  // Only what differs from the administrator's default is the person's own choice; a server
  // they set to off is never chosen automatically. What was chosen for the last question counts
  // as off. While servers are chosen automatically, one that is off says nothing where new
  // conversations start without it anyway.
  const saveDefaults = async () => {
    const body: Record<string, boolean | null> = {};
    for (const server of list.items) {
      const on = isOn(server.id) && !picked.includes(server.id);
      // Without a switch (a sign-in is missing, the server does not answer) "off" is not
      // the person's choice.
      if (!on && server.state !== "connected") continue;
      const without = !on && !server.default_on && server.personal_default !== true;
      if (auto && server.auto_pick && without) continue;
      body[server.id] = on === server.default_on && server.personal_default !== on ? null : on;
    }
    await api("/api/v1/me/mcp-defaults", { method: "PUT", body: { items: body } });
    // Without a switch there is nothing the person could have chosen.
    if (choosable(list.items)) await saveSettings({ auto_tools: auto });
    await queryClient.invalidateQueries({ queryKey: keys.mcpServers });
    toast("success", t("tools.defaultsSaved"));
  };

  const summary = (
    <>
      <Icon name="plug" />
      <span className="tools-label">{t("tools.button")}</span>
      {count ? <span className="pk-count">{count}</span> : null}
      <Icon name="chevron-down" />
    </>
  );
  if (noTools) {
    return (
      <div className="tools-menu">
        <button type="button" className="pk-btn" data-pk-variant="ghost" data-pk-size="sm" disabled title={t("tools.noTools")}>
          {summary}
        </button>
      </div>
    );
  }

  return (
    <div className="tools-menu" ref={root}>
      <Popover
        summary={summary}
        title={t("tools.title")}
        panelClass={below ? "tools-panel below" : "tools-panel"}
        panelLabel={t("tools.title")}
        onOpenChange={setOpen}
      >
        {() => (
          <>
            <p>{t("tools.lead", { partner: me.data?.partner_name ?? "papaia" })}</p>
            {choosable(list.items) ? (
              <Check
                role="switch"
                label={t("tools.auto")}
                hint={t("tools.auto.help", { partner: me.data?.partner_name ?? "papaia" })}
                checked={auto}
                onChange={(event) => void run(items, event.target.checked)}
              />
            ) : null}
            <List label={t("tools.title")} density="compact">
              {list.items.map((server) => {
                const on = isOn(server.id);
                const usable = server.state === "connected";
                const takes = routeTakes(server.max_class, held);
                return (
                  <ListRow
                    key={server.id}
                    symbol="plug"
                    primary={
                      <>
                        {serverTitle(server, t)}
                        {server.external ? (
                          <>
                            {" "}
                            <Badge tone="warning">{t("tools.external")}</Badge>
                          </>
                        ) : null}
                      </>
                    }
                    meta={
                      usable && !takes
                        ? t("tools.state.withheld", { max: title(server.max_class) })
                        : server.new_off
                          ? `${t(STATE_KEYS[server.state])} · ${t("tools.newOff")}`
                          : t(stateKey(server))
                    }
                    trail={
                      usable ? (
                        <input
                          type="checkbox"
                          role="switch"
                          checked={on}
                          // A withheld server can still be switched off.
                          disabled={!takes && !on}
                          aria-label={serverTitle(server, t)}
                          onChange={() => toggle(server)}
                        />
                      ) : server.state === "sign_in" && server.mode === "oauth" ? (
                        <Button size="sm" onClick={() => void connect(server)}>
                          {t("tools.connect")}
                        </Button>
                      ) : server.state === "request" ? (
                        <Button size="sm" onClick={() => void requestAccess(server)}>
                          {t("tools.requestAccess")}
                        </Button>
                      ) : undefined
                    }
                  >
                    {single && on && usable ? (
                      <SingleTools
                        server={server}
                        items={items}
                        held={held}
                        onToggle={(name) => toggleTool(server, name)}
                      />
                    ) : null}
                  </ListRow>
                );
              })}
            </List>
            {count > list.warn_tools ? (
              <Notice tone="warning">{t("tools.tooMany", { count: String(count) })}</Notice>
            ) : null}
            {notice ? <Notice tone="error">{notice}</Notice> : null}
            <div className="pk-cluster">
              <Button variant="ghost" size="sm" onClick={() => setSingle((value) => !value)}>
                {single ? t("tools.singleOff") : t("tools.single")}
              </Button>
              <Button variant="ghost" size="sm" onClick={() => void saveDefaults()}>
                {t("tools.saveDefaults")}
              </Button>
            </div>
          </>
        )}
      </Popover>
    </div>
  );
}

/** The tools of one server, each switched on or off: the kit's checkbox group. */
function SingleTools({
  server,
  items,
  held,
  onToggle,
}: {
  server: McpServer;
  items: SelectionItem[];
  held: string | null | undefined;
  onToggle: (name: string) => void;
}) {
  const { t } = useI18n();
  const { title } = useConversationClass(held);
  const item = items.find((i) => i.server_id === server.id);
  return (
    <fieldset className="pk-field">
      <legend className="pk-sr-only">{serverTitle(server, t)}</legend>
      {server.tools.map((tool) => (
        <label key={tool.name}>
          <input type="checkbox" checked={!item?.tools || item.tools.includes(tool.name)} onChange={() => onToggle(tool.name)} />{" "}
          {toolTitle(server.id, tool, t)}
          {tool.access === "write" ? (
            <>
              {" "}
              <Badge>{t("tools.writes")}</Badge>
            </>
          ) : null}
          {/* Where the whole server is not offered, its row says so. */}
          {routeTakes(server.max_class, held) && !routeTakes(tool.max_class, held) ? (
            <>
              {" "}
              <Badge tone="warning">{t("tools.state.withheld", { max: title(tool.max_class ?? "") })}</Badge>
            </>
          ) : null}
        </label>
      ))}
    </fieldset>
  );
}
