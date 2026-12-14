/** 그림판(FR-67) 화면 로직: 획 목록·되돌리기·전체 지우기와 서버 요청. 캔버스에 그리는 일은 DrawingEditor 가 한다. */

import type { AgentStroke, SaveResult } from "./chat";

/** 그림 파일(.png)인지 확인한다. */
export function isDrawingPath(path: string): boolean {
  return /\.png$/i.test(path);
}

/** 펜 굵기 2단계 (px). */
export const PEN_WIDTHS = { thin: 3, thick: 9 } as const;
export type PenSize = keyof typeof PEN_WIDTHS;

/** 지우개 굵기 (px). */
export const ERASER_WIDTH = 28;

export const INK = "#111111";
export const PAPER = "#ffffff";

export type Point = [number, number];

/** 펜·지우개 획 하나. */
export type StrokeOp = { kind: "stroke"; color: string; width: number; points: Point[] };

/**
 * 그림 위에 한 동작: 펜·지우개 획 하나, 전체 지우기, 또는 에이전트가 그린 획 묶음(FR-68).
 * 묶음은 되돌리기 한 번에 통째로 빠진다.
 */
export type DrawOp = StrokeOp | { kind: "clear" } | { kind: "group"; strokes: StrokeOp[] };

/** 에이전트가 남긴 획(서버가 검사함)을 되돌리기 한 번에 빠지는 묶음 동작으로 바꾼다. */
export function agentStrokesOp(strokes: AgentStroke[]): DrawOp {
  return {
    kind: "group",
    strokes: strokes.map((s) => ({ kind: "stroke", color: s.color, width: s.width, points: s.points.map(([x, y]) => [x, y]) })),
  };
}

/** 획들을 캔버스에 그린다. 점이 하나뿐인 획은 점으로 찍는다. */
export function paintStrokes(ctx: CanvasRenderingContext2D, strokes: readonly StrokeOp[]): void {
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  for (const s of strokes) {
    const [first, ...rest] = s.points;
    if (!first) continue;
    ctx.strokeStyle = s.color;
    ctx.fillStyle = s.color;
    ctx.lineWidth = s.width;
    ctx.beginPath();
    if (rest.length === 0) {
      ctx.arc(first[0], first[1], s.width / 2, 0, Math.PI * 2);
      ctx.fill();
      continue;
    }
    ctx.moveTo(first[0], first[1]);
    for (const p of rest) ctx.lineTo(p[0], p[1]);
    ctx.stroke();
  }
}

/** 열린 그림판이 바깥(채팅의 '그림 미리보기' 카드)에 내주는 손잡이 (FR-68). */
export interface StrokeTarget {
  /** 지금 캔버스 위에 획을 얹은 미리보기 이미지(data URL). 캔버스는 바꾸지 않는다. */
  preview: (strokes: AgentStroke[]) => string | null;
  /** 획을 그리기 기록에 한 묶음으로 더한다 (저장은 하지 않는다). */
  apply: (strokes: AgentStroke[]) => boolean;
}

const strokeTargets = new Map<string, StrokeTarget>();

/** 그림판이 열리면 손잡이를 등록한다. 돌려준 함수로 빼며, 그 사이 다른 편집기가 등록했으면 건드리지 않는다. */
export function registerStrokeTarget(path: string, target: StrokeTarget): () => void {
  strokeTargets.set(path, target);
  return () => {
    if (strokeTargets.get(path) === target) strokeTargets.delete(path);
  };
}

/** 에이전트 획을 열린 그림판에 적용한다. 그림 탭이 열려 있지 않으면 false. */
export function applyAgentStrokes(path: string, strokes: AgentStroke[]): boolean {
  return strokeTargets.get(path)?.apply(strokes) ?? false;
}

/**
 * '그림 미리보기' 카드 이미지: 그림판이 열려 있으면 지금 그림 위에, 아니면 흰 바탕 위에 획을 얹는다.
 * 그림판 캔버스 자체는 바꾸지 않는다.
 */
export function agentStrokesPreview(path: string, strokes: AgentStroke[], width: number, height: number): string | null {
  const fromEditor = strokeTargets.get(path)?.preview(strokes);
  if (fromEditor) return fromEditor;
  const c = document.createElement("canvas");
  c.width = width;
  c.height = height;
  const ctx = c.getContext("2d");
  if (!ctx) return null;
  ctx.fillStyle = PAPER;
  ctx.fillRect(0, 0, width, height);
  const op = agentStrokesOp(strokes);
  if (op.kind === "group") paintStrokes(ctx, op.strokes);
  return c.toDataURL("image/png");
}

/** 그림 탭이 열려 있지 않아 획을 적용하지 못했을 때 보여 줄 문구. */
export const STROKES_APPLY_FAILED = "그림 탭을 열어 둔 채로 다시 적용해 주세요.";

/** 도구 상태로 새 획을 시작한다. */
export function startStroke(tool: "pen" | "eraser", size: PenSize, at: Point): DrawOp {
  return tool === "eraser"
    ? { kind: "stroke", color: PAPER, width: ERASER_WIDTH, points: [at] }
    : { kind: "stroke", color: INK, width: PEN_WIDTHS[size], points: [at] };
}

/** 진행 중인 획(마지막 동작)에 점을 더한 새 목록. 마지막이 획이 아니면 그대로. */
export function extendStroke(ops: DrawOp[], at: Point): DrawOp[] {
  const last = ops[ops.length - 1];
  if (!last || last.kind !== "stroke") return ops;
  return [...ops.slice(0, -1), { ...last, points: [...last.points, at] }];
}

/** 되돌리기: 마지막 동작(획이나 전체 지우기) 하나를 뺀다. */
export function undo(ops: DrawOp[]): DrawOp[] {
  return ops.slice(0, -1);
}

/** 그릴 내용: 마지막 전체 지우기 뒤의 획들(묶음은 풀어서)과, 불러온 원래 그림을 보일지. */
export function renderPlan(ops: DrawOp[]): { showBase: boolean; strokes: StrokeOp[] } {
  let start = 0;
  for (let i = ops.length - 1; i >= 0; i--) {
    if (ops[i]?.kind === "clear") {
      start = i + 1;
      break;
    }
  }
  const strokes = ops.slice(start).flatMap((o) => (o.kind === "stroke" ? [o] : o.kind === "group" ? o.strokes : []));
  return { showBase: start === 0, strokes };
}

/** 화면 좌표를 캔버스 픽셀 좌표로 바꾼다 (캔버스가 줄어 보여도 맞게). */
export function canvasPoint(
  clientX: number,
  clientY: number,
  rect: { left: number; top: number; width: number; height: number },
  width: number,
  height: number,
): Point {
  const sx = rect.width > 0 ? width / rect.width : 1;
  const sy = rect.height > 0 ? height / rect.height : 1;
  return [(clientX - rect.left) * sx, (clientY - rect.top) * sy];
}

export type NewDrawingResult = { path: string; name: string } | { error: string };

/** 새 그림 캔버스 크기 (px). */
export const DRAWING_WIDTH = 960;
export const DRAWING_HEIGHT = 600;

/** 흰 바탕 빈 캔버스를 PNG 로 만든다. 저장할 때와 같은 브라우저 인코더라 빈 그림끼리 픽셀이 같다. */
export function blankDrawingPng(): Promise<Blob | null> {
  const c = document.createElement("canvas");
  c.width = DRAWING_WIDTH;
  c.height = DRAWING_HEIGHT;
  const ctx = c.getContext("2d");
  if (!ctx) return Promise.resolve(null);
  ctx.fillStyle = PAPER;
  ctx.fillRect(0, 0, c.width, c.height);
  return new Promise((r) => c.toBlob(r, "image/png"));
}

/** 새 그림을 빈 캔버스 PNG 로 만든다. 연결 오류도 실패 이유로 돌려준다. */
export async function requestNewDrawing(
  name: string,
  png: Blob | null,
  fetchFn: typeof fetch = fetch,
): Promise<NewDrawingResult> {
  if (!png) return { error: "빈 그림을 만들지 못했어요." };
  try {
    const res = await fetchFn(`/api/drawing/new?name=${encodeURIComponent(name)}`, {
      method: "POST",
      headers: { "content-type": "image/png" },
      body: png,
    });
    const body = (await res.json()) as { path?: unknown; name?: unknown; error?: unknown };
    if (res.ok && typeof body.path === "string" && typeof body.name === "string") {
      return { path: body.path, name: body.name };
    }
    return { error: typeof body.error === "string" ? body.error : "그림을 만들지 못했어요." };
  } catch {
    return { error: "그림을 만들지 못했어요. 연결 상태를 확인하고 다시 시도해 주세요." };
  }
}

const saveQueues = new Map<string, Promise<boolean>>();

/**
 * 같은 그림의 저장을 한 줄로 세운다: 앞 저장(PNG 스냅샷부터 PUT 응답까지)이 끝난 뒤에 다음 저장을 시작한다.
 * 그래야 늦게 도착한 옛 스냅샷이 새 저장을 덮어쓰지 않는다. 저장 버튼과 채팅 전 저장이 같은 줄을 쓴다.
 */
export function queueDrawingSave(path: string, task: () => Promise<boolean>): Promise<boolean> {
  const prev = saveQueues.get(path) ?? Promise.resolve(true);
  const run = prev.then(task, task).catch(() => false);
  saveQueues.set(path, run);
  void run.then(() => {
    if (saveQueues.get(path) === run) saveQueues.delete(path);
  });
  return run;
}

/** 탭을 옮겨도 남겨 두는 그림판 초안: 불러온 그림·획 목록(되돌리기 기록)·저장 상태. */
export interface DrawingDraft<B = ImageBitmap> {
  base: B;
  ops: DrawOp[];
  /** 획 목록이 바뀔 때마다 오르는 번호. */
  version: number;
  /** 마지막으로 저장에 성공한 번호. version 과 다르면 저장하지 않은 획이 있다. */
  savedVersion: number;
  /** 디스크에서 그림을 불러온 계보. 휴지통·새 그림으로 초안을 버리면 새 계보가 된다. */
  epoch: number;
  /** 그림을 읽을 때 서버가 준 파일 세대. 저장 요청에 실어 보낸다. */
  generation?: string;
}

const drafts = new Map<string, DrawingDraft>();
// 경로별로 지금 초안을 고칠 수 있는 편집기(마운트 세대). 탭을 다시 열면 새 편집기가 소유권을 가져간다.
const draftOwners = new Map<string, number>();
let nextDraftToken = 0;

/** 경로의 초안을 꺼낸다 (없으면 undefined). */
export function getDrawingDraft(path: string): DrawingDraft | undefined {
  return drafts.get(path);
}

/**
 * 편집기가 열릴 때 그 경로 초안의 소유권을 가져간다. 돌려준 토큰으로만 초안을 고칠 수 있어,
 * 이전 편집기의 늦은 저장 완료가 새 편집기의 획을 덮지 못한다.
 */
export function claimDrawingDraft(path: string): { token: number; draft: DrawingDraft | undefined } {
  nextDraftToken += 1;
  draftOwners.set(path, nextDraftToken);
  return { token: nextDraftToken, draft: drafts.get(path) };
}

/**
 * 경로의 초안을 남긴다. 편집기가 닫혀도(탭 전환) 다시 열 때 이어서 그린다.
 * 소유한 편집기가 아니면 남기지 않고 false. 같은 계보의 저장 번호는 줄이지 않는다.
 */
export function setDrawingDraft(path: string, token: number, draft: DrawingDraft): boolean {
  if (draftOwners.get(path) !== token) return false;
  const prev = drafts.get(path);
  const saved = prev && prev.epoch === draft.epoch ? Math.max(prev.savedVersion, draft.savedVersion) : draft.savedVersion;
  drafts.set(path, { ...draft, savedVersion: saved });
  return true;
}

/**
 * 저장이 끝났음을 초안에 적는다. 소유권과 상관없이 같은 계보 초안의 저장 번호만 올리고 획 목록은 건드리지 않는다.
 */
export function markDrawingSaved(path: string, epoch: number, version: number): void {
  const draft = drafts.get(path);
  if (draft && draft.epoch === epoch && draft.savedVersion < version) {
    drafts.set(path, { ...draft, savedVersion: version });
  }
}

/** 그림을 휴지통에 보냈거나 같은 경로에 새 그림을 만들 때 그 경로의 초안을 버린다 (다시 열면 디스크 그림을 읽는다). */
export function discardDrawingDraft(path: string): void {
  drafts.delete(path);
  draftOwners.delete(path);
}

/** 그림 읽기 응답·저장 요청의 파일 세대 헤더 (서버와 같은 이름). */
export const DRAWING_GENERATION_HEADER = "x-drawing-generation";

/**
 * 그림을 PNG 로 저장한다. 성공하면 true. `generation` 은 그림을 읽을 때 받은 파일 세대로,
 * 그 뒤 같은 경로의 파일이 휴지통·새 그림으로 바뀌었으면 서버가 저장을 거부한다.
 */
export async function saveDrawing(
  path: string,
  png: Blob,
  generation?: string,
  fetchFn: typeof fetch = fetch,
): Promise<boolean> {
  return (await saveDrawingStatus(path, png, generation, fetchFn)) === "saved";
}

/** 그림 저장 결과: 저장됨, 파일 세대 충돌(다른 곳에서 그림이 바뀜, 409), 그 밖의 실패. */
export type DrawingSaveStatus = "saved" | "conflict" | "failed";

/** 그림을 PNG 로 저장하고, 세대 충돌(409)을 일반 실패와 구분해 돌려준다. */
export async function saveDrawingStatus(
  path: string,
  png: Blob,
  generation?: string,
  fetchFn: typeof fetch = fetch,
): Promise<DrawingSaveStatus> {
  const headers: Record<string, string> = { "content-type": "image/png" };
  if (generation !== undefined) headers[DRAWING_GENERATION_HEADER] = generation;
  try {
    const res = await fetchFn(`/api/drawing?path=${encodeURIComponent(path)}`, {
      method: "PUT",
      headers,
      body: png,
    });
    if (res.ok) return "saved";
    return res.status === 409 ? "conflict" : "failed";
  } catch {
    return "failed";
  }
}

export type MemoDecision = { ok: true; path?: string } | { ok: false; error: string };

/** '읽은 내용 확인' 카드를 적용(문서 만들기)하거나 취소한다. 적용하면 만든 문서의 경로를 돌려준다. */
export async function decideDrawingMemo(
  action: "apply" | "cancel",
  id: string,
  fetchFn: typeof fetch = fetch,
): Promise<MemoDecision> {
  const failed = action === "apply" ? "메모로 문서를 만들지 못했어요." : "확인 카드를 취소하지 못했어요.";
  try {
    const res = await fetchFn(`/api/drawing/${action}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ id }),
    });
    const body = (await res.json()) as { path?: unknown; error?: unknown };
    if (!res.ok) return { ok: false, error: typeof body.error === "string" ? body.error : failed };
    return { ok: true, path: typeof body.path === "string" ? body.path : undefined };
  } catch {
    return { ok: false, error: failed };
  }
}

/** 확인 카드에 보일 결과 종류 이름. */
export function targetLabel(target: "ppt" | "xlsx"): string {
  return target === "xlsx" ? "엑셀" : "PPT";
}

/** 그림을 저장하지 못해 채팅을 보내지 않았을 때 보여 줄 문구. */
export const DRAWING_SAVE_FAILED = "그림을 저장하지 못해 채팅을 보내지 않았어요. 다시 시도해 주세요.";

/**
 * 채팅을 보내기 전에 활성 그림을 저장한다. 에이전트는 디스크의 png 를 읽으므로 화면의 획이 저장돼야 한다.
 * 그림 탭이 아니면 바로 true, 저장에 실패하면 false (채팅을 보내지 않는다).
 */
export async function saveDrawingBeforeChat(
  active: string | null,
  save: (path: string) => Promise<SaveResult>,
): Promise<boolean> {
  if (!active || !isDrawingPath(active)) return true;
  try {
    return (await save(active)) !== "failed";
  } catch {
    return false;
  }
}
