import { describe, expect, it } from "vitest";
import { isMemoPath, MEMO_AUTOSAVE_MS } from "./memo";

describe("memo", () => {
  it("md·txt 파일만 메모로 본다", () => {
    expect(isMemoPath("회의 메모.md")).toBe(true);
    expect(isMemoPath("a/TODO.TXT")).toBe(true);
    expect(isMemoPath("a.xlsx")).toBe(false);
  });
  it("자동 저장은 1초", () => {
    expect(MEMO_AUTOSAVE_MS).toBe(1000);
  });
});
