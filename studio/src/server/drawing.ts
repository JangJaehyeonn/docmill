import { execFile } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { promises as fs, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import type { AgentStroke } from "./chat.js";
import { checkNewName, createNewFile, DRAWING_EXTENSIONS, resolveInWorkspace, WorkspaceError } from "./workspace.js";

/** 그림 저장 요청 본문의 최대 크기 (32MB). */
export const MAX_DRAWING_BYTES = 32 * 1024 * 1024;

/** 확인 카드를 기다리는 시간 (1시간). 지나면 대기 항목과 메모 사본을 지운다. */
export const MEMO_CONFIRM_TTL_MS = 60 * 60 * 1000;

/** 그림 읽기 응답과 저장 요청에 싣는 파일 세대 헤더. */
export const DRAWING_GENERATION_HEADER = "x-drawing-generation";

const PNG_SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

/** 그림을 옮긴 메모로 만들 결과 종류. */
export type DrawingTarget = "ppt" | "xlsx";

/** 그림판 탭으로 여는 그림 파일인지 확장자로 본다. */
export function isDrawingFile(rel: string): boolean {
  return DRAWING_EXTENSIONS.includes(path.extname(rel).toLowerCase());
}

/** PNG 시그니처로 시작하는지 확인한다. */
export function isPng(data: Buffer): boolean {
  return data.length > PNG_SIGNATURE.length && data.subarray(0, PNG_SIGNATURE.length).equals(PNG_SIGNATURE);
}

/**
 * 새 그림 이름으로 작업 폴더 안에 `<이름>.png`를 만들고 상대 경로를 돌려준다. 내용은 화면이 그린 빈 캔버스 PNG 다
 * (이후 저장과 같은 인코더로 만들어야 빈 그림끼리 픽셀이 같다).
 */
export async function createDrawing(workspace: string, rawName: string, png: Buffer): Promise<string> {
  const name = checkNewName(rawName, "그림");
  if (!isPng(png)) throw new WorkspaceError("PNG 그림이 아닙니다.");
  const file = /\.png$/i.test(name) ? name : `${name}.png`;
  return createNewFile(workspace, file, png, "그림");
}

/** 그림을 옮긴 글을 남길 메모 경로: 같은 폴더의 `<그림 이름>.memo.md` (/ 구분 상대 경로). */
export function memoPathFor(drawingRel: string): string {
  const dir = path.posix.dirname(drawingRel);
  const stem = path.posix.basename(drawingRel, path.posix.extname(drawingRel));
  const file = `${stem}.memo.md`;
  return dir === "." ? file : `${dir}/${file}`;
}

/**
 * 사용자 메시지에서 만들 결과 종류를 고른다. PPT·엑셀을 직접 말했으면 그것을 따르고(둘 다면 먼저 나온 쪽),
 * 말하지 않았을 때만 표 이야기(`표`·`시트`)로 xlsx 를 고른다. 아무 말도 없으면 PPT.
 */
export function drawingTarget(message: string): DrawingTarget {
  const ppt = message.search(/ppt|pptx|파워\s*포인트|powerpoint|슬라이드|발표\s*자료/i);
  const xlsx = message.search(/엑셀|xlsx|excel|스프레드\s*시트/i);
  if (ppt >= 0 && (xlsx < 0 || ppt < xlsx)) return "ppt";
  if (xlsx >= 0) return "xlsx";
  // '발표'·'대표'·'공표'·'표지'의 '표'는 표 요청이 아니다.
  return /시트|(?<![발대공])표(?!지)/.test(message) ? "xlsx" : "ppt";
}

/** 에이전트가 그림에 더할 획을 남길 파일: 같은 폴더의 `<그림 이름>.strokes.json` (/ 구분 상대 경로, FR-68). */
export function strokesPathFor(drawingRel: string): string {
  const dir = path.posix.dirname(drawingRel);
  const stem = path.posix.basename(drawingRel, path.posix.extname(drawingRel));
  const file = `${stem}.strokes.json`;
  return dir === "." ? file : `${dir}/${file}`;
}

/** 캔버스 픽셀 크기. */
export interface CanvasSize {
  width: number;
  height: number;
}

/** PNG 머리(IHDR)에서 그림 크기를 읽는다. PNG 가 아니면 null. */
export function pngSize(data: Buffer): CanvasSize | null {
  if (!isPng(data) || data.length < 24 || data.toString("latin1", 12, 16) !== "IHDR") return null;
  const width = data.readUInt32BE(16);
  const height = data.readUInt32BE(20);
  return width > 0 && height > 0 ? { width, height } : null;
}

/** 작업 폴더의 그림 파일 크기를 읽는다. 읽지 못하면 null. */
export async function drawingSize(abs: string): Promise<CanvasSize | null> {
  try {
    const handle = await fs.open(abs, "r");
    try {
      const buf = Buffer.alloc(24);
      await handle.read(buf, 0, 24, 0);
      return pngSize(buf);
    } finally {
      await handle.close();
    }
  } catch {
    return null;
  }
}

/** 획 파일 한도 (FR-68). */
export const MAX_STROKES = 500;
export const MAX_STROKE_POINTS = 20_000;
export const MIN_STROKE_WIDTH = 2;
export const MAX_STROKE_WIDTH = 12;
/** 이보다 큰 획 파일은 읽지 않고 거부한다. */
export const MAX_STROKES_FILE_BYTES = 4 * 1024 * 1024;

/** 그림 탭이 활성일 때 에이전트 입력에 붙일 안내 줄. 그림은 에이전트가 읽고 파일은 docmill 도구가 만든다. */
export function drawingPromptLines(
  imageAbs: string,
  memoAbs: string,
  target: DrawingTarget,
  strokes?: { abs: string; size: CanvasSize },
): string[] {
  const doc = target === "xlsx" ? "엑셀" : "PPT";
  const lines = [
    "",
    `활성 파일은 사용자가 그린 그림(png)입니다: ${imageAbs}`,
    `그림을 문서로 옮겨 달라는 요청이면, 그림을 읽어 적힌 글·숫자·항목을 그대로 옮긴 Markdown 메모를 ${memoAbs} 파일에 쓰세요.`,
    target === "xlsx"
      ? "표는 `| 열 | 열 |` 표나 `이름: 값` 줄로 적으세요."
      : "슬라이드마다 `# 제목` 줄과 `- 항목` 줄로 적으세요.",
    "그림에 없는 숫자는 지어내지 마세요.",
    `${doc} 파일은 직접 만들지 마세요. 사용자가 '읽은 내용 확인' 카드에서 적용하면 studio가 이 메모로 ${doc}를 만듭니다.`,
  ];
  if (!strokes) return lines;
  const { width, height } = strokes.size;
  return [
    ...lines,
    "",
    "그림에 무언가를 그려 달라는 요청(예: '곰 그려 줘', '오른쪽에 화살표 그려 줘')이면, 그림 파일은 바꾸지 말고",
    `더할 획만 ${strokes.abs} 파일에 JSON으로 쓰세요. 사용자가 '그림 미리보기' 카드에서 적용하면 studio가 그림에 더합니다.`,
    `캔버스 크기: 가로 ${width}px × 세로 ${height}px. 좌표는 캔버스 픽셀 기준이며 왼쪽 위가 [0, 0]입니다.`,
    `형식: {"version": 1, "strokes": [{"color": "#rrggbb", "width": 4, "points": [[x, y], [x, y]]}]}`,
    `- color는 #rrggbb 16진수 색, width는 ${MIN_STROKE_WIDTH}~${MAX_STROKE_WIDTH} 사이 펜 굵기, points는 이어 그릴 점 목록입니다.`,
    `- 획은 ${MAX_STROKES}개, 점은 모두 합쳐 ${MAX_STROKE_POINTS}개를 넘지 마세요. 낙서·아이콘·도식 수준으로 그리면 됩니다.`,
  ];
}

/** 획 파일 검사 결과: 캔버스 안으로 자른 획 목록 또는 거부 이유. */
export type StrokesCheck = { strokes: AgentStroke[] } | { error: string };

const clamp = (v: number, max: number): number => Math.min(Math.max(v, 0), max);

/**
 * 획 파일 내용을 검사한다 (FR-68). 형식이 틀리거나 색이 `#rrggbb`가 아니거나 굵기가 범위 밖이거나
 * 획·점이 한도를 넘으면 거부하고, 캔버스 밖 좌표는 가장자리로 자른다.
 */
export function checkStrokes(text: string, size: CanvasSize): StrokesCheck {
  const bad = (why: string): StrokesCheck => ({ error: `에이전트가 남긴 획 파일을 쓸 수 없어요: ${why}` });
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    return bad("JSON 형식이 아니에요.");
  }
  if (typeof data !== "object" || data === null || Array.isArray(data)) return bad("형식이 맞지 않아요.");
  const doc = data as { version?: unknown; strokes?: unknown };
  if (doc.version !== 1) return bad("version은 1이어야 해요.");
  if (!Array.isArray(doc.strokes)) return bad("strokes 목록이 없어요.");
  if (doc.strokes.length === 0) return bad("획이 없어요.");
  if (doc.strokes.length > MAX_STROKES) return bad(`획이 ${MAX_STROKES}개를 넘어요 (${doc.strokes.length}개).`);
  const out: AgentStroke[] = [];
  let total = 0;
  for (const [i, raw] of (doc.strokes as unknown[]).entries()) {
    const n = i + 1;
    if (typeof raw !== "object" || raw === null) return bad(`${n}번째 획의 형식이 맞지 않아요.`);
    const s = raw as { color?: unknown; width?: unknown; points?: unknown };
    if (typeof s.color !== "string" || !/^#[0-9a-fA-F]{6}$/.test(s.color)) {
      return bad(`${n}번째 획의 색은 #rrggbb 형식이어야 해요.`);
    }
    if (typeof s.width !== "number" || !(s.width >= MIN_STROKE_WIDTH && s.width <= MAX_STROKE_WIDTH)) {
      return bad(`${n}번째 획의 굵기는 ${MIN_STROKE_WIDTH}~${MAX_STROKE_WIDTH}이어야 해요.`);
    }
    if (!Array.isArray(s.points) || s.points.length === 0) return bad(`${n}번째 획에 점이 없어요.`);
    total += s.points.length;
    if (total > MAX_STROKE_POINTS) return bad(`점이 모두 ${MAX_STROKE_POINTS}개를 넘어요.`);
    const points: [number, number][] = [];
    for (const p of s.points as unknown[]) {
      if (!Array.isArray(p) || p.length !== 2 || !p.every((v) => typeof v === "number" && Number.isFinite(v))) {
        return bad(`${n}번째 획의 점은 [x, y] 숫자 쌍이어야 해요.`);
      }
      const [x, y] = p as [number, number];
      points.push([clamp(x, size.width), clamp(y, size.height)]);
    }
    out.push({ color: s.color.toLowerCase(), width: s.width, points });
  }
  return { strokes: out };
}

/**
 * 에이전트가 끝난 뒤 획 파일이 새로 생겼거나 바뀌었으면 읽어 검사하고 지운다 (FR-68).
 * 그대로이거나 일반 파일이 아니면(심볼릭 링크 등) null. 검사에 실패해도 파일은 지운다.
 */
export async function takeDrawingStrokes(
  abs: string,
  before: string | null,
  size: CanvasSize,
): Promise<StrokesCheck | null> {
  let info;
  try {
    info = await fs.lstat(abs);
  } catch {
    return null; // 파일이 없다
  }
  if (!info.isFile()) return null;
  let result: StrokesCheck | null;
  try {
    if (info.size > MAX_STROKES_FILE_BYTES) {
      result = { error: "에이전트가 남긴 획 파일을 쓸 수 없어요: 파일이 너무 커요." };
    } else {
      const raw = await fs.readFile(abs);
      const hash = createHash("sha256").update(raw).digest("hex");
      if (`${hash}:${info.mtimeMs}:${info.size}` === before) return null;
      result = checkStrokes(raw.toString("utf-8"), size);
    }
  } catch {
    result = { error: "에이전트가 남긴 획 파일을 읽지 못했어요." };
  }
  try {
    await fs.rm(abs, { force: true });
  } catch {
    return { error: "에이전트가 남긴 획 파일을 지우지 못했어요. 파일을 직접 지워 주세요." };
  }
  return result;
}

/** 메모 파일의 현재 상태 (내용 해시·수정 시각). 없으면 null. */
export async function memoStamp(abs: string): Promise<string | null> {
  try {
    const info = await fs.lstat(abs);
    if (!info.isFile()) return null;
    const hash = createHash("sha256").update(await fs.readFile(abs)).digest("hex");
    return `${hash}:${info.mtimeMs}:${info.size}`;
  } catch {
    return null;
  }
}

/** 확인 카드를 기다리는 그림 메모 (ID → 메모 상대 경로·결과 종류·확인 시점 사본). */
export interface PendingMemo {
  memo: string;
  target: DrawingTarget;
  /** 카드를 만들 때 떠 둔 메모 사본의 절대 경로 (원래 파일 이름 유지). 적용은 이 사본으로 한다. */
  snapshot: string;
  /** 이 시각(ms)이 지나면 만료된 카드로 보고 지운다 (새로고침 등으로 카드를 잃은 경우). */
  expires: number;
}

/** 확인 카드가 보여 준 메모 내용을 ID별 임시 폴더에 원래 파일 이름으로 떠 둔다. */
async function snapshotMemo(text: string, fileName: string): Promise<string> {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "docmill-memo-"));
  const file = path.join(dir, fileName);
  await fs.writeFile(file, text, { encoding: "utf-8", flag: "wx" });
  return file;
}

/** 적용을 마쳤거나 취소한 카드의 메모 사본을 지운다. */
export async function dropMemoSnapshot(pending: PendingMemo): Promise<void> {
  await fs.rm(path.dirname(pending.snapshot), { recursive: true, force: true });
}

/** 만료된 카드인지 본다. */
export function isMemoExpired(pending: PendingMemo, now: number): boolean {
  return pending.expires <= now;
}

/** 만료된 확인 카드의 대기 항목과 메모 사본을 함께 지운다. 기다리는 정상 카드는 그대로 둔다. */
export async function pruneExpiredMemos(store: Map<string, PendingMemo>, now: number): Promise<void> {
  const expired = [...store.entries()].filter(([, p]) => isMemoExpired(p, now));
  for (const [id, pending] of expired) {
    store.delete(id);
    await dropMemoSnapshot(pending);
  }
}

/** 서버를 끝낼 때 남은 확인 카드의 대기 항목과 사본을 모두 지운다 (프로세스가 끝나면 카드도 쓸 수 없다). */
export function dropAllMemoSnapshotsSync(store: Map<string, PendingMemo>): void {
  for (const pending of store.values()) {
    rmSync(path.dirname(pending.snapshot), { recursive: true, force: true });
  }
  store.clear();
}

/**
 * 에이전트가 끝난 뒤 그림 메모가 새로 생겼거나 바뀌었으면 확인 카드 정보를 만들어 대기 목록에 넣는다.
 * 메모가 작업 폴더 밖(심볼릭 링크 등)이거나 그대로면 null.
 */
export async function pickDrawingMemo(
  store: Map<string, PendingMemo>,
  root: string,
  memoRel: string,
  before: string | null,
  target: DrawingTarget,
  now: number = Date.now(),
): Promise<{ id: string; memo: string; target: DrawingTarget; text: string } | null> {
  // 새 카드를 만들 때마다 만료된 카드(새로고침으로 잃은 카드 등)의 사본을 정리한다.
  await pruneExpiredMemos(store, now);
  const abs = path.join(root, ...memoRel.split("/"));
  const after = await memoStamp(abs);
  if (after === null || after === before) return null;
  let rel: string;
  try {
    rel = await resolveInWorkspace(root, memoRel);
  } catch {
    return null;
  }
  const text = await fs.readFile(path.join(root, ...rel.split("/")), "utf-8");
  const snapshot = await snapshotMemo(text, path.posix.basename(rel));
  const id = randomUUID();
  store.set(id, { memo: rel, target, snapshot, expires: now + MEMO_CONFIRM_TTL_MS });
  return { id, memo: rel, target, text };
}

/**
 * 메모로 만든 문서를 둘 출력 폴더(`<작업 폴더>/<sub>`)를 준비하고, 실제 경로가 작업 폴더 안일 때만 돌려준다.
 * 출력 폴더가 작업 폴더 밖을 가리키는 심볼릭 링크면 null (문서를 밖에 만들지 않는다). `root` 는 realpath 여야 한다.
 */
export async function safeOutputDir(root: string, sub: string): Promise<string | null> {
  const dir = path.join(root, sub);
  try {
    await fs.mkdir(dir, { recursive: true });
    const real = await fs.realpath(dir);
    if (!(await fs.stat(real)).isDirectory()) return null;
    const rel = path.relative(root, real);
    if (rel === "" || rel.startsWith("..") || path.isAbsolute(rel)) return null;
    return real;
  } catch {
    return null;
  }
}

/** `docmill memo-doc` 결과: 만든 파일 경로 또는 실패 이유. */
export type MemoDocResult = { path: string } | { error: string };

/** `docmill memo-doc` 가 출력한 JSON 을 결과로 바꾼다. */
export function parseMemoDoc(stdout: string): MemoDocResult {
  try {
    const data = JSON.parse(stdout) as { path?: unknown; error?: unknown };
    if (typeof data.error === "string") return { error: data.error };
    if (typeof data.path === "string") return { path: data.path };
  } catch {
    // fall through
  }
  return { error: "메모로 문서를 만든 결과를 읽지 못했어요." };
}

/** docmill 도구 memo_to_ppt·memo_to_xlsx(FR-66)를 CLI(`docmill memo-doc`)로 불러 메모로 문서를 만든다. */
export function runMemoDoc(
  memoAbs: string,
  target: DrawingTarget,
  outDir: string,
  cwd: string,
  timeoutMs = 120_000,
): Promise<MemoDocResult> {
  return new Promise((resolve) => {
    execFile(
      "docmill",
      ["memo-doc", memoAbs, "--kind", target, "--out-dir", outDir],
      { cwd, timeout: timeoutMs, encoding: "utf-8", env: { ...process.env, PYTHONIOENCODING: "utf-8" } },
      (err, stdout) => {
        const parsed = parseMemoDoc(String(stdout ?? ""));
        if (err && !("error" in parsed)) resolve({ error: "메모로 문서를 만들지 못했어요." });
        else resolve(parsed);
      },
    );
  });
}

/**
 * 경로별 그림 파일 세대. 휴지통 이동·되돌리기·새 그림 만들기로 같은 경로의 파일이 바뀔 때 오른다.
 * 저장 요청은 읽을 때 받은 세대를 실어 보내고, 서버는 잠금 안에서 세대를 비교해 옛 파일 대상 저장을 거부한다.
 */
export class DrawingGenerations {
  private readonly gens = new Map<string, number>();

  /** 경로의 지금 세대 (기록이 없으면 "0"). */
  current(rel: string): string {
    return String(this.gens.get(rel) ?? 0);
  }

  /** 경로의 파일이 바뀌었음을 적어 세대를 올린다. */
  bump(rel: string): void {
    this.gens.set(rel, (this.gens.get(rel) ?? 0) + 1);
  }

  /**
   * 요청 세대로 저장해도 되는지. 서버가 그 경로의 세대 변화를 모르면(서버 재시작 등) 허용하고,
   * 알면 요청 세대가 지금 세대와 같을 때만 허용한다.
   */
  accepts(rel: string, requested: string | undefined): boolean {
    return !this.gens.has(rel) || requested === this.current(rel);
  }
}

const pathLocks = new Map<string, Promise<void>>();

/**
 * 같은 경로(획 파일)를 쓰는 작업을 차례로 실행하게 잠근다. 돌려받은 함수를 부르면 잠금이 풀린다 (FR-68).
 * 같은 그림의 두 채팅이 한 획 파일을 덮어쓰거나 서로의 획을 가져가지 않게 한다.
 */
export async function lockPath(key: string): Promise<() => void> {
  const prev = pathLocks.get(key) ?? Promise.resolve();
  let release: () => void = () => undefined;
  const mine = new Promise<void>((resolve) => {
    release = resolve;
  });
  const tail = prev.then(() => mine);
  pathLocks.set(key, tail);
  await prev;
  return () => {
    release();
    if (pathLocks.get(key) === tail) pathLocks.delete(key);
  };
}
