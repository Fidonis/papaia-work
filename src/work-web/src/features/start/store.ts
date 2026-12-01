// Saving the start page: the whole layout at once, kept in the query cache.

import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { api } from "../../api/client";
import { keys } from "../../api/queries";
import type { Dashboard, Widget, WidgetType } from "../../api/types";
import { MAX_WIDGETS } from "./grid";
import { createWidget } from "./kinds";

export function useSaveDashboard() {
  const queryClient = useQueryClient();
  return useCallback(
    async (widgets: Widget[]) => {
      const previous = queryClient.getQueryData<Dashboard>(keys.dashboard);
      // Shown at once; put back when work-bff refuses it.
      queryClient.setQueryData<Dashboard>(keys.dashboard, { widgets, customized: true });
      try {
        const saved = await api<Dashboard>("/api/v1/me/dashboard", { method: "PUT", body: { widgets } });
        queryClient.setQueryData<Dashboard>(keys.dashboard, saved);
        return saved;
      } catch (error) {
        queryClient.setQueryData<Dashboard | undefined>(keys.dashboard, previous);
        throw error;
      }
    },
    [queryClient],
  );
}

export function useResetDashboard() {
  const queryClient = useQueryClient();
  return useCallback(async () => {
    const saved = await api<Dashboard>("/api/v1/me/dashboard", { method: "DELETE" });
    queryClient.setQueryData<Dashboard>(keys.dashboard, saved);
    return saved;
  }, [queryClient]);
}

export type PinResult = "pinned" | "already" | "full";

/** Pins an analysis to the start page, unless a widget already shows it. */
export function usePinAnalysis() {
  const queryClient = useQueryClient();
  const save = useSaveDashboard();
  return useCallback(
    async (analysisId: string): Promise<PinResult> => {
      const current = await queryClient.fetchQuery({
        queryKey: keys.dashboard,
        queryFn: () => api<Dashboard>("/api/v1/me/dashboard"),
        staleTime: 0,
      });
      if (current.widgets.some((w) => w.type === "analysis" && w.analysis_id === analysisId)) {
        return "already";
      }
      if (current.widgets.length >= MAX_WIDGETS) return "full";
      const type: WidgetType = "analysis";
      const widget = createWidget(type, current.widgets, { analysis_id: analysisId });
      await save([...current.widgets, widget]);
      return "pinned";
    },
    [queryClient, save],
  );
}
