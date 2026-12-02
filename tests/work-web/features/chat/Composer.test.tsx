import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { I18nProvider } from "@/i18n";
import { Composer } from "@/features/chat/Composer";

function setup(sendOnEnter: boolean) {
  const onSend = vi.fn();
  render(
    <I18nProvider locale="de">
      <Composer partnerName="papaia" busy={false} onSend={onSend} onStop={() => undefined} sendOnEnter={sendOnEnter} />
    </I18nProvider>,
  );
  return { onSend, box: screen.getByRole("textbox") };
}

describe("Composer", () => {
  it("offers the choice of the conversation partner below the input", () => {
    render(
      <I18nProvider locale="de">
        <Composer
          partnerName="papaia"
          busy={false}
          onSend={() => undefined}
          onStop={() => undefined}
          partner={
            <label>
              Modell
              <select defaultValue="chat-small">
                <option>chat-large</option>
                <option>chat-small</option>
              </select>
            </label>
          }
        />
      </I18nProvider>,
    );
    const form = screen.getByRole("textbox").closest("form");
    const choice = screen.getByRole("combobox", { name: "Modell" });
    expect(choice.closest("form")).toBe(form);
    expect(choice).toHaveValue("chat-small");
    expect(screen.getByText("papaia · arbeitet mit Ihnen im Gespräch")).toBeInTheDocument();
  });

  it("sends with Enter by default", async () => {
    const { onSend, box } = setup(true);
    await userEvent.type(box, "Hallo{Enter}");
    expect(onSend).toHaveBeenCalledWith("Hallo");
  });

  it("sends with Ctrl+Enter when Enter should add a line", async () => {
    const { onSend, box } = setup(false);
    await userEvent.type(box, "Zeile 1{Enter}Zeile 2");
    expect(onSend).not.toHaveBeenCalled();
    expect(box).toHaveValue("Zeile 1\nZeile 2");
    await userEvent.type(box, "{Control>}{Enter}{/Control}");
    expect(onSend).toHaveBeenCalledWith("Zeile 1\nZeile 2");
  });
});
