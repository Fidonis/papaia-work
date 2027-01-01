import { keepPreviousData, useInfiniteQuery, useQuery, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import { useCallback } from "react";

import { useI18n } from "../i18n";
import { api, quietly, setCsrfToken } from "./client";
import type {
  AccessRequest,
  AdminPreset,
  AdminPresetList,
  AdminServer,
  AdminServerList,
  Analysis,
  AnalysisList,
  CatalogWidgetData,
  CatalogWidgetInfo,
  CatalogWidgetList,
  CentralDebug,
  Conversation,
  ConversationList,
  ConversationSummary,
  Dashboard,
  DebugNotices,
  Frame,
  MailAccountList,
  MailFolderList,
  MailMessage,
  MailPage,
  McpConnection,
  McpServerList,
  Me,
  ModelList,
  OwnDebug,
  OwnPreset,
  OwnPresetDraft,
  OwnPresetList,
  OwnPresetOptions,
  PersonalSettings,
  Project,
  ProjectList,
  PresetDetail,
  PresetList,
  PresetOptions,
  Profile,
  SearchResults,
  Selection,
  Telemetry,
} from "./types";

export const keys = {
  me: ["me"] as const,
  frame: (locale: string) => ["frame", locale] as const,
  profile: ["profile"] as const,
  models: ["models"] as const,
  conversations: ["conversations"] as const,
  // Under `conversations`, so that whatever invalidates the list reaches them as well.
  /** The pages of /c, one list per order. */
  conversationPages: ["conversations", "pages"] as const,
  /** The results of the search over the conversations, one list per query. */
  conversationSearch: ["conversations", "search"] as const,
  /** What /c searches for, kept while the person opens a result and comes back. */
  searchTerm: ["conversation-search-term"] as const,
  conversation: (id: string) => ["conversation", id] as const,
  analyses: ["analyses"] as const,
  projects: ["projects"] as const,
  project: (id: string) => ["projects", id] as const,
  presets: ["presets"] as const,
  preset: (id: string) => ["presets", id] as const,
  adminPresets: ["admin-presets"] as const,
  adminPreset: (id: string) => ["admin-presets", id] as const,
  presetOptions: ["admin-preset-options"] as const,
  telemetry: ["admin-telemetry"] as const,
  centralDebug: ["admin-telemetry", "debug"] as const,
  debugNotices: ["debug"] as const,
  conversationDebug: (id: string) => ["conversation-debug", id] as const,
  ownPresets: ["own-presets"] as const,
  ownPreset: (id: string) => ["own-presets", "preset", id] as const,
  ownPresetOptions: ["own-presets", "options"] as const,
  ownPresetDraft: (source: string) => ["own-presets", "draft", source] as const,
  analysis: (id: string) => ["analysis", id] as const,
  analysisRows: (id: string) => ["analysis-rows", id] as const,
  analysisContext: (id: string) => ["analysis-context", id] as const,
  dashboard: ["dashboard"] as const,
  catalogWidgets: ["catalog-widgets"] as const,
  catalogWidget: (entry: string, widgetId: string) => ["catalog-widget", entry, widgetId] as const,
  mailAccounts: ["mail-accounts"] as const,
  mailFolders: (account: string) => ["mail-folders", account] as const,
  /** All lists of an account, or of one folder. */
  mailMessages: (account: string, folder?: string): readonly string[] =>
    folder ? ["mail-messages", account, folder] : ["mail-messages", account],
  mailMessage: (account: string, folder: string, message: string) =>
    ["mail-message", account, folder, message] as const,
  mcpServers: ["mcp-servers"] as const,
  selection: (conversation: string) => ["mcp-selection", conversation] as const,
  connections: ["mcp-connections"] as const,
  adminServers: ["admin-mcp-servers"] as const,
  adminServer: (id: string) => ["admin-mcp-server", id] as const,
  adminRequests: ["admin-mcp-requests"] as const,
};

export const DEFAULT_SETTINGS: PersonalSettings = {
  locale: "auto",
  theme: "system",
  default_model: null,
  send_on_enter: true,
  show_reasoning: false,
  auto_tools: true,
  notes_enabled: true,
  about_me: "",
  answer_style: "",
};

export function useMe() {
  return useQuery({
    queryKey: keys.me,
    queryFn: async () => {
      const me = await api<Me>("/api/v1/me");
      setCsrfToken(me.csrf_token);
      return me;
    },
    staleTime: 5 * 60_000,
    retry: false,
  });
}

/** The route table of the kit's frame in the page's language (GET /api/v1/frame). */
export function useFrame() {
  const { locale } = useI18n();
  return useQuery({
    queryKey: keys.frame(locale),
    queryFn: () => api<Frame>("/api/v1/frame"),
    staleTime: Infinity,
  });
}

/** Read from the identity provider each time the profile page opens. */
export function useProfile() {
  return useQuery({
    queryKey: keys.profile,
    queryFn: () => api<Profile>("/api/v1/me/profile"),
    staleTime: 0,
    retry: false,
  });
}

export function useModels() {
  return useQuery({
    queryKey: keys.models,
    queryFn: () => api<ModelList>("/api/v1/models"),
    staleTime: 60_000,
  });
}

/** The name persons read for a model id: the model behind an alias, else the id itself. */
export function useModelName(): (model: string) => string {
  const names = useModels().data?.names;
  return (model) => (names && Object.hasOwn(names, model) ? (names[model] ?? model) : model);
}

export function useConversations() {
  return useQuery({
    queryKey: keys.conversations,
    queryFn: () => api<ConversationList>("/api/v1/conversations"),
  });
}

/** Conversations of a page of /c. */
export const CONVERSATION_PAGE = 50;
/** Results of a page of the search. */
export const SEARCH_PAGE = 20;

export interface ConversationOrder {
  sort: "updated" | "title";
  order: "asc" | "desc";
}

/** The pages as one list; a conversation that moved from one page to another shows once. */
function listed<T extends { id: string }>(data: InfiniteData<{ items: T[] }, unknown>): T[] {
  const seen = new Set<string>();
  return data.pages.flatMap((page) =>
    page.items.filter((item) => !seen.has(item.id) && Boolean(seen.add(item.id))),
  );
}

/** Every conversation of the person in one order, a page at a time (the table of /c). */
export function useConversationPages({ sort, order }: ConversationOrder) {
  return useInfiniteQuery({
    queryKey: [...keys.conversationPages, sort, order],
    queryFn: ({ pageParam, signal }) => {
      const params = new URLSearchParams({ sort, order, limit: String(CONVERSATION_PAGE) });
      // Opaque, and without any text of the person: the address is logged.
      if (pageParam) params.set("page_token", pageParam);
      return api<ConversationList>(`/api/v1/conversations?${params.toString()}`, { signal });
    },
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_page_token,
    select: listed,
    // The table stays while another order loads.
    placeholderData: keepPreviousData,
  });
}

/** The conversations that match `query`, a page at a time; nothing is asked for an empty one. */
export function useConversationSearch(query: string) {
  return useInfiniteQuery({
    queryKey: [...keys.conversationSearch, query],
    // The terms travel in the body, never in the address.
    queryFn: ({ pageParam, signal }) =>
      api<SearchResults>("/api/v1/conversations/search", {
        method: "POST",
        body: { query, limit: SEARCH_PAGE, page_token: pageParam },
        signal,
      }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_page_token,
    select: listed,
    enabled: query !== "",
    placeholderData: keepPreviousData,
  });
}

/**
 * The list with `summary` in place of the conversation of the same id, newest first; a
 * conversation the list does not show (one of an analysis or a mailbox) is added only with `add`.
 */
export function withConversation(
  list: ConversationList | undefined,
  summary: ConversationSummary,
  add = false,
): ConversationList | undefined {
  if (!list || (!add && !list.items.some((c) => c.id === summary.id))) return list;
  const items = [summary, ...list.items.filter((c) => c.id !== summary.id)];
  return { items: items.sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at)) };
}

/** The list without the conversation `id`. */
export function withoutConversation(list: ConversationList | undefined, id: string): ConversationList | undefined {
  return list ? { items: list.items.filter((c) => c.id !== id) } : list;
}

export function useConversation(id: string | undefined) {
  return useQuery({
    queryKey: keys.conversation(id ?? ""),
    queryFn: () => api<Conversation>(`/api/v1/conversations/${id}`),
    enabled: Boolean(id),
  });
}

export function useAnalyses() {
  return useQuery({
    queryKey: keys.analyses,
    queryFn: () => api<AnalysisList>("/api/v1/analyses"),
  });
}

export function useAnalysis(id: string | undefined) {
  return useQuery({
    queryKey: keys.analysis(id ?? ""),
    queryFn: () => api<Analysis>(`/api/v1/analyses/${id}`),
    enabled: Boolean(id),
  });
}

export function useMailAccounts(enabled = true) {
  return useQuery({
    queryKey: keys.mailAccounts,
    queryFn: () => api<MailAccountList>("/api/v1/mail/accounts"),
    enabled,
  });
}

/** API path of an account, a folder of it or a message in the folder (ids are opaque). */
export function mailPath(account: string, folder?: string, message?: string): string {
  let path = `/api/v1/mail/accounts/${encodeURIComponent(account)}`;
  if (folder) path += `/folders/${folder}`;
  if (message) path += `/messages/${message}`;
  return path;
}

/** The conversation beside a mailbox; work-bff creates it on first use. */
export function useMailConversation(account: string | undefined) {
  return useQuery({
    queryKey: ["mail-conversation", account ?? ""],
    queryFn: () =>
      api<{ conversation_id: string }>(`${mailPath(account ?? "")}/conversation`, { method: "POST" }),
    enabled: Boolean(account),
    staleTime: Infinity,
  });
}

export function useMailFolders(account: string | undefined) {
  return useQuery({
    queryKey: keys.mailFolders(account ?? ""),
    queryFn: () => api<MailFolderList>(`${mailPath(account ?? "")}/folders`),
    enabled: Boolean(account),
    staleTime: 30_000,
    retry: false,
  });
}

export interface MailFilter {
  page: number;
  unread: boolean;
  q: string;
}

export function useMailMessages(account: string | undefined, folder: string | undefined, filter: MailFilter) {
  return useQuery({
    queryKey: [...keys.mailMessages(account ?? "", folder ?? ""), filter.page, filter.unread, filter.q],
    queryFn: () => {
      const params = new URLSearchParams({ page: String(filter.page) });
      if (filter.unread) params.set("unread", "true");
      if (filter.q) params.set("q", filter.q);
      return api<MailPage>(`${mailPath(account ?? "", folder)}/messages?${params}`);
    },
    enabled: Boolean(account && folder),
    staleTime: 30_000,
    retry: false,
    placeholderData: (previous) => previous,
  });
}

export function useMailMessage(account: string | undefined, folder: string | undefined, message: string | undefined) {
  return useQuery({
    queryKey: keys.mailMessage(account ?? "", folder ?? "", message ?? ""),
    queryFn: () => api<MailMessage>(mailPath(account ?? "", folder, message)),
    enabled: Boolean(account && folder && message),
    staleTime: 5 * 60_000,
    retry: false,
  });
}

/** The person's settings (defaults until /me has loaded). */
export function useSettings(): PersonalSettings {
  const me = useMe();
  return me.data?.settings ?? DEFAULT_SETTINGS;
}

/** Saves a change to the settings and updates the cached /me. */
export function useSaveSettings() {
  const queryClient = useQueryClient();
  return useCallback(
    async (patch: Partial<PersonalSettings>) => {
      const settings = await api<PersonalSettings>("/api/v1/me/settings", {
        method: "PATCH",
        body: patch,
      });
      queryClient.setQueryData<Me>(keys.me, (old) => (old ? { ...old, settings } : old));
      return settings;
    },
    [queryClient],
  );
}

export function useDashboard() {
  return useQuery({
    queryKey: keys.dashboard,
    queryFn: () => api<Dashboard>("/api/v1/me/dashboard"),
    staleTime: 5 * 60_000,
  });
}

/** The catalogue widgets the person has; no module is asked for this list. An open page reads it
 * again every minute, so a widget work-bff no longer offers (a paused or blocked server) is gone
 * from it within that time, whatever the widget's `refresh`. */
export function useCatalogWidgets(enabled = true) {
  return useQuery({
    queryKey: keys.catalogWidgets,
    queryFn: () => api<CatalogWidgetList>("/api/v1/me/widgets"),
    enabled,
    staleTime: 60_000,
    refetchInterval: 60_000,
    retry: false,
  });
}

/** The data of one catalogue widget, read again after its `refresh` time (at least a minute);
 * after a module did not answer, after a minute. */
export function useCatalogWidgetData(info: CatalogWidgetInfo | undefined) {
  const entry = info?.entry ?? "";
  const widgetId = info?.widget_id ?? "";
  const refresh = Math.max(60, info?.refresh ?? 60) * 1000;
  return useQuery({
    queryKey: keys.catalogWidget(entry, widgetId),
    queryFn: () =>
      api<CatalogWidgetData>(`/api/v1/me/widgets/${encodeURIComponent(entry)}/${encodeURIComponent(widgetId)}`),
    enabled: Boolean(info),
    staleTime: refresh,
    refetchInterval: (query) => (query.state.data?.state === "error" ? 60_000 : refresh),
    retry: false,
  });
}

// --- MCP servers (concept W2) -------------------------------------------------------------

/** The approved servers the person may use, with their state. */
export function useMcpServers(enabled = true) {
  return useQuery({
    queryKey: keys.mcpServers,
    queryFn: () => api<McpServerList>("/api/v1/mcp/servers"),
    enabled,
    staleTime: 60_000,
    retry: false,
  });
}

/** The servers switched on in a conversation. */
export function useSelection(conversationId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: keys.selection(conversationId ?? ""),
    queryFn: () => api<Selection>(`/api/v1/conversations/${conversationId}/servers`),
    enabled: enabled && Boolean(conversationId),
    retry: false,
  });
}

export function useConnections(enabled = true) {
  return useQuery({
    queryKey: keys.connections,
    queryFn: async () => (await api<{ items: McpConnection[] }>("/api/v1/mcp/connections")).items,
    enabled,
  });
}

export function useAdminServers() {
  return useQuery({
    queryKey: keys.adminServers,
    queryFn: () => api<AdminServerList>("/api/v1/admin/mcp/servers"),
  });
}

export function useAdminServer(id: string | undefined) {
  return useQuery({
    queryKey: keys.adminServer(id ?? ""),
    queryFn: () => api<AdminServer>(`/api/v1/admin/mcp/servers/${id}`),
    enabled: Boolean(id),
  });
}

export function useAccessRequests() {
  return useQuery({
    queryKey: keys.adminRequests,
    queryFn: async () => (await api<{ items: AccessRequest[] }>("/api/v1/admin/mcp/requests")).items,
  });
}

/** The presets the person may start a conversation with. */
export function usePresets() {
  return useQuery({
    queryKey: keys.presets,
    queryFn: () => api<PresetList>("/api/v1/presets"),
  });
}

/** The person's own presets; also while they are switched off. */
export function useProjects() {
  return useQuery({
    queryKey: keys.projects,
    queryFn: () => api<ProjectList>("/api/v1/projects"),
  });
}

export function useProject(id: string | undefined) {
  return useQuery({
    queryKey: keys.project(id ?? ""),
    queryFn: () => api<Project>(`/api/v1/projects/${encodeURIComponent(id ?? "")}`),
    enabled: Boolean(id),
  });
}

export function useOwnPresets() {
  return useQuery({
    queryKey: keys.ownPresets,
    queryFn: () => api<OwnPresetList>("/api/v1/own-presets"),
  });
}

export function useOwnPreset(id: string | undefined) {
  return useQuery({
    queryKey: keys.ownPreset(id ?? ""),
    queryFn: () => api<OwnPreset>(`/api/v1/own-presets/${encodeURIComponent(id ?? "")}`),
    enabled: Boolean(id),
  });
}

export function useOwnPresetOptions(enabled: boolean) {
  return useQuery({
    queryKey: keys.ownPresetOptions,
    queryFn: () => api<OwnPresetOptions>("/api/v1/own-presets/options"),
    enabled,
  });
}

/** What a new preset starts from (`copy=<id>` or `conversation=<id>`, with the language). */
export function useOwnPresetDraft(source: string | undefined) {
  return useQuery({
    queryKey: keys.ownPresetDraft(source ?? ""),
    queryFn: () => api<OwnPresetDraft>(`/api/v1/own-presets/draft?${source ?? ""}`),
    enabled: Boolean(source),
    // The settings it is made of may have changed since the last visit.
    gcTime: 0,
  });
}

export function usePreset(id: string) {
  return useQuery({
    queryKey: keys.preset(id),
    queryFn: () => api<PresetDetail>(`/api/v1/presets/${encodeURIComponent(id)}`),
  });
}

export function useAdminPresets(enabled: boolean) {
  return useQuery({
    queryKey: keys.adminPresets,
    queryFn: () => api<AdminPresetList>("/api/v1/admin/presets"),
    enabled,
  });
}

export function useAdminPreset(id: string | undefined) {
  return useQuery({
    queryKey: keys.adminPreset(id ?? ""),
    queryFn: () => api<AdminPreset>(`/api/v1/admin/presets/${encodeURIComponent(id ?? "")}`),
    enabled: Boolean(id),
  });
}

export function useTelemetry(enabled: boolean) {
  return useQuery({
    queryKey: keys.telemetry,
    queryFn: () => api<Telemetry>("/api/v1/admin/telemetry"),
    enabled,
  });
}

/** How often an open page looks whether debug has begun or ended. */
export const NOTICES_MS = 30_000;

/**
 * The notices of debug. Read again every 30 seconds while the page is visible, and as soon as it
 * is visible again. What was read last stands while work-bff does not answer.
 */
export function useDebugNotices() {
  const there = Boolean(useMe().data?.debug);
  return useQuery({
    queryKey: keys.debugNotices,
    queryFn: () => quietly<DebugNotices>("/api/v1/debug"),
    enabled: there,
    staleTime: 0,
    refetchInterval: NOTICES_MS,
    refetchOnWindowFocus: "always",
  });
}

export function useConversationDebug(id: string) {
  const there = Boolean(useMe().data?.debug);
  return useQuery({
    queryKey: keys.conversationDebug(id),
    queryFn: () => quietly<OwnDebug>(`/api/v1/conversations/${id}/debug`),
    enabled: there,
    staleTime: 0,
    // While it is on: it may end in another window or with the mode of the installation.
    refetchInterval: (query) => (query.state.data?.active ? NOTICES_MS : false),
    retry: false,
  });
}

export function useCentralDebug() {
  return useQuery({
    queryKey: keys.centralDebug,
    queryFn: () => api<CentralDebug>("/api/v1/admin/telemetry/debug"),
  });
}

export function usePresetOptions(enabled: boolean) {
  return useQuery({
    queryKey: keys.presetOptions,
    queryFn: () => api<PresetOptions>("/api/v1/admin/presets/options"),
    enabled,
  });
}
