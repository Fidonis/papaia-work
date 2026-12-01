import { render, screen } from "@testing-library/react";

import { I18nProvider } from "@/i18n";
import { Markdown, normalizeMath } from "@/features/chat/Markdown";

function renderMd(text: string) {
  return render(
    <I18nProvider locale="de">
      <Markdown text={text} />
    </I18nProvider>,
  );
}

describe("Markdown", () => {
  it("renders tables and code blocks", () => {
    renderMd("| a | b |\n|---|---|\n| 1 | 2 |\n\n```python\nprint(1)\n```");
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByText("python")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Code kopieren/ })).toBeInTheDocument();
  });

  it("never renders raw HTML from the model", () => {
    const { container } = renderMd('Hallo <script>alert(1)</script><b onclick="x()">fett</b>');
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
  });

  it("shows images as links instead of loading them", () => {
    const { container } = renderMd("![Logo](https://evil.example/x.png?data=secret)");
    expect(container.querySelector("img")).toBeNull();
    const link = screen.getByRole("link", { name: "Bild: Logo" });
    expect(link).toHaveAttribute("rel", "noopener noreferrer nofollow");
  });

  it("renders formulas", () => {
    const { container } = renderMd("Die Formel $a^2+b^2=c^2$ gilt.");
    expect(container.querySelector(".katex")).not.toBeNull();
  });

  it("renders LaTeX delimiters \\( \\) and \\[ \\]", () => {
    const { container } = renderMd("Mit \\(s\\) gilt \\[ i = \\frac{s}{1-s} \\] und `\\(code\\)`.");
    expect(container.querySelectorAll(".katex").length).toBe(2);
    expect(container.querySelector(".katex-display")).not.toBeNull();
    expect(screen.getByText("\\(code\\)")).toBeInTheDocument();
  });
});

describe("normalizeMath", () => {
  it("leaves fenced code untouched", () => {
    const text = "```\n\\(x\\)\n```\n\\(y\\)";
    expect(normalizeMath(text)).toBe("```\n\\(x\\)\n```\n$y$");
  });
});
