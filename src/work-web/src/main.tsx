import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/layout.css";
import "./styles/chat.css";
import "./styles/analysis.css";
import "./styles/mail.css";
import "./styles/pages.css";
import "./styles/start.css";
import "./styles/tools.css";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";

import { App } from "./App";
import { ApiError } from "./api/client";
import { SpecimenParts } from "./frame/SpecimenParts";
import { I18nProvider } from "./i18n";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
    },
  },
});

// work-bff writes the kit's frame around every page and puts the mount point into its main
// region (src/work-bff/work_bff/frame/documents.py). The state "not found" has none; the
// specimen page has a hidden element for the front end's sections of it instead.
const MOUNT_ID = "work-root";
const SPECIMEN_ID = "work-specimen";

const root = document.getElementById(MOUNT_ID);
const specimen = document.getElementById(SPECIMEN_ID);
if (specimen) {
  // At once, before the page has loaded: the kit's browser check reads the page then.
  const tree = createRoot(specimen);
  flushSync(() =>
    tree.render(
      <StrictMode>
        <I18nProvider>
          <SpecimenParts />
        </I18nProvider>
      </StrictMode>,
    ),
  );
} else if (root) {
  createRoot(root).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <I18nProvider>
          <BrowserRouter>
            <App />
          </BrowserRouter>
        </I18nProvider>
      </QueryClientProvider>
    </StrictMode>,
  );
}
