import { useQueryClient } from "@tanstack/react-query";
import {
  IconChartBar,
  IconHome,
  IconMail,
  IconMessage,
  IconPencil,
  IconPlus,
  IconSettings,
  IconTrash,
} from "@tabler/icons-react";
import { useState, type CSSProperties, type FormEvent } from "react";
import { NavLink, useMatch, useNavigate } from "react-router";

import { api } from "../api/client";
import { keys, useConversations, useMe } from "../api/queries";
import type { ConversationList, ConversationSummary } from "../api/types";
import { useIsRunning, useTurns } from "../features/chat/turns";
import { useI18n, type MessageKey } from "../i18n";
import { ResizeHandle, type StoredWidth } from "./ResizeHandle";

type Group = { key: MessageKey; items: ConversationSummary[] };

export function groupByDay(items: ConversationSummary[], now = new Date()): Group[] {
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const day = 86_400_000;
  const groups: Group[] = [
    { key: "nav.today", items: [] },
    { key: "nav.yesterday", items: [] },
    { key: "nav.week", items: [] },
    { key: "nav.older", items: [] },
  ];
  for (const item of items) {
    const at = new Date(item.updated_at).getTime();
    const index = at >= startOfToday ? 0 : at >= startOfToday - day ? 1 : at >= startOfToday - 7 * day ? 2 : 3;
    groups[index]?.items.push(item);
  }
  return groups.filter((g) => g.items.length > 0);
}

function Item({ conversation, onNavigate }: { conversation: ConversationSummary; onNavigate: () => void }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const turns = useTurns();
  const active = useMatch(`/c/${conversation.id}`);
  const running = useIsRunning(conversation.id);
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(conversation.title);
  const label = conversation.title || t("nav.untitled");

  const rename = async (event: FormEvent) => {
    event.preventDefault();
    setEditing(false);
    const value = title.trim();
    if (!value || value === conversation.title) return;
    await api(`/api/v1/conversations/${conversation.id}`, { method: "PATCH", body: { title: value } });
    await queryClient.invalidateQueries({ queryKey: keys.conversations });
    await queryClient.invalidateQueries({ queryKey: keys.conversation(conversation.id) });
  };

  const remove = async () => {
    if (!window.confirm(t("nav.confirmDelete", { title: label }))) return;
    turns.stop(conversation.id);
    await api(`/api/v1/conversations/${conversation.id}`, { method: "DELETE" });
    queryClient.setQueryData<ConversationList>(keys.conversations, (list) =>
      list ? { items: list.items.filter((c) => c.id !== conversation.id) } : list,
    );
    queryClient.removeQueries({ queryKey: keys.conversation(conversation.id) });
    if (active) navigate("/");
  };

  if (editing) {
    return (
      <li>
        <form className="nav-rename" onSubmit={(event) => void rename(event)}>
          <label className="sr-only" htmlFor={`rename-${conversation.id}`}>
            {t("nav.renameLabel")}
          </label>
          <input
            id={`rename-${conversation.id}`}
            value={title}
            maxLength={200}
            autoFocus
            onChange={(event) => setTitle(event.target.value)}
            onBlur={(event) => void rename(event)}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                setTitle(conversation.title);
                setEditing(false);
              }
            }}
          />
        </form>
      </li>
    );
  }

  return (
    <li className="nav-conv">
      <NavLink to={`/c/${conversation.id}`} className="nav-item" onClick={onNavigate}>
        <IconMessage size={16} aria-hidden />
        <span className="ellipsis">{label}</span>
        {running ? <span className="live-dot" aria-hidden /> : null}
      </NavLink>
      <span className="nav-actions">
        <button
          type="button"
          className="icon-btn xs"
          aria-label={`${t("nav.rename")}: ${label}`}
          title={t("nav.rename")}
          onClick={() => {
            setTitle(conversation.title || label);
            setEditing(true);
          }}
        >
          <IconPencil size={14} aria-hidden />
        </button>
        <button
          type="button"
          className="icon-btn xs"
          aria-label={`${t("nav.delete")}: ${label}`}
          title={t("nav.delete")}
          onClick={() => void remove()}
        >
          <IconTrash size={14} aria-hidden />
        </button>
      </span>
    </li>
  );
}

export function Sidebar({
  open,
  collapsed,
  size,
  onNavigate,
}: {
  open: boolean;
  /** Icons only (from tablet width on); the drawer on phones always shows everything. */
  collapsed: boolean;
  /** The width the person dragged the navigation to (from tablet width on). */
  size: StoredWidth;
  onNavigate: () => void;
}) {
  const { t } = useI18n();
  const conversations = useConversations();
  const me = useMe();
  const groups = groupByDay(conversations.data?.items ?? []);
  const tip = (text: string) => (collapsed ? text : undefined);
  const classes = ["sidebar", open ? "open" : "", collapsed ? "collapsed" : ""].filter(Boolean).join(" ");
  const style = { "--sidebar-w": `${size.width}px` } as CSSProperties;

  return (
    <nav className={classes} aria-label={t("nav.label")} id="sidebar" style={style}>
      <NavLink to="/" end className="btn primary new-chat" title={tip(t("nav.newChat"))} onClick={onNavigate}>
        <IconPlus size={16} aria-hidden />
        <span className="nav-label">{t("nav.newChat")}</span>
      </NavLink>
      <NavLink to="/" end className="nav-item" title={tip(t("nav.start"))} onClick={onNavigate}>
        <IconHome size={16} aria-hidden />
        <span className="nav-label">{t("nav.start")}</span>
      </NavLink>
      <NavLink to="/analyses" className="nav-item" title={tip(t("nav.analyses"))} onClick={onNavigate}>
        <IconChartBar size={16} aria-hidden />
        <span className="nav-label">{t("nav.analyses")}</span>
      </NavLink>
      {me.data?.mail.enabled ? (
        <NavLink to="/mail" className="nav-item" title={tip(t("nav.mail"))} onClick={onNavigate}>
          <IconMail size={16} aria-hidden />
          <span className="nav-label">{t("nav.mail")}</span>
        </NavLink>
      ) : null}
      <h2 className="nav-heading">{t("nav.conversations")}</h2>
      <div className="nav-scroll">
        {conversations.isSuccess && groups.length === 0 ? (
          <p className="nav-empty">{t("nav.empty")}</p>
        ) : null}
        {groups.map((group) => (
          <div key={group.key} className="nav-group">
            <h3>{t(group.key)}</h3>
            <ul>
              {group.items.map((conversation) => (
                <Item key={conversation.id} conversation={conversation} onNavigate={onNavigate} />
              ))}
            </ul>
          </div>
        ))}
      </div>
      <NavLink to="/settings" className="nav-item nav-bottom" title={tip(t("nav.settings"))} onClick={onNavigate}>
        <IconSettings size={16} aria-hidden />
        <span className="nav-label">{t("nav.settings")}</span>
      </NavLink>
      {collapsed ? null : (
        <ResizeHandle edge="right" size={size} label={t("nav.resize")} hint={t("layout.resize.hint")} />
      )}
    </nav>
  );
}
