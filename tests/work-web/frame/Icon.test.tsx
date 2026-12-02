import "@testing-library/jest-dom/vitest";
import { KIT_VERSION } from "@papaia/kit";
import { render, screen } from "@testing-library/react";

import { Icon, SPRITE, SYMBOLS } from "@/frame/Icon";

describe("Icon", () => {
  it("renders the kit's icon markup with the sprite the frame serves", () => {
    const { container } = render(<Icon name="mail" />);
    expect(SPRITE).toBe(`/_kit/${KIT_VERSION}/icons/sprite.svg`);
    // The markup of the kit's macro `icon` (pk/components.html), in its order of attributes.
    expect(container.innerHTML).toBe(
      `<svg class="pk-icon" aria-hidden="true" focusable="false" data-pk-symbol="mail"><use href="${SPRITE}#pk-icon-mail"></use></svg>`,
    );
  });

  it("takes the kit's sizes, turns and keeps other classes", () => {
    const { container } = render(
      <>
        <Icon name="loader" size="sm" spin className="muted" />
        <Icon name="me" size="lg" />
      </>,
    );
    const [small, large] = container.querySelectorAll("svg");
    expect(small).toHaveAttribute("data-pk-size", "sm");
    expect(small).toHaveAttribute("data-pk-spin", "");
    expect(small).toHaveClass("pk-icon", "muted");
    expect(large).toHaveAttribute("data-pk-size", "lg");
    expect(large).not.toHaveAttribute("data-pk-spin");
  });

  it("names a symbol that stands alone with hidden text", () => {
    const { container } = render(<Icon name="flag" size="sm" label="Markiert" />);
    expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    expect(screen.getByText("Markiert")).toHaveClass("pk-sr-only");
  });

  it("draws the tile arrow `go` with the chevron the kit turns", () => {
    const { container } = render(<Icon name="go" />);
    const svg = container.querySelector("svg");
    expect(svg).toHaveAttribute("data-pk-symbol", "go");
    expect(svg?.querySelector("use")).toHaveAttribute("href", `${SPRITE}#pk-icon-chevron-down`);
  });

  it("lists every symbol once and in order", () => {
    expect([...SYMBOLS].sort()).toEqual([...new Set(SYMBOLS)]);
  });
});
