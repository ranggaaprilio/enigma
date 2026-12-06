import { describe, expect, it } from "vitest";

import { GLOSSARY } from "./glossary";

describe("GLOSSARY", () => {
  it.each(Object.entries(GLOSSARY))("explains %s in one short sentence", (_term, text) => {
    expect(text.trim()).toBe(text);
    expect(text.endsWith(".")).toBe(true);
    // One sentence: no full stop before the last character.
    expect(text.slice(0, -1)).not.toMatch(/\.\s/);
    expect(text.length).toBeLessThanOrEqual(160);
  });
});
