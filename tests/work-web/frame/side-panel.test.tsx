import { render } from "@testing-library/react";

import { Composer } from "@/features/chat/Composer";
import { SidePanel, Split, SplitMain } from "@/frame/side-panel";
import { I18nProvider } from "@/i18n";

import { fixture, shape, shapeOf, type Shape } from "./markup";

// The kit's macros split, split_main, side_panel and composer for the conversation beside an
// analysis (tests/work-bff/test_side_panel_markup.py writes the fixture from the pinned kit).
const KIT = fixture("side-panel.de.html");

// What the front end does differently on purpose: the form is sent by React, not to an address
// with the session's token, and React keeps its own keys (Enter or Ctrl+Enter, a personal
// setting) instead of the kit's data-pk-send-on-enter; the field's hint says which key sends.
// "Senden" waits for text. The note is the module's own content: its words count, not how they
// are wrapped.
const FORM_ONLY = ["method", "action", "data-pk-send-on-enter", "name", "disabled"];

function text(nodes: Shape[]): string {
  return nodes.map((node) => (typeof node === "string" ? node : text(node.children))).join(" ");
}

function withoutFormParts(nodes: Shape[]): Shape[] {
  return nodes
    .filter((node) => typeof node === "string" || !(node.tag === "input" && node.attrs.type === "hidden"))
    .map((node) => {
      if (typeof node === "string") return node;
      if (node.attrs.id === "composer-input-hint") return { ...node, children: [] };
      if (node.attrs.class === "pk-composer-note") return { ...node, children: [text(node.children)] };
      return { ...node, children: withoutFormParts(node.children) };
    });
}

function written(): Shape[] {
  const { container } = render(
    <I18nProvider locale="de">
      <Split area="analysis">
        <SplitMain>
          <section className="canvas" />
        </SplitMain>
        <SidePanel id="analysis-conv" title="Gespräch mit papaia">
          <div className="pk-side-panel-body" />
          <div className="pk-side-panel-foot">
            <Composer
              partnerName="papaia"
              busy={false}
              onSend={() => undefined}
              onStop={() => undefined}
              toolbar={<span className="tools-menu" />}
            />
          </div>
        </SidePanel>
      </Split>
    </I18nProvider>,
  );
  return withoutFormParts(shape(container, FORM_ONLY));
}

describe("the conversation beside a view", () => {
  it("is the kit's split view, side panel and composer", () => {
    const kit = withoutFormParts(shapeOf(KIT, FORM_ONLY));
    expect(written()).toEqual(kit);
  });

  it("starts as the kit's script expects: open where there is room, the launcher not expanded", () => {
    const { container } = render(
      <I18nProvider locale="de">
        <Split area="mail">
          <SplitMain />
          <SidePanel id="mail-conv" title="Gespräch mit papaia">
            <div className="pk-side-panel-body" />
          </SidePanel>
        </Split>
      </I18nProvider>,
    );
    const split = container.querySelector(".pk-split")!;
    expect(split).toHaveAttribute("data-pk-side", "auto");
    expect(split).not.toHaveAttribute("style");
    expect(container.querySelector("[data-pk-side-open]")).toHaveAttribute("aria-expanded", "false");
    expect(container.querySelector(".pk-side-resize")).toHaveAttribute("aria-valuenow", "416");
  });
});
