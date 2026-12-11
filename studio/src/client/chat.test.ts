import { describe, expect, it } from "vitest";
import {
  applyEvent,
  isVisibleTool,
  toolLabel,
  sourceRef,
  canTranslate,
  formatPreflight,
  isCompareTool,
  parseComparison,
  PREFLIGHT_FAILED,
  PREFLIGHT_NO_EDITOR_NOTE,
  PREFLIGHT_UNSAVED_NOTE,
  preflightText,
  runExclusive,
  saveThenTranslate,
  splitEvents,
  type SaveResult,
  translateMessage,
  type ChatItem,
} from "./chat";

describe("translateMessage", () => {
  it("파일 경로와 번역본·정리본 요청을 담는다", () => {
    const m = translateMessage("docs/report.docx");
    expect(m).toContain("docs/report.docx");
    expect(m).toContain("번역");
    expect(m).toContain("apply_translation");
    expect(m).toContain("make_translation_notes");
  });

  it("한글 파일은 정리본만 요청한다", () => {
    const m = translateMessage("공문.hwp");
    expect(m).toContain("공문.hwp");
    expect(m).not.toContain("apply_translation");
    expect(m).toContain("make_translation_notes");
  });

  it("지원하는 문서 종류만 번역할 수 있다", () => {
    expect(canTranslate("a.DOCX")).toBe(true);
    expect(canTranslate("a.hwpx")).toBe(true);
    expect(canTranslate("a.pdf")).toBe(false);
    expect(canTranslate(null)).toBe(false);
  });
});

describe("formatPreflight", () => {
  it("항목별 상태와 위치 개수를 줄마다 적는다", () => {
    const text = formatPreflight({
      checks: [
        { name: "자리표시자", status: "주의", count: 2 },
        { name: "개인정보", status: "통과", count: 0 },
      ],
    });
    expect(text).toBe("보내기 전 점검 결과\n자리표시자: 주의 (2곳)\n개인정보: 통과");
  });

  it("실패하면 이유를 보인다", () => {
    expect(formatPreflight({ checks: [], error: "파일 없음" })).toContain("파일 없음");
  });
});

describe("applyEvent", () => {
  it("도구 호출 카드에 결과를 붙이고 마지막 메시지를 뒤에 더한다", () => {
    let items: ChatItem[] = [{ kind: "user", id: 1, text: "안녕" }];
    items = applyEvent(items, { type: "tool", id: "t0", name: "verify_numbers", input: {} }, 2);
    items = applyEvent(items, { type: "tool_result", id: "t0", text: "ok", paths: [] }, 3);
    items = applyEvent(items, { type: "assistant", text: "끝" }, 4);
    expect(items.map((i) => i.kind)).toEqual(["user", "tool", "assistant"]);
    expect(items[1]).toMatchObject({ result: "ok" });
  });
});

describe("sources (FR-61)", () => {
  const src = { path: "인사/휴가.docx", label: "2번째 문단", excerpt: "연차 15일", target: null };
  it("출처 이벤트를 출처 항목으로 쌓고, 빈 출처는 무시한다", () => {
    expect(applyEvent([], { type: "sources", sources: [src] }, 1)).toEqual([
      { kind: "sources", id: 1, sources: [src] },
    ]);
    expect(applyEvent([], { type: "sources", sources: [] }, 1)).toEqual([]);
  });
  it("출처를 원본 강조용 문장 출처로 바꾼다", () => {
    expect(sourceRef(src)).toEqual({ text: "연차 15일", source: "인사/휴가.docx", label: "2번째 문단", target: null });
    expect(sourceRef({ ...src, excerpt: "" }).text).toBe("2번째 문단");
  });
});

describe("splitEvents", () => {
  it("덜 온 줄은 남겨 두고 다음 조각과 이어 읽는다", () => {
    const first = splitEvents('{"type":"done"}\n{"type":"ass');
    expect(first.events).toEqual([{ type: "done" }]);
    const second = splitEvents(first.rest + 'istant","text":"a"}\n');
    expect(second.events).toEqual([{ type: "assistant", text: "a" }]);
  });
});

describe("preflightText", () => {
  const body = { checks: [{ name: "개인정보", status: "통과", count: 0 }] };
  const okFetch = (async () => new Response(JSON.stringify(body))) as typeof fetch;

  it("저장이 끝나면 점검 결과만 보인다", async () => {
    const text = await preflightText("a.docx", async () => "saved" as const, okFetch);
    expect(text).toBe("보내기 전 점검 결과\n개인정보: 통과");
  });

  it("편집 세션이 없으면 디스크 파일로 점검하고 안내 한 줄을 붙인다", async () => {
    const calls: string[] = [];
    const fetchFn = (async (url: string) => {
      calls.push(url);
      return new Response(JSON.stringify(body));
    }) as typeof fetch;
    const text = await preflightText("a.docx", async () => "no-editor" as const, fetchFn);
    expect(calls).toEqual(["/api/preflight?path=a.docx"]);
    expect(text).toBe(`${PREFLIGHT_NO_EDITOR_NOTE}\n보내기 전 점검 결과\n개인정보: 통과`);
  });

  it("저장이 실패하거나 예외가 나도 점검하되, 편집 내용이 빠졌다는 경고를 붙인다", async () => {
    const expected = `${PREFLIGHT_UNSAVED_NOTE}\n보내기 전 점검 결과\n개인정보: 통과`;
    expect(await preflightText("a.docx", async () => "failed" as const, okFetch)).toBe(expected);
    expect(
      await preflightText("a.docx", async () => Promise.reject(new Error("x")), okFetch),
    ).toBe(expected);
  });

  it("점검 요청 자체가 실패하면 오류 문구를 쓴다", async () => {
    const failFetch = (async () => Promise.reject(new Error("net"))) as typeof fetch;
    expect(await preflightText("a.docx", async () => "saved" as const, failFetch)).toBe(PREFLIGHT_FAILED);
  });
});

describe("compare_versions 결과", () => {
  it("MCP 접두어가 붙은 이름도 비교 도구로 알아본다", () => {
    expect(isCompareTool("compare_versions")).toBe(true);
    expect(isCompareTool("mcp__docmill__compare_versions")).toBe(true);
    expect(isCompareTool("verify_numbers")).toBe(false);
  });

  it("changes 를 종류·위치·이전 값·새 값으로 해석한다", () => {
    const text = JSON.stringify({
      changes: [{ kind: "숫자", location: "S B1", old: "7", new: "9" }],
      summary: "바뀐 곳 1곳 (숫자 1곳)",
    });
    expect(parseComparison(text)).toEqual({
      changes: [{ kind: "숫자", location: "S B1", old: "7", new: "9" }],
      summary: "바뀐 곳 1곳 (숫자 1곳)",
      error: undefined,
    });
  });

  it("모양이 맞지 않으면 null 이다", () => {
    expect(parseComparison(undefined)).toBeNull();
    expect(parseComparison("not json")).toBeNull();
    expect(parseComparison('{"other":1}')).toBeNull();
  });
});

describe("saveThenTranslate / runExclusive", () => {
  const deferred = <T,>() => {
    let resolve!: (v: T) => void;
    const promise = new Promise<T>((r) => (resolve = r));
    return { promise, resolve };
  };

  it("저장 중에는 두 번째 번역하기·보내기가 시작되지 않는다", async () => {
    const guard = { current: false };
    const save = deferred<SaveResult>();
    const sent: string[] = [];
    const send = async (m: string): Promise<void> => {
      sent.push(m);
    };
    const first = saveThenTranslate(guard, "a.docx", () => save.promise, send, () => undefined);
    expect(guard.current).toBe(true);
    // 저장이 끝나기 전 다시 번역하기·보내기를 눌러도 무시된다.
    expect(await saveThenTranslate(guard, "a.docx", () => Promise.resolve("saved"), send, () => undefined)).toBe(false);
    expect(await runExclusive(guard, () => send("다른 메시지"))).toBe(false);
    expect(sent).toEqual([]);
    save.resolve("saved");
    expect(await first).toBe(true);
    expect(sent).toEqual([translateMessage("a.docx")]);
    expect(guard.current).toBe(false);
  });

  it("요청이 끝날 때까지 가드를 잡고, 실패해도 푼다", async () => {
    const guard = { current: false };
    const chat = deferred<void>();
    const run = saveThenTranslate(guard, "a.pptx", () => Promise.resolve("saved"), () => chat.promise, () => undefined);
    await Promise.resolve();
    expect(guard.current).toBe(true);
    chat.resolve();
    await run;
    expect(guard.current).toBe(false);
    await expect(runExclusive(guard, () => Promise.reject(new Error("x")))).rejects.toThrow("x");
    expect(guard.current).toBe(false);
  });

  it("저장에 실패하면 요청을 보내지 않고 가드를 푼다", async () => {
    for (const save of [() => Promise.resolve<SaveResult>("failed"), () => Promise.reject(new Error("io"))]) {
      const guard = { current: false };
      const sent: string[] = [];
      let failed = 0;
      await saveThenTranslate(guard, "a.hwp", save, async (m) => void sent.push(m), () => failed++);
      expect(sent).toEqual([]);
      expect(failed).toBe(1);
      expect(guard.current).toBe(false);
    }
  });
});

describe("도구 카드 이름", () => {
  it("docmill 도구만 보이고 내부 호출은 숨긴다", () => {
    expect(isVisibleTool("mcp__docmill__excel_to_report_ppt")).toBe(true);
    expect(isVisibleTool("ToolSearch")).toBe(false);
    expect(isVisibleTool("Bash")).toBe(false);
  });

  it("접두어 없이 오는 docmill agent 도구 이름도 보인다", () => {
    expect(isVisibleTool("excel_to_report_ppt")).toBe(true);
    expect(isVisibleTool("toString")).toBe(false);
    expect(toolLabel("search_docs")).toEqual({ short: "search_docs", label: "문서 검색" });
  });

  it("한국어 작업 이름과 짧은 도구 이름을 돌려준다", () => {
    expect(toolLabel("mcp__docmill__excel_to_report_ppt")).toEqual({
      short: "excel_to_report_ppt",
      label: "보고서 PPT 만들기",
    });
    expect(toolLabel("mcp__docmill__new_tool")).toEqual({ short: "new_tool", label: "new_tool" });
  });
});
