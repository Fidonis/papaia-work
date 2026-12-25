import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";

import { keys } from "@/api/queries";
import type { ModelList } from "@/api/types";
import { ModelSelect } from "@/features/chat/ModelSelect";
import { I18nProvider } from "@/i18n";

const MODELS: ModelList = {
  models: ["papaia-chat", "papaia-structured"],
  default: "papaia-structured",
  route_classes: { "papaia-chat": "internal", "papaia-structured": "professional_secret" },
  text_class: "confidential",
  mail_class: "professional_secret",
};

function setup(props: { value?: string | null; dataClass?: string | null }, models: ModelList = MODELS) {
  const client = new QueryClient();
  client.setQueryData(keys.models, models);
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale="de">
        <ModelSelect value={props.value ?? null} onChange={() => undefined} dataClass={props.dataClass} />
      </I18nProvider>
    </QueryClientProvider>,
  );
}

function option(name: RegExp): HTMLOptionElement {
  return screen.getByRole("option", { name }) as HTMLOptionElement;
}

describe("ModelSelect and data classes", () => {
  it("marks a model whose route is below the class of what a person types", () => {
    setup({});
    expect(option(/^papaia-chat/)).toBeDisabled();
    expect(option(/^papaia-chat/)).toHaveTextContent("papaia-chat (nicht für diese Daten freigegeben)");
    expect(option(/^papaia-structured/)).toBeEnabled();
    expect(option(/^papaia-structured/)).toHaveTextContent(/^papaia-structured$/);
  });

  it("follows the class of the conversation", () => {
    setup({ dataClass: "internal" });
    expect(option(/^papaia-chat/)).toBeEnabled();
    expect(option(/^papaia-chat/)).toHaveTextContent(/^papaia-chat$/);
  });

  it("keeps the chosen model selectable and offers every model without route classes", () => {
    setup({ value: "papaia-chat", dataClass: "special" });
    expect(option(/^papaia-chat/)).toBeEnabled();
    expect(option(/^papaia-chat/)).toHaveTextContent("nicht für diese Daten freigegeben");
  });

  it("shows the name of the model behind an alias, also where it cannot be chosen", () => {
    setup({}, { ...MODELS, names: { "papaia-chat": "model-one" } });
    expect(option(/^model-one/)).toHaveTextContent("model-one (nicht für diese Daten freigegeben)");
    expect(option(/^model-one/)).toHaveValue("papaia-chat");
    expect(option(/^papaia-structured/)).toBeEnabled();
  });

  it("offers every model where the catalogue names no route class", () => {
    setup({ dataClass: "professional_secret" }, { ...MODELS, route_classes: {} });
    expect(option(/^papaia-chat/)).toBeEnabled();
    expect(option(/^papaia-structured/)).toBeEnabled();
  });
});
