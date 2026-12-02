import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";

import { EmptyState, ErrorMessage, Loading, LOADING_MS, StateLine, StatePage } from "@/frame/states";
import { I18nProvider } from "@/i18n";

function show(node: ReactNode, locale: "de" | "en" = "de") {
  return render(<I18nProvider locale={locale}>{node}</I18nProvider>);
}

afterEach(() => vi.useRealTimers());

describe("loading (pattern 7)", () => {
  it("appears after 0.3 s, says more after 10 s and fails after 30 s", () => {
    vi.useFakeTimers();
    const onRetry = vi.fn();
    const { container } = show(<Loading onRetry={onRetry} />);
    expect(container).toBeEmptyDOMElement();
    act(() => vi.advanceTimersByTime(LOADING_MS.appear));
    expect(container.querySelector(".pk-loading")).toHaveTextContent(/^Wird geladen …$/);
    act(() => vi.advanceTimersByTime(LOADING_MS.slow));
    expect(container.querySelector(".pk-loading")).toHaveTextContent("Das dauert länger als üblich.");
    act(() => vi.advanceTimersByTime(LOADING_MS.abort));
    const error = screen.getByRole("alert");
    expect(error).toHaveTextContent("Die Daten konnten nicht geladen werden. Es wurde nichts geändert.");
    act(() => screen.getByRole("button", { name: "Erneut versuchen" }).click());
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});

describe("the empty state (pattern 6)", () => {
  it("says what appears and offers one action", () => {
    const { container } = show(
      <EmptyState icon="chat" action={<button type="button">Neues Gespräch</button>}>
        Noch keine Gespräche.
      </EmptyState>,
    );
    const empty = container.querySelector(".pk-empty")!;
    expect(empty).toHaveAttribute("data-pk-state", "empty");
    expect(empty).toHaveTextContent("Noch keine Gespräche.");
    expect(screen.getAllByRole("button")).toHaveLength(1);
  });
});

describe("the error message (pattern 8)", () => {
  it("has what, its consequence, what to do and the reference with a copy button", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    show(<ErrorMessage failure={{ code: "PK-UPSTREAM-001", correlationId: "req-42" }} />);
    const error = screen.getByRole("alert");
    expect(error.querySelector('[data-pk-part="what"]')).toHaveTextContent(
      "Ein beteiligter Dienst ist gerade nicht erreichbar.",
    );
    expect(error.querySelector('[data-pk-part="consequence"]')).not.toBeNull();
    expect(error.querySelector('[data-pk-part="todo"]')).toHaveTextContent("Versuchen Sie es in einigen Minuten erneut.");
    expect(error.querySelector('[data-pk-part="id"]')).toHaveTextContent("Kennung: req-42");
    await userEvent.click(screen.getByRole("button", { name: "Kennung kopieren" }));
    expect(writeText).toHaveBeenCalledWith("req-42");
  });

  it("offers Erneut versuchen for a load and leaves the reference out where it is unknown", () => {
    const onRetry = vi.fn();
    show(<ErrorMessage failure={{ code: "network" }} onRetry={onRetry} />, "en");
    const error = screen.getByRole("alert");
    expect(error.querySelector('[data-pk-part="id"]')).toBeNull();
    act(() => screen.getByRole("button", { name: "Try again" }).click());
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});

describe("the five states", () => {
  it("are pages for no access and not found, with the kit's sentences", () => {
    const { container, rerender } = show(<StatePage kind="no_access" module="Post" />);
    expect(container.querySelector(".pk-state-page")).toHaveTextContent(
      "Sie haben keinen Zugang zu Post.Ansprechstelle nicht hinterlegt.",
    );
    rerender(
      <I18nProvider locale="de">
        <StatePage kind="not_found" correlationId="req-7" />
      </I18nProvider>,
    );
    expect(container.querySelector(".pk-state-page")).toHaveTextContent(
      "Diese Seite gibt es nicht, oder Sie dürfen sie nicht sehen.",
    );
    expect(container.querySelector('[data-pk-part="id"]')).toHaveTextContent("Kennung: req-7");
  });

  it("are lines for not set up, not reachable and an expired session", () => {
    show(
      <>
        <StateLine kind="not_installed" module="Post" />
        <StateLine kind="stopped" module="Post" />
        <StateLine kind="session_expired" />
      </>,
    );
    const lines = screen.getAllByRole("status");
    expect(lines.map((line) => line.textContent)).toEqual([
      "Post ist in dieser Installation nicht eingerichtet.",
      "Post ist gerade nicht erreichbar.",
      "Ihre Sitzung war abgelaufen. Ihre Eingaben sind erhalten. Prüfen Sie sie und senden Sie erneut.",
    ]);
    expect(lines[1]).toHaveAttribute("data-pk-tone", "warning");
  });
});
