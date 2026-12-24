// The calculation tools of the workplace (work-bff, `mcp/builtin.py`): an entry of the server list
// that runs in work-bff itself. work-bff stores German titles, as for every server; here are the
// titles in the language of the page.

import type { MessageKey } from "../../i18n";

export const CALCULATION_ID = "builtin-calculation";

const TOOL_TITLES: Record<string, MessageKey> = {
  calculate: "tools.calculation.calculate",
  date_calculate: "tools.calculation.date_calculate",
  convert_unit: "tools.calculation.convert_unit",
  aggregate_table: "tools.calculation.aggregate_table",
};

type Translate = (key: MessageKey) => string;

export function isBuiltin(serverId: string | null): boolean {
  return serverId === CALCULATION_ID;
}

export function serverTitle(server: { id: string | null; title: string }, t: Translate): string {
  return isBuiltin(server.id) ? t("tools.calculation") : server.title;
}

export function toolTitle(serverId: string | null, tool: { name: string; title: string }, t: Translate): string {
  const key = isBuiltin(serverId) ? TOOL_TITLES[tool.name] : undefined;
  return key ? t(key) : tool.title || tool.name;
}
