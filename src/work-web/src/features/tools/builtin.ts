// The tools of the workplace itself (work-bff, `mcp/builtin.py`): the calculation tools and the
// search in attached files, entries of the server list that run in work-bff. work-bff stores German
// titles, as for every server; here are the titles in the language of the page.

import type { MessageKey } from "../../i18n";

export const CALCULATION_ID = "builtin-calculation";
export const FILES_ID = "builtin-files";

const SERVER_TITLES: Record<string, MessageKey> = {
  [CALCULATION_ID]: "tools.calculation",
  [FILES_ID]: "tools.fileSearch",
};

const TOOL_TITLES: Record<string, MessageKey> = {
  calculate: "tools.calculation.calculate",
  date_calculate: "tools.calculation.date_calculate",
  convert_unit: "tools.calculation.convert_unit",
  aggregate_table: "tools.calculation.aggregate_table",
  search_files: "tools.fileSearch.search_files",
};

type Translate = (key: MessageKey) => string;

export function isBuiltin(serverId: string | null): boolean {
  return serverId !== null && serverId in SERVER_TITLES;
}

export function serverTitle(server: { id: string | null; title: string }, t: Translate): string {
  const key = server.id === null ? undefined : SERVER_TITLES[server.id];
  return key ? t(key) : server.title;
}

export function toolTitle(serverId: string | null, tool: { name: string; title: string }, t: Translate): string {
  const key = isBuiltin(serverId) ? TOOL_TITLES[tool.name] : undefined;
  return key ? t(key) : tool.title || tool.name;
}
