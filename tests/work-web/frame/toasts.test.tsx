import { act, render, screen } from "@testing-library/react";

import type { Tone } from "@/frame/controls";
import { TOAST_MS, ToastProvider, useToast } from "@/frame/toasts";
import { I18nProvider } from "@/i18n";

const REGION = `<div id="pk-toasts"><div role="status"><span data-pk-announce></span></div><div role="alert"></div></div>`;

/** Buttons that show the toasts a test needs. */
function Trigger({ toasts }: { toasts: [Tone, string][] }) {
  const show = useToast();
  return (
    <>
      {toasts.map(([tone, text]) => (
        <button key={text} type="button" onClick={() => show(tone, text)}>
          {`show ${text}`}
        </button>
      ))}
    </>
  );
}

function trigger(text: string) {
  act(() => screen.getByRole("button", { name: `show ${text}` }).click());
}

function mount(toasts: [Tone, string][]) {
  document.body.innerHTML = `${REGION}<div id="root"></div>`;
  return render(
    <I18nProvider locale="de">
      <ToastProvider>
        <Trigger toasts={toasts} />
      </ToastProvider>
    </I18nProvider>,
    { container: document.getElementById("root")! },
  );
}

function texts(role: "status" | "alert"): string[] {
  return [...document.querySelectorAll(`#pk-toasts [role="${role}"] .pk-toast`)].map((toast) => toast.textContent ?? "");
}

afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = "";
});

describe("toasts", () => {
  it("speak in the frame's live regions, errors in the alert region", () => {
    mount([
      ["success", "Gespeichert."],
      ["error", "Die Daten konnten nicht geladen werden."],
    ]);
    trigger("Gespeichert.");
    trigger("Die Daten konnten nicht geladen werden.");
    expect(texts("status")).toEqual(["Gespeichert."]);
    expect(texts("alert")).toEqual(["Die Daten konnten nicht geladen werden."]);
    const toast = document.querySelector('#pk-toasts [role="status"] .pk-toast')!;
    expect(toast).toHaveAttribute("data-pk-tone", "success");
    // The kit's announcement in the same region stays where it is.
    expect(document.querySelector("[data-pk-announce]")).toBeInTheDocument();
  });

  it("go after six seconds, errors stay until closed", () => {
    vi.useFakeTimers();
    mount([
      ["info", "Die Liste wurde aktualisiert."],
      ["error", "Fehlgeschlagen."],
    ]);
    trigger("Die Liste wurde aktualisiert.");
    trigger("Fehlgeschlagen.");
    act(() => vi.advanceTimersByTime(TOAST_MS - 100));
    expect(texts("status")).toEqual(["Die Liste wurde aktualisiert."]);
    act(() => vi.advanceTimersByTime(200));
    expect(texts("status")).toEqual([]);
    expect(texts("alert")).toEqual(["Fehlgeschlagen."]);
    act(() => screen.getByRole("button", { name: "Meldung schließen" }).click());
    expect(texts("alert")).toEqual([]);
  });

  it("stay while the focus is in them", () => {
    vi.useFakeTimers();
    mount([["success", "Gespeichert."]]);
    trigger("Gespeichert.");
    const close = screen.getByRole("button", { name: "Meldung schließen" });
    act(() => close.focus());
    act(() => vi.advanceTimersByTime(TOAST_MS * 2));
    expect(texts("status")).toEqual(["Gespeichert."]);
    act(() => close.blur());
    act(() => vi.advanceTimersByTime(TOAST_MS));
    expect(texts("status")).toEqual([]);
  });
});
