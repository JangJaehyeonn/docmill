import { chmodSync, existsSync, mkdtempSync, realpathSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { agentCommand } from "./app";
import { defaultAgentCommand } from "./chat";
import {
  checkStrokes,
  drawingPromptLines,
  drawingSize,
  lockPath,
  MAX_STROKE_POINTS,
  memoStamp,
  pngSize,
  strokesPathFor,
  takeDrawingStrokes,
} from "./drawing";

const SIZE = { width: 960, height: 600 };

/** 크기만 담은 PNG 머리 (시그니처 + IHDR). */
function pngHeader(width: number, height: number): Buffer {
  const buf = Buffer.alloc(33);
  Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).copy(buf, 0);
  buf.writeUInt32BE(13, 8);
  buf.write("IHDR", 12, "latin1");
  buf.writeUInt32BE(width, 16);
  buf.writeUInt32BE(height, 20);
  return buf;
}

const doc = (strokes: unknown[]): string => JSON.stringify({ version: 1, strokes });

describe("strokes file (FR-68)", () => {
  it("그림 이름 옆에 .strokes.json 경로를 만든다", () => {
    expect(strokesPathFor("그림1.png")).toBe("그림1.strokes.json");
    expect(strokesPathFor("sub/a.PNG")).toBe("sub/a.strokes.json");
  });

  it("PNG 머리에서 캔버스 크기를 읽는다", async () => {
    expect(pngSize(pngHeader(960, 600))).toEqual(SIZE);
    expect(pngSize(Buffer.from("not png at all, not png at all"))).toBeNull();
    const dir = realpathSync(mkdtempSync(path.join(tmpdir(), "studio-strokes-")));
    writeFileSync(path.join(dir, "a.png"), pngHeader(320, 200));
    expect(await drawingSize(path.join(dir, "a.png"))).toEqual({ width: 320, height: 200 });
    expect(await drawingSize(path.join(dir, "none.png"))).toBeNull();
  });

  it("올바른 획 파일을 받아들이고 캔버스 밖 좌표는 가장자리로 자른다", () => {
    const r = checkStrokes(doc([{ color: "#FF0000", width: 12, points: [[-50, 99999], [60, 60]] }]), SIZE);
    expect(r).toEqual({ strokes: [{ color: "#ff0000", width: 12, points: [[0, 600], [60, 60]] }] });
  });

  it("형식·색·굵기·개수가 틀리면 거부한다", () => {
    const bad = (text: string): boolean => "error" in checkStrokes(text, SIZE);
    expect(bad("not json")).toBe(true);
    expect(bad(JSON.stringify({ version: 2, strokes: [] }))).toBe(true);
    expect(bad(JSON.stringify({ version: 1 }))).toBe(true);
    expect(bad(doc([]))).toBe(true);
    expect(bad(doc([{ color: "red", width: 4, points: [[1, 1]] }]))).toBe(true);
    expect(bad(doc([{ color: "#12345", width: 4, points: [[1, 1]] }]))).toBe(true);
    expect(bad(doc([{ color: "#123456", width: 1, points: [[1, 1]] }]))).toBe(true);
    expect(bad(doc([{ color: "#123456", width: 13, points: [[1, 1]] }]))).toBe(true);
    expect(bad(doc([{ color: "#123456", width: 4, points: [] }]))).toBe(true);
    expect(bad(doc([{ color: "#123456", width: 4, points: [[1, "2"]] }]))).toBe(true);
    expect(bad(doc([{ color: "#123456", width: 4, points: [[1, 2, 3]] }]))).toBe(true);
    const stroke = { color: "#112233", width: 3, points: [[1, 1]] };
    expect(bad(doc(Array.from({ length: 500 }, () => stroke)))).toBe(false);
    expect(bad(doc(Array.from({ length: 501 }, () => stroke)))).toBe(true);
    const many = Array.from({ length: MAX_STROKE_POINTS }, (_, i) => [i % 100, 1]);
    expect(bad(doc([{ color: "#112233", width: 3, points: many }]))).toBe(false);
    expect(bad(doc([{ color: "#112233", width: 3, points: [...many, [1, 1]] }]))).toBe(true);
  });

  it("새로 생긴 획 파일만 읽어 검사하고 지운다", async () => {
    const dir = realpathSync(mkdtempSync(path.join(tmpdir(), "studio-strokes-")));
    const file = path.join(dir, "a.strokes.json");
    expect(await takeDrawingStrokes(file, null, SIZE)).toBeNull();
    writeFileSync(file, doc([{ color: "#000000", width: 4, points: [[1, 1]] }]));
    const before = await memoStamp(file);
    expect(await takeDrawingStrokes(file, before, SIZE)).toBeNull();
    expect(existsSync(file)).toBe(true);
    const ok = await takeDrawingStrokes(file, null, SIZE);
    expect(ok && "strokes" in ok ? ok.strokes.length : 0).toBe(1);
    expect(existsSync(file)).toBe(false);
    writeFileSync(file, doc([{ color: "red", width: 4, points: [[1, 1]] }]));
    const bad = await takeDrawingStrokes(file, null, SIZE);
    expect(bad && "error" in bad).toBe(true);
    expect(existsSync(file)).toBe(false);
  });

  it("지우지 못한 획 파일은 오류로 알린다", async () => {
    const dir = realpathSync(mkdtempSync(path.join(tmpdir(), "studio-strokes-")));
    const file = path.join(dir, "a.strokes.json");
    writeFileSync(file, doc([{ color: "#000000", width: 4, points: [[1, 1]] }]));
    chmodSync(dir, 0o555);
    try {
      const got = await takeDrawingStrokes(file, null, SIZE);
      // root 로 도는 환경에서는 지워지므로, 지우지 못했을 때만 오류여야 한다.
      if (existsSync(file)) expect(got && "error" in got).toBe(true);
    } finally {
      chmodSync(dir, 0o755);
    }
  });

  it("에이전트 입력에 캔버스 크기와 획 파일 형식을 알린다", () => {
    const text = drawingPromptLines("/w/a.png", "/w/a.memo.md", "ppt", { abs: "/w/a.strokes.json", size: SIZE }).join("\n");
    for (const token of ["/w/a.strokes.json", "960", "600", "version", "strokes", "color", "width", "points", "#rrggbb"]) {
      expect(text).toContain(token);
    }
    expect(drawingPromptLines("/w/a.png", "/w/a.memo.md", "ppt").join("\n")).not.toContain("strokes.json");
  });

  it("그림 세션은 사용자 에이전트 명령에도 메모·획 파일 쓰기 제한을 붙인다", () => {
    const writable = ["/w/a.memo.md", "/w/a.strokes.json"];
    const custom = agentCommand("fake-agent", writable);
    expect(custom.startsWith("fake-agent --strict-mcp-config")).toBe(true);
    expect(custom).toContain("Edit(//w/a.memo.md)");
    expect(custom).toContain("Edit(//w/a.strokes.json)");
    expect(custom).toContain("--disallowedTools");
    expect(agentCommand("fake-agent", [])).toBe("fake-agent");
    expect(agentCommand(undefined, writable)).toBe(defaultAgentCommand(writable));
    expect(agentCommand(undefined, [])).toBe(defaultAgentCommand());
  });

  it("같은 획 파일 경로의 두 요청은 차례로 실행되어 각자 자기 획 미리보기를 받는다", async () => {
    const dir = realpathSync(mkdtempSync(path.join(tmpdir(), "strokes-lock-")));
    const file = path.join(dir, "a.strokes.json");
    const request = async (color: string): Promise<string | null> => {
      const unlock = await lockPath(file);
      try {
        const before = await memoStamp(file);
        await new Promise((r) => setTimeout(r, 20));
        writeFileSync(file, doc([{ color, width: 4, points: [[1, 1]] }]));
        await new Promise((r) => setTimeout(r, 20));
        const got = await takeDrawingStrokes(file, before, SIZE);
        return got && "strokes" in got ? (got.strokes[0]?.color ?? null) : null;
      } finally {
        unlock();
      }
    };
    expect(await Promise.all([request("#ff0000"), request("#0000ff")])).toEqual(["#ff0000", "#0000ff"]);
  });
});
