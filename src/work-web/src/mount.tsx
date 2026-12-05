// Mounting the front end into the document work-bff wrote. work-bff writes the kit's frame
// around every page and puts the mount point into its main region
// (src/work-bff/work_bff/frame/documents.py). The state "not found" has none; the specimen page
// has a hidden element for the front end's sections of it instead.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";

import { App } from "./App";
import { ApiError } from "./api/client";
import { SpecimenParts } from "./frame/SpecimenParts";
import { I18nProvider } from "./i18n";

export const MOUNT_ID = "work-root";
export const SPECIMEN_ID = "work-specimen";

/** A mounted front end; `unmount` takes its tree and its cached queries away again. */
export interface Mounted {
  unmount: () => void;
}

/** The cache of one mounted front end: queries live as long as the tree that asked for them. */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        refetchOnWindowFocus: false,
        retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
      },
    },
  });
}

/** Mounts into the document's mount point; null where the page has none. */
export function mountWork(doc: Document = document): Mounted | null {
  const specimen = doc.getElementById(SPECIMEN_ID);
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
    return { unmount: () => tree.unmount() };
  }
  const root = doc.getElementById(MOUNT_ID);
  if (!root) return null;
  const queryClient = createQueryClient();
  const tree = createRoot(root);
  tree.render(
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
  return {
    unmount: () => {
      tree.unmount();
      queryClient.clear();
    },
  };
}
