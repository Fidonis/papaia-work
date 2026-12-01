import { fireEvent, render, screen } from "@testing-library/react";

import { ResizeHandle, useStoredWidth } from "@/layout/ResizeHandle";

function Panel({ edge }: { edge: "left" | "right" }) {
  const size = useStoredWidth("test.width", 300, 200, 400);
  return <ResizeHandle edge={edge} size={size} label="Breite" hint="Ziehen" />;
}

describe("ResizeHandle", () => {
  beforeEach(() => localStorage.clear());

  it("grows away from its panel with the arrow keys and remembers the width", () => {
    render(<Panel edge="left" />);
    const handle = screen.getByRole("separator", { name: "Breite" });
    expect(handle).toHaveAttribute("aria-valuenow", "300");
    fireEvent.keyDown(handle, { key: "ArrowLeft" });
    expect(handle).toHaveAttribute("aria-valuenow", "316");
    fireEvent.keyDown(handle, { key: "ArrowRight", shiftKey: true });
    expect(handle).toHaveAttribute("aria-valuenow", "252");
    expect(localStorage.getItem("test.width")).toBe("252");
  });

  it("stays within its limits and resets on double-click", () => {
    localStorage.setItem("test.width", "9999");
    render(<Panel edge="right" />);
    const handle = screen.getByRole("separator");
    expect(handle).toHaveAttribute("aria-valuenow", "400");
    fireEvent.keyDown(handle, { key: "Home" });
    expect(handle).toHaveAttribute("aria-valuenow", "200");
    fireEvent.doubleClick(handle);
    expect(handle).toHaveAttribute("aria-valuenow", "300");
    expect(localStorage.getItem("test.width")).toBeNull();
  });
});
