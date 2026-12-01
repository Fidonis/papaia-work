// "Werkzeuge" in the composer (concept W2 §10.1): the approved servers the person may use,
// switched on per conversation and shown as chips above the input.
//
// The picker works on a selection it is given. `useConversationTools` binds it to a stored
// conversation (the chat page, the conversation beside an analysis or the mailbox);
// `useDraftTools` holds it for the start page, where the conversation does not exist yet and
// the selection is sent along when it is created.

import { useQueryClient } from "@tanstack/react-query";
import { IconAlertTriangle, IconChevronDown, IconPlug, IconX } from "@tabler/icons-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { api } from "../../api/client";
import { keys, useMcpServers, useMe, useModels, useSelection } from "../../api/queries";
import type { McpServer, Selection, SelectionItem } from "../../api/types";
import { useI18n, type MessageKey } from "../../i18n";
import { connectServer } from "./connect";

export const STATE_KEYS: Record<McpServer["state"], MessageKey> = {
  connected: "tools.state.connected",
  sign_in: "tools.state.sign_in",
  unreachable: "tools.state.unreachable",
  error: "tools.state.error",
  unavailable: "tools.state.unavailable",
  request: "tools.state.request",
  requested: "tools.state.requested",
};

/** Tools a selection switches on. */
export function countTools(servers: McpServer[], items: SelectionItem[]): number {
  let count = 0;
  for (const item of items) {
    const server = servers.find((s) => s.id === item.server_id);
    if (server) count += item.tools ? item.tools.length : server.tools.length;
  }
  return count;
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
  items: SelectionItem[];
  save: (next: SelectionItem[]) => Promise<void>;
}

export function useConversationTools(conversationId: string, enabled = true): ToolSelection {
  const queryClient = useQueryClient();
  const selection = useSelection(conversationId, enabled);
  const items = useMemo(() => selection.data?.items ?? [], [selection.data]);
  const save = async (next: SelectionItem[]) => {
    const previous = selection.data;
    queryClient.setQueryData<Selection>(keys.selection(conversationId), { items: next });
    try {
      const saved = await api<Selection>(`/api/v1/conversations/${conversationId}/servers`, {
        method: "PUT",
        body: { items: next },
      });
      queryClient.setQueryData(keys.selection(conversationId), saved);
    } catch (error) {
      queryClient.setQueryData(keys.selection(conversationId), previous);
      throw error;
    }
  };
  return { items, save };
}

/** The selection of a conversation that does not exist yet; it starts with the defaults. */
export function useDraftTools(): ToolSelection {
  const servers = useMcpServers();
  const [chosen, setChosen] = useState<SelectionItem[] | null>(null);
  const items = useMemo(
    () => chosen ?? defaultSelection(servers.data?.items ?? []),
    [chosen, servers.data],
  );
  return {
    items,
    save: async (next) => {
      setChosen(next);
    },
  };
}

export function ToolChips({ selection }: { selection: ToolSelection }) {
  const { t } = useI18n();
  const servers = useMcpServers();
  const { items, save } = selection;
  const active = items
    .map((item) => servers.data?.items.find((s) => s.id === item.server_id))
    .filter((s): s is McpServer => Boolean(s));
  if (!active.length) return null;
  return (
    <ul className="tool-chips" aria-label={t("tools.active")}>
      {active.map((server) => (
        <li key={server.id} className={server.state === "connected" ? "tag subtle" : "tag warn"}>
          <IconPlug size={12} aria-hidden />
          {server.title}
          {server.external ? <span className="tool-ext">{t("tools.external")}</span> : null}
          <button
            type="button"
            className="icon-btn xs"
            aria-label={t("tools.remove", { server: server.title })}
            onClick={() => void save(items.filter((i) => i.server_id !== server.id))}
          >
            <IconX size={12} aria-hidden />
          </button>
        </li>
      ))}
    </ul>
  );
}

export function ToolsMenu({ selection, model }: { selection: ToolSelection; model: string | null }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const me = useMe();
  const models = useModels();
  const servers = useMcpServers();
  const { items, save } = selection;
  const [open, setOpen] = useState(false);
  const [single, setSingle] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [below, setBelow] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const popover = useRef<HTMLDivElement>(null);

  // Measured before the browser paints, so the menu never flashes on the clipped side.
  useLayoutEffect(() => {
    const menu = popover.current;
    const anchor = root.current?.querySelector("button");
    if (!open || !menu || !anchor) return;
    const parent = root.current ? clippingParent(root.current) : null;
    const area = parent?.getBoundingClientRect() ?? { top: 0, bottom: window.innerHeight };
    setBelow(opensBelow(anchor.getBoundingClientRect(), area, menu.offsetHeight));
  }, [open, single]);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const list = servers.data;
  if (!list?.items.length) return null;
  const noTools = Boolean(model && models.data?.no_tools?.includes(model));
  const count = countTools(list.items, items);
  const isOn = (id: string) => items.some((i) => i.server_id === id);

  const run = async (next: SelectionItem[]) => {
    setNotice(null);
    try {
      await save(next);
    } catch {
      setNotice(t("tools.saveFailed"));
    }
  };
  const toggle = (server: McpServer) =>
    void run(
      isOn(server.id)
        ? items.filter((i) => i.server_id !== server.id)
        : [...items, { server_id: server.id, tools: null }],
    );
  const toggleTool = (server: McpServer, name: string) => {
    const item = items.find((i) => i.server_id === server.id);
    const all = server.tools.map((tool) => tool.name);
    const current = item?.tools ?? all;
    const next = current.includes(name) ? current.filter((n) => n !== name) : [...current, name];
    const rest = items.filter((i) => i.server_id !== server.id);
    void run(next.length ? [...rest, { server_id: server.id, tools: next.length === all.length ? null : next }] : rest);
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
  const saveDefaults = async () => {
    const body: Record<string, boolean> = {};
    for (const server of list.items) body[server.id] = isOn(server.id);
    await api("/api/v1/me/mcp-defaults", { method: "PUT", body: { items: body } });
    await queryClient.invalidateQueries({ queryKey: keys.mcpServers });
    setNotice(t("tools.defaultsSaved"));
  };

  return (
    <div className="tools-menu" ref={root}>
      <button
        type="button"
        className={count ? "btn ghost sm tools-btn on" : "btn ghost sm tools-btn"}
        aria-haspopup="true"
        aria-expanded={open}
        disabled={noTools}
        title={noTools ? t("tools.noTools") : t("tools.title")}
        onClick={() => setOpen((value) => !value)}
      >
        <IconPlug size={16} aria-hidden />
        <span className="tools-label">{t("tools.button")}</span>
        {count ? <span className="tools-count">{count}</span> : null}
        <IconChevronDown size={14} aria-hidden />
      </button>
      {open ? (
        <div
          ref={popover}
          className={below ? "popover tools-popover below" : "popover tools-popover"}
          role="dialog"
          aria-label={t("tools.title")}
        >
          <p className="tools-lead">{t("tools.lead", { partner: me.data?.partner_name ?? "papaia" })}</p>
          <ul className="tools-list">
            {list.items.map((server) => {
              const on = isOn(server.id);
              const usable = server.state === "connected";
              return (
                <li key={server.id}>
                  <div className="tools-row">
                    <span className="tools-name">
                      <b>{server.title}</b>
                      {server.external ? <span className="tag warn">{t("tools.external")}</span> : null}
                      <small className={`tools-state ${server.state}`}>{t(STATE_KEYS[server.state])}</small>
                    </span>
                    {usable ? (
                      <label className="switch-inline">
                        <input
                          type="checkbox"
                          role="switch"
                          checked={on}
                          aria-label={server.title}
                          onChange={() => toggle(server)}
                        />
                        <i className="switch" aria-hidden />
                      </label>
                    ) : server.state === "sign_in" && server.mode === "oauth" ? (
                      <button type="button" className="btn xs" onClick={() => void connect(server)}>
                        {t("tools.connect")}
                      </button>
                    ) : server.state === "request" ? (
                      <button type="button" className="btn xs" onClick={() => void requestAccess(server)}>
                        {t("tools.requestAccess")}
                      </button>
                    ) : null}
                  </div>
                  {single && on && usable ? (
                    <ul className="tools-single">
                      {server.tools.map((tool) => {
                        const item = items.find((i) => i.server_id === server.id);
                        const checked = !item?.tools || item.tools.includes(tool.name);
                        return (
                          <li key={tool.name}>
                            <label>
                              <input type="checkbox" checked={checked} onChange={() => toggleTool(server, tool.name)} />
                              {tool.title || tool.name}
                              {tool.access === "write" ? <span className="tag subtle">{t("tools.writes")}</span> : null}
                            </label>
                          </li>
                        );
                      })}
                    </ul>
                  ) : null}
                </li>
              );
            })}
          </ul>
          {count > list.warn_tools ? (
            <p className="alert error">
              <IconAlertTriangle size={14} aria-hidden />
              <span>{t("tools.tooMany", { count: String(count) })}</span>
            </p>
          ) : null}
          {notice ? <p className="tools-notice">{notice}</p> : null}
          <div className="tools-foot">
            <button type="button" className="btn ghost xs" onClick={() => setSingle((value) => !value)}>
              {single ? t("tools.singleOff") : t("tools.single")}
            </button>
            <button type="button" className="btn ghost xs" onClick={() => void saveDefaults()}>
              {t("tools.saveDefaults")}
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
