// The retention period in the workplace: stated only while there is one, and what goes within
// a week is marked.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";

import { DEFAULT_SETTINGS, keys } from "@/api/queries";
import type { Me } from "@/api/types";
import { DeletionMark, RetentionNote } from "@/features/chat/Retention";
import { I18nProvider, type Locale } from "@/i18n";

function show(retention_days: number, at: string | null, locale: Locale = "de") {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.me, { settings: DEFAULT_SETTINGS, retention_days } as Me);
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider locale={locale}>
        <RetentionNote />
        <DeletionMark at={at} />
      </I18nProvider>
    </QueryClientProvider>,
  );
}

const inDays = (days: number) => new Date(Date.now() + days * 24 * 60 * 60 * 1000).toISOString();

describe("the retention period", () => {
  it("is stated and marks what goes within a week", () => {
    show(30, inDays(6));
    expect(screen.getByText(/Aufbewahrungsdauer in Tagen: 30/)).toBeInTheDocument();
    expect(screen.getByText(/Löschung ab/)).toBeInTheDocument();
  });

  it("marks nothing that goes later", () => {
    show(30, inDays(9), "en");
    expect(screen.getByText(/Retention period in days: 30/)).toBeInTheDocument();
    expect(screen.queryByText(/Deletion from/)).not.toBeInTheDocument();
  });

  it("says nothing while there is none", () => {
    const { container } = show(0, null);
    expect(container).toBeEmptyDOMElement();
  });
});
