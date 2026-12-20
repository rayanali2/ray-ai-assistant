import { describe, expect, it } from "vitest";

import { parseInline, parseMarkdown } from "@/components/markdown";

describe("parseMarkdown", () => {
  it("separates fenced code from prose and keeps the language", () => {
    const blocks = parseMarkdown("Try this:\n\n```python\nprint(1)\nprint(2)\n```\n\nDone.");

    expect(blocks).toEqual([
      { kind: "paragraph", text: "Try this:" },
      { kind: "code", language: "python", code: "print(1)\nprint(2)" },
      { kind: "paragraph", text: "Done." },
    ]);
  });

  it("renders an unterminated fence, because that is every stream mid-token", () => {
    const blocks = parseMarkdown("```ts\nconst x = 1;");

    expect(blocks).toEqual([{ kind: "code", language: "ts", code: "const x = 1;" }]);
  });

  it("groups consecutive list items and splits ordered from unordered", () => {
    const blocks = parseMarkdown("- one\n- two\n\n1. first\n2. second");

    expect(blocks).toEqual([
      { kind: "list", ordered: false, items: ["one", "two"] },
      { kind: "list", ordered: true, items: ["first", "second"] },
    ]);
  });

  it("does not treat markdown inside a code fence as markdown", () => {
    const blocks = parseMarkdown("```\n# not a heading\n- not a list\n```");

    expect(blocks).toEqual([{ kind: "code", language: "", code: "# not a heading\n- not a list" }]);
  });

  it("keeps headings out of paragraphs", () => {
    expect(parseMarkdown("## Plan\ndo the thing")).toEqual([
      { kind: "heading", text: "Plan" },
      { kind: "paragraph", text: "do the thing" },
    ]);
  });
});

describe("parseInline", () => {
  it("reads bold, italics, code and links", () => {
    expect(parseInline("Read *The Sea* by **Carson**, `now`: [here](https://a.b/c)")).toEqual([
      { kind: "text", text: "Read " },
      { kind: "italic", text: "The Sea" },
      { kind: "text", text: " by " },
      { kind: "bold", text: "Carson" },
      { kind: "text", text: ", " },
      { kind: "code", text: "now" },
      { kind: "text", text: ": " },
      { kind: "link", text: "here", href: "https://a.b/c" },
    ]);
  });

  it("reads a citation, and does not swallow brackets before it", () => {
    expect(parseInline("[x] done [[1]](https://a.b)")).toEqual([
      { kind: "text", text: "[x] done " },
      { kind: "link", text: "1", href: "https://a.b" },
    ]);
  });

  it("leaves arithmetic, globs and unsafe links as text", () => {
    for (const text of ["2 * 3 * 4", "a*b*c", "*.ts and *.js", "[x](javascript:alert(1))"]) {
      expect(parseInline(text)).toEqual([{ kind: "text", text }]);
    }
  });
});
