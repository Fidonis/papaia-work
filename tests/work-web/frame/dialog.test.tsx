import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState, type ReactNode } from "react";

import { ConfirmDialog, DestructiveDialog, DiscardDialog } from "@/frame/dialog";
import { I18nProvider } from "@/i18n";

function Opener({ dialog }: { dialog: (close: () => void) => ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Öffnen
      </button>
      {open ? dialog(() => setOpen(false)) : null}
    </>
  );
}

function show(dialog: (close: () => void) => ReactNode) {
  render(
    <I18nProvider locale="de">
      <Opener dialog={dialog} />
    </I18nProvider>,
  );
}

describe("the dialogs of pattern 5", () => {
  it("asks before deleting, with the focus on Abbrechen, and gives it back on Escape", async () => {
    const onDelete = vi.fn();
    show((close) => <DestructiveDialog id="d" object="Bericht" modal onCancel={close} onDelete={onDelete} />);
    const opener = screen.getByRole("button", { name: "Öffnen" });
    await userEvent.click(opener);
    const dialog = screen.getByRole("dialog", { name: "„Bericht“ löschen?" });
    expect(dialog).toHaveClass("pk-dialog");
    expect(dialog).toHaveAccessibleDescription("„Bericht“ wird endgültig gelöscht.");
    expect(screen.getByRole("button", { name: "Abbrechen" })).toHaveFocus();
    expect(screen.getByRole("button", { name: "Abbrechen" })).toHaveAttribute("autofocus");
    expect(screen.getByRole("button", { name: "Löschen" })).toHaveAttribute("data-pk-variant", "danger");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onDelete).not.toHaveBeenCalled();
    expect(opener).toHaveFocus();
  });

  it("deletes on Löschen and returns the focus after it closed", async () => {
    let closeIt = () => undefined as void;
    const onDelete = vi.fn(() => closeIt());
    show((close) => {
      closeIt = close;
      return <DestructiveDialog id="d" object="Bericht" modal onCancel={close} onDelete={onDelete} />;
    });
    await userEvent.click(screen.getByRole("button", { name: "Öffnen" }));
    await userEvent.click(screen.getByRole("button", { name: "Löschen" }));
    expect(onDelete).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "Öffnen" })).toHaveFocus();
  });

  it("confirms with the page's own words", async () => {
    const onConfirm = vi.fn();
    show((close) => (
      <ConfirmDialog id="c" title="Startseite zurücksetzen?" confirm="Zurücksetzen" danger onCancel={close} onConfirm={onConfirm} />
    ));
    await userEvent.click(screen.getByRole("button", { name: "Öffnen" }));
    expect(screen.getByRole("dialog", { name: "Startseite zurücksetzen?" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Abbrechen" })).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: "Zurücksetzen" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("asks before throwing away changes, in the kit's words", async () => {
    const onDiscard = vi.fn();
    show((close) => <DiscardDialog id="x" onKeep={close} onDiscard={onDiscard} />);
    await userEvent.click(screen.getByRole("button", { name: "Öffnen" }));
    const dialog = screen.getByRole("dialog", { name: "Änderungen verwerfen?" });
    expect(dialog).toHaveAccessibleDescription("Ihre Änderungen auf dieser Seite gehen verloren.");
    expect(screen.getByRole("button", { name: "Weiter bearbeiten" })).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: "Verwerfen" }));
    expect(onDiscard).toHaveBeenCalledTimes(1);
  });
});
