import { describe, expect, it, vi } from "vitest";
import { applyEvent, setMemoStatus, type ChatItem } from "./chat";
import {
  canvasPoint,
  claimDrawingDraft,
  decideDrawingMemo,
  discardDrawingDraft,
  ERASER_WIDTH,
  extendStroke,
  getDrawingDraft,
  isDrawingPath,
  markDrawingSaved,
  PAPER,
  PEN_WIDTHS,
  queueDrawingSave,
  renderPlan,
  requestNewDrawing,
  saveDrawing,
  saveDrawingStatus,
  saveDrawingBeforeChat,
  setDrawingDraft,
  startStroke,
  targetLabel,
  undo,
  type DrawOp,
} from "./drawing";

const line = (x: number): DrawOp => ({ kind: "stroke", color: "#111111", width: 3, points: [[x, x]] });

describe("drawing ops", () => {
  it("펜은 굵기 2단계, 지우개는 바탕색으로 그린다", () => {
    expect(startStroke("pen", "thin", [1, 2])).toMatchObject({ width: PEN_WIDTHS.thin, points: [[1, 2]] });
    expect(startStroke("pen", "thick", [1, 2])).toMatchObject({ width: PEN_WIDTHS.thick });
    expect(PEN_WIDTHS.thick).toBeGreaterThan(PEN_WIDTHS.thin);
    expect(startStroke("eraser", "thin", [0, 0])).toMatchObject({ color: PAPER, width: ERASER_WIDTH });
  });

  it("진행 중인 획에만 점을 더한다", () => {
    const ops = extendStroke([line(1)], [5, 6]);
    expect(ops[0]).toMatchObject({ points: [[1, 1], [5, 6]] });
    const cleared: DrawOp[] = [{ kind: "clear" }];
    expect(extendStroke(cleared, [1, 1])).toBe(cleared);
  });

  it("되돌리기는 마지막 동작 하나만 뺀다", () => {
    expect(undo([line(1), line(2)])).toEqual([line(1)]);
    expect(undo([])).toEqual([]);
  });

  it("전체 지우기 뒤에는 원래 그림과 앞선 획을 그리지 않고, 되돌리면 다시 보인다", () => {
    const ops: DrawOp[] = [line(1), { kind: "clear" }, line(2)];
    expect(renderPlan(ops)).toEqual({ showBase: false, strokes: [line(2)] });
    expect(renderPlan(undo(undo(ops)))).toEqual({ showBase: true, strokes: [line(1)] });
  });

  it("줄어 보이는 캔버스에서도 픽셀 좌표로 바꾼다", () => {
    expect(canvasPoint(60, 30, { left: 10, top: 10, width: 480, height: 300 }, 960, 600)).toEqual([100, 40]);
  });

  it("png 만 그림 파일로 본다", () => {
    expect(isDrawingPath("a/b.PNG")).toBe(true);
    expect(isDrawingPath("b.md")).toBe(false);
    expect(targetLabel("xlsx")).toBe("엑셀");
    expect(targetLabel("ppt")).toBe("PPT");
  });
});

describe("drawing requests", () => {
  it("새 그림 요청 결과와 실패 이유를 돌려준다", async () => {
    const ok = vi.fn().mockResolvedValue(new Response(JSON.stringify({ path: "a.png", name: "a.png" })));
    const png = new Blob(["png"], { type: "image/png" });
    expect(await requestNewDrawing("새 그림", png, ok)).toEqual({ path: "a.png", name: "a.png" });
    expect(ok.mock.calls[0]?.[0]).toBe(`/api/drawing/new?name=${encodeURIComponent("새 그림")}`);
    const bad = vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: "이미 있어요" }), { status: 400 }));
    expect(await requestNewDrawing("a", png, bad)).toEqual({ error: "이미 있어요" });
    expect(await requestNewDrawing("a", null, ok)).toEqual({ error: "빈 그림을 만들지 못했어요." });
  });

  it("확인 카드 적용은 만든 문서 경로를, 실패는 이유를 돌려준다", async () => {
    const ok = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ok: true, path: "결과/a.pptx" })));
    expect(await decideDrawingMemo("apply", "id", ok)).toEqual({ ok: true, path: "결과/a.pptx" });
    expect(ok.mock.calls[0]?.[0]).toBe("/api/drawing/apply");
    const bad = vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: "없는 숫자" }), { status: 502 }));
    expect(await decideDrawingMemo("apply", "id", bad)).toEqual({ ok: false, error: "없는 숫자" });
    const down = vi.fn().mockRejectedValue(new Error("down"));
    expect((await decideDrawingMemo("cancel", "id", down)).ok).toBe(false);
  });

  it("memo_preview 이벤트는 대기 중인 확인 카드가 된다", () => {
    const items = applyEvent([], { type: "memo_preview", id: "m1", memo: "a.memo.md", target: "ppt", text: "# 제목" }, 1);
    expect(items).toEqual([
      { kind: "memo", id: 1, memoId: "m1", memo: "a.memo.md", target: "ppt", text: "# 제목", status: "pending" },
    ]);
    const applied = setMemoStatus(items, "m1", "applied") as Extract<ChatItem, { kind: "memo" }>[];
    expect(applied[0]?.status).toBe("applied");
  });
});

describe("saveDrawing", () => {
  it("읽을 때 받은 파일 세대를 저장 요청 헤더에 싣는다", async () => {
    const fetchFn = vi.fn(() => Promise.resolve(new Response("{}", { status: 200 })));
    expect(await saveDrawing("a.png", new Blob(["x"]), "3", fetchFn as unknown as typeof fetch)).toBe(true);
    const init = (fetchFn.mock.calls[0] as unknown as [string, RequestInit])[1];
    expect(init.headers).toEqual({ "content-type": "image/png", "x-drawing-generation": "3" });
    const stale = vi.fn(() => Promise.resolve(new Response("{}", { status: 409 })));
    expect(await saveDrawing("a.png", new Blob(["x"]), "2", stale as unknown as typeof fetch)).toBe(false);
  });
});

describe("saveDrawingBeforeChat", () => {
  it("그림 탭이면 채팅 전에 저장을 기다리고, 실패하면 보내지 않는다", async () => {
    const saved = vi.fn(() => Promise.resolve("saved" as const));
    expect(await saveDrawingBeforeChat("a.png", saved)).toBe(true);
    expect(saved).toHaveBeenCalledWith("a.png");
    expect(await saveDrawingBeforeChat("a.png", () => Promise.resolve("failed" as const))).toBe(false);
    expect(await saveDrawingBeforeChat("a.png", () => Promise.reject(new Error("x")))).toBe(false);
  });

  it("그림 탭이 아니면 저장하지 않고 보낸다", async () => {
    const save = vi.fn(() => Promise.resolve("failed" as const));
    expect(await saveDrawingBeforeChat("a.docx", save)).toBe(true);
    expect(await saveDrawingBeforeChat(null, save)).toBe(true);
    expect(save).not.toHaveBeenCalled();
  });
});

describe("queueDrawingSave", () => {
  it("같은 그림의 저장은 앞 저장이 끝난 뒤에 시작한다", async () => {
    const order: string[] = [];
    let releaseFirst: () => void = () => undefined;
    const first = queueDrawingSave("q.png", async () => {
      order.push("A:start");
      await new Promise<void>((r) => (releaseFirst = r));
      order.push("A:end");
      return true;
    });
    const second = queueDrawingSave("q.png", () => {
      order.push("AB:start");
      return Promise.resolve(true);
    });
    await Promise.resolve();
    expect(order).toEqual(["A:start"]);
    releaseFirst();
    expect(await first).toBe(true);
    expect(await second).toBe(true);
    expect(order).toEqual(["A:start", "A:end", "AB:start"]);
  });

  it("앞 저장이 실패해도 다음 저장은 돈다", async () => {
    const failed = queueDrawingSave("f.png", () => Promise.reject(new Error("x")));
    const next = queueDrawingSave("f.png", () => Promise.resolve(true));
    expect(await failed).toBe(false);
    expect(await next).toBe(true);
  });
});

describe("drawing drafts", () => {
  const base = { width: 10, height: 10 } as unknown as ImageBitmap;

  it("탭을 옮겨도 경로별 초안(획·저장 상태)을 다시 꺼낼 수 있다", () => {
    expect(getDrawingDraft("d.png")).toBeUndefined();
    const { token } = claimDrawingDraft("d.png");
    setDrawingDraft("d.png", token, { base, ops: [line(1), line(2)], version: 2, savedVersion: 0, epoch: token });
    expect(getDrawingDraft("d.png")).toMatchObject({ ops: [line(1), line(2)], version: 2, savedVersion: 0 });
    expect(getDrawingDraft("e.png")).toBeUndefined();
    // 탭을 다시 열면 새 편집기가 같은 초안을 이어 받는다.
    expect(claimDrawingDraft("d.png").draft).toMatchObject({ ops: [line(1), line(2)] });
  });

  it("이전 편집기의 늦은 저장 완료는 새 편집기의 획을 덮지 않고 저장 번호만 올린다", () => {
    const a = claimDrawingDraft("g.png").token;
    setDrawingDraft("g.png", a, { base, ops: [line(1)], version: 1, savedVersion: 0, epoch: a });
    // A 가 획 1개(version 1)를 저장하는 동안 탭을 왕복해 B 가 열리고 획을 더한다.
    const claimed = claimDrawingDraft("g.png");
    const b = claimed.token;
    expect(claimed.draft?.epoch).toBe(a);
    expect(setDrawingDraft("g.png", b, { base, ops: [line(1), line(2)], version: 2, savedVersion: 0, epoch: a })).toBe(true);
    // A 의 저장이 끝난다: 저장 번호만 올리고, A 의 옛 획 목록으로는 덮지 못한다.
    markDrawingSaved("g.png", a, 1);
    expect(setDrawingDraft("g.png", a, { base, ops: [line(1)], version: 1, savedVersion: 1, epoch: a })).toBe(false);
    expect(getDrawingDraft("g.png")).toMatchObject({ ops: [line(1), line(2)], version: 2, savedVersion: 1 });
    // B 가 옛 저장 번호(0)로 초안을 남겨도 같은 계보의 저장 번호는 줄지 않는다.
    setDrawingDraft("g.png", b, { base, ops: [line(1), line(2), line(3)], version: 3, savedVersion: 0, epoch: a });
    expect(getDrawingDraft("g.png")).toMatchObject({ version: 3, savedVersion: 1 });
  });

  it("휴지통·새 그림으로 초안을 버리면 다시 열 때 디스크 그림을 읽고, 옛 편집기의 저장은 반영되지 않는다", () => {
    const a = claimDrawingDraft("h.png").token;
    setDrawingDraft("h.png", a, { base, ops: [line(1)], version: 1, savedVersion: 1, epoch: a });
    discardDrawingDraft("h.png");
    expect(getDrawingDraft("h.png")).toBeUndefined();
    const reopened = claimDrawingDraft("h.png");
    expect(reopened.draft).toBeUndefined();
    // 옛 편집기 A 는 소유권도 계보도 잃었다.
    expect(setDrawingDraft("h.png", a, { base, ops: [line(9)], version: 5, savedVersion: 5, epoch: a })).toBe(false);
    const c = reopened.token;
    setDrawingDraft("h.png", c, { base, ops: [], version: 0, savedVersion: 0, epoch: c });
    markDrawingSaved("h.png", a, 5);
    expect(getDrawingDraft("h.png")).toMatchObject({ ops: [], savedVersion: 0, epoch: c });
  });
});

describe("saveDrawingStatus", () => {
  it("409 세대 충돌을 일반 실패와 구분한다", async () => {
    const ok = vi.fn(async () => new Response(null, { status: 204 }));
    const conflict = vi.fn(async () => new Response("stale", { status: 409 }));
    const broken = vi.fn(async () => new Response("x", { status: 500 }));
    const blob = new Blob(["x"]);
    expect(await saveDrawingStatus("a.png", blob, "1", ok as unknown as typeof fetch)).toBe("saved");
    expect(await saveDrawingStatus("a.png", blob, "1", conflict as unknown as typeof fetch)).toBe("conflict");
    expect(await saveDrawingStatus("a.png", blob, "1", broken as unknown as typeof fetch)).toBe("failed");
  });
});
