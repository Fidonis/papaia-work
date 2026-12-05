import "@testing-library/jest-dom/vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";

import { Badge, Button, Check, Field, IconButton, Notice } from "@/frame/controls";
import { I18nProvider } from "@/i18n";

function inGerman(children: ReactNode) {
  return render(<I18nProvider locale="de">{children}</I18nProvider>);
}

describe("Button", () => {
  it("is the kit's secondary button and never submits by accident", () => {
    render(
      <form>
        <Button>Abbrechen</Button>
      </form>,
    );
    const button = screen.getByRole("button", { name: "Abbrechen" });
    expect(button).toHaveClass("pk-btn");
    expect(button).toHaveAttribute("type", "button");
    expect(button).toHaveAttribute("data-pk-variant", "secondary");
    expect(button).not.toHaveAttribute("data-pk-size");
  });

  it("takes the variant, the small size, a symbol before the label and own classes", () => {
    const { container } = render(
      <Button variant="primary" size="sm" icon="send" type="submit" className="mail-new">
        Senden
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Senden" });
    expect(button).toHaveAttribute("type", "submit");
    expect(button).toHaveAttribute("data-pk-variant", "primary");
    expect(button).toHaveAttribute("data-pk-size", "sm");
    expect(button).toHaveClass("pk-btn", "mail-new");
    const symbol = container.querySelector("svg.pk-icon");
    expect(symbol).toHaveAttribute("data-pk-symbol", "send");
    expect(button.firstChild).toBe(symbol);
  });

  it("is not pressable while disabled or busy, and says it is busy", async () => {
    const pressed = vi.fn();
    render(
      <>
        <Button disabled onClick={pressed}>
          Speichern
        </Button>
        <Button busy onClick={pressed}>
          Prüfen
        </Button>
      </>,
    );
    const busy = screen.getByRole("button", { name: "Prüfen" });
    expect(screen.getByRole("button", { name: "Speichern" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Speichern" })).not.toHaveAttribute("aria-busy");
    expect(busy).toBeDisabled();
    expect(busy).toHaveAttribute("aria-busy", "true");
    await userEvent.click(busy);
    expect(pressed).not.toHaveBeenCalled();
  });
});

describe("IconButton", () => {
  it("is named by its label and shows only the symbol", () => {
    const { container } = render(<IconButton label="Schließen" icon="close" title="Schließen" />);
    const button = screen.getByRole("button", { name: "Schließen" });
    expect(button).toHaveAttribute("data-pk-icon-only", "");
    expect(button).toHaveAttribute("data-pk-variant", "ghost");
    expect(button).toHaveAttribute("data-pk-size", "sm");
    expect(button).toHaveTextContent("");
    expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
  });

  it("can be disabled", () => {
    render(<IconButton label="Neu erzeugen" icon="refresh-cw" disabled />);
    expect(screen.getByRole("button", { name: "Neu erzeugen" })).toBeDisabled();
  });
});

describe("Field", () => {
  it("ties the label to the control", () => {
    inGerman(<Field label="Betreff">{(control) => <input {...control} />}</Field>);
    const input = screen.getByRole("textbox", { name: "Betreff" });
    expect(input.closest("div")).toHaveClass("pk-field");
    expect(input).not.toHaveAttribute("aria-describedby");
    expect(input).not.toBeRequired();
    expect(input).not.toHaveAttribute("aria-invalid");
  });

  it("marks a required field in the name and on the control", () => {
    inGerman(<Field label="Neuer Titel" required>{(control) => <input {...control} />}</Field>);
    const input = screen.getByRole("textbox", { name: "Neuer Titel (Pflicht)" });
    expect(input).toBeRequired();
    expect(input).toHaveAttribute("aria-required", "true");
  });

  it("says required in English too", () => {
    render(
      <I18nProvider locale="en">
        <Field label="New title" required>
          {(control) => <input {...control} />}
        </Field>
      </I18nProvider>,
    );
    expect(screen.getByRole("textbox", { name: "New title (required)" })).toBeRequired();
  });

  it("links the hint, and the error before it, and marks the control invalid", () => {
    inGerman(
      <Field id="to" label="An" hint="Mehrere Adressen mit Komma trennen." error="Die Adresse fehlt.">
        {(control) => <input {...control} />}
      </Field>,
    );
    const input = screen.getByRole("textbox", { name: "An" });
    expect(input).toHaveAttribute("id", "to");
    expect(input).toHaveAttribute("aria-describedby", "to-error to-hint");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAccessibleDescription("Die Adresse fehlt. Mehrere Adressen mit Komma trennen.");
    expect(screen.getByText("Die Adresse fehlt.")).toHaveClass("pk-field-error");
  });

  it("works for selects and text areas", () => {
    inGerman(
      <>
        <Field label="Ordner" hint="Der Posteingang, wenn keiner gewählt ist.">
          {(control) => (
            <select {...control}>
              <option>Posteingang</option>
            </select>
          )}
        </Field>
        <Field label="Text">{(control) => <textarea {...control} />}</Field>
      </>,
    );
    expect(screen.getByRole("combobox", { name: "Ordner" })).toHaveAccessibleDescription(
      "Der Posteingang, wenn keiner gewählt ist.",
    );
    expect(screen.getByRole("textbox", { name: "Text" }).tagName).toBe("TEXTAREA");
  });
});

describe("Check", () => {
  it("puts the box inside its label and links the hint", async () => {
    const changed = vi.fn();
    render(<Check label="Nur ungelesene" hint="Gilt für diese Liste." checked={false} onChange={changed} />);
    const box = screen.getByRole("checkbox", { name: "Nur ungelesene" });
    expect(box.parentElement?.tagName).toBe("LABEL");
    expect(box.closest("div")).toHaveClass("pk-field");
    expect(box).toHaveAccessibleDescription("Gilt für diese Liste.");
    await userEvent.click(box);
    expect(changed).toHaveBeenCalledOnce();
  });

  it("can be announced as a switch and disabled", () => {
    render(<Check role="switch" label="Senden mit Enter" checked readOnly disabled />);
    const toggle = screen.getByRole("switch", { name: "Senden mit Enter" });
    expect(toggle).toBeChecked();
    expect(toggle).toBeDisabled();
    expect(toggle).not.toHaveAttribute("aria-describedby");
  });
});

describe("Notice", () => {
  it("announces an error at once, with the tone's symbol before the text", () => {
    const { container } = render(<Notice tone="error">Die Liste konnte nicht geladen werden.</Notice>);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveClass("pk-alert");
    expect(alert).toHaveAttribute("data-pk-tone", "error");
    expect(container.querySelector("svg")).toHaveAttribute("data-pk-symbol", "circle-x");
    expect(screen.getByText("Die Liste konnte nicht geladen werden.")).toHaveClass("pk-message-text");
  });

  it.each([
    ["info", "info"],
    ["success", "circle-check"],
    ["warning", "warning"],
  ] as const)("says a %s note politely with the symbol %s", (tone, symbol) => {
    const { container } = render(<Notice tone={tone}>Hinweis</Notice>);
    expect(screen.getByRole("status")).toHaveAttribute("data-pk-tone", tone);
    expect(container.querySelector("svg")).toHaveAttribute("data-pk-symbol", symbol);
  });

  it("keeps a result line polite also in red, and shows its buttons after the text", () => {
    render(
      <Notice tone="error" role="status" action={<Button size="sm">Erneut versuchen</Button>}>
        Nicht gespeichert.
      </Notice>,
    );
    const status = screen.getByRole("status");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(status.lastElementChild).toBe(screen.getByRole("button", { name: "Erneut versuchen" }));
  });
});

describe("Badge", () => {
  it("is neutral unless told otherwise and keeps its words", () => {
    render(
      <>
        <Badge>Entwurf</Badge>
        <Badge tone="success" icon="circle-check" className="hide-narrow" title="geprüft">
          bestätigt
        </Badge>
      </>,
    );
    expect(screen.getByText("Entwurf")).toHaveAttribute("data-pk-tone", "neutral");
    const badge = screen.getByText("bestätigt");
    expect(badge).toHaveClass("pk-badge", "hide-narrow");
    expect(badge).toHaveAttribute("data-pk-tone", "success");
    expect(badge).toHaveAttribute("title", "geprüft");
    expect(badge.querySelector("svg")).toHaveAttribute("data-pk-symbol", "circle-check");
  });
});
