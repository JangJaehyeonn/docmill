import { describe, expect, it } from "vitest";
import {
  enqueueMemo,
  isAgentReload,
  isMemoPath,
  markAgentReload,
  MEMO_AUTOSAVE_MS,
  requestNewMemo,
  takeAgentReload,
} from "./memo";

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

describe("memo save queue", () => {
  it("불러오기는 같은 메모의 앞선 저장이 끝난 뒤에 시작한다", async () => {
    const order: string[] = [];
    let finishSave!: () => void;
    const save = enqueueMemo("q.md", async () => {
      order.push("put-start");
      await new Promise<void>((r) => (finishSave = r));
      order.push("put-end");
      return true;
    });
    const load = enqueueMemo("q.md", async () => {
      order.push("get");
      return "B";
    });
    await Promise.resolve();
    finishSave();
    expect(await save).toBe(true);
    expect(await load).toBe("B");
    expect(order).toEqual(["put-start", "put-end", "get"]);
  });

  it("앞선 저장이 실패해도 다음 작업은 실행된다", async () => {
    const failed = enqueueMemo("f.md", () => Promise.reject(new Error("x")));
    await expect(failed).rejects.toThrow("x");
    expect(await enqueueMemo("f.md", () => Promise.resolve("ok"))).toBe("ok");
  });
});

describe("agent reload", () => {
  it("재로드 표시는 불러오기가 가져갈 때까지 남는다", () => {
    markAgentReload("r.md");
    expect(isAgentReload("r.md")).toBe(true);
    expect(takeAgentReload("r.md")).toBe(true);
    expect(isAgentReload("r.md")).toBe(false);
    expect(takeAgentReload("r.md")).toBe(false);
  });
});

describe("requestNewMemo", () => {
  it("연결 오류도 실패 이유로 돌려준다", async () => {
    const fail = (() => Promise.reject(new TypeError("network"))) as unknown as typeof fetch;
    const r = await requestNewMemo("회의", fail);
    expect("error" in r && r.error).toContain("연결");
  });

  it("JSON 이 아닌 응답도 실패로 돌려준다", async () => {
    const bad = (() => Promise.resolve(new Response("oops", { status: 500 }))) as unknown as typeof fetch;
    expect("error" in (await requestNewMemo("회의", bad))).toBe(true);
  });

  it("서버 오류 문구를 그대로 보여 준다", async () => {
    const dup = (() =>
      Promise.resolve(Response.json({ error: "같은 이름의 파일이 이미 있습니다." }, { status: 400 }))) as unknown as typeof fetch;
    expect(await requestNewMemo("회의", dup)).toEqual({ error: "같은 이름의 파일이 이미 있습니다." });
  });

  it("성공하면 경로와 이름을 돌려준다", async () => {
    const ok = (() => Promise.resolve(Response.json({ path: "회의.md", name: "회의.md" }))) as unknown as typeof fetch;
    expect(await requestNewMemo("회의", ok)).toEqual({ path: "회의.md", name: "회의.md" });
  });
});
