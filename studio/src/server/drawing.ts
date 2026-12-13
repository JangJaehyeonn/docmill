import { execFile } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { promises as fs } from "node:fs";
import path from "node:path";
import { deflateSync } from "node:zlib";
import { checkNewName, createNewFile, DRAWING_EXTENSIONS, resolveInWorkspace } from "./workspace.js";

/** 새 그림 캔버스 크기 (px). */
export const DRAWING_WIDTH = 960;
export const DRAWING_HEIGHT = 600;

/** 그림 저장 요청 본문의 최대 크기 (32MB). */
export const MAX_DRAWING_BYTES = 32 * 1024 * 1024;

/** 확인 카드에 보여 줄 메모 글자 수 상한. */
export const MEMO_PREVIEW_CHARS = 4000;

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

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }
  return table;
})();

function crc32(data: Buffer): number {
  let c = 0xffffffff;
  for (const byte of data) c = (CRC_TABLE[(c ^ byte) & 0xff] as number) ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

function chunk(tag: string, data: Buffer): Buffer {
  const body = Buffer.concat([Buffer.from(tag, "ascii"), data]);
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(body));
  return Buffer.concat([len, body, crc]);
}

/** 흰 바탕 빈 PNG (RGB 8비트)를 만든다. 같은 크기면 같은 바이트다. */
export function blankPng(width = DRAWING_WIDTH, height = DRAWING_HEIGHT): Buffer {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 2; // color type: RGB
  const row = Buffer.alloc(1 + width * 3, 0xff);
  row[0] = 0; // filter: none
  const raw = Buffer.concat(Array.from({ length: height }, () => row));
  return Buffer.concat([
    PNG_SIGNATURE,
    chunk("IHDR", ihdr),
    chunk("IDAT", deflateSync(raw)),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

/** 새 그림 이름으로 작업 폴더 안에 흰 바탕 `<이름>.png`를 만들고 상대 경로를 돌려준다. */
export async function createDrawing(workspace: string, rawName: string): Promise<string> {
  const name = checkNewName(rawName, "그림");
  const file = /\.png$/i.test(name) ? name : `${name}.png`;
  return createNewFile(workspace, file, blankPng(), "그림");
}

/** 그림을 옮긴 글을 남길 메모 경로: 같은 폴더의 `<그림 이름>.memo.md` (/ 구분 상대 경로). */
export function memoPathFor(drawingRel: string): string {
  const dir = path.posix.dirname(drawingRel);
  const stem = path.posix.basename(drawingRel, path.posix.extname(drawingRel));
  const file = `${stem}.memo.md`;
  return dir === "." ? file : `${dir}/${file}`;
}

/** 사용자 메시지에서 만들 결과 종류를 고른다: 엑셀·표 이야기면 xlsx, 아니면 PPT. */
export function drawingTarget(message: string): DrawingTarget {
  return /엑셀|xlsx|excel|스프레드|시트|표로/i.test(message) ? "xlsx" : "ppt";
}

/** 그림 탭이 활성일 때 에이전트 입력에 붙일 안내 줄. 그림은 에이전트가 읽고 파일은 docmill 도구가 만든다. */
export function drawingPromptLines(imageAbs: string, memoAbs: string, target: DrawingTarget): string[] {
  const doc = target === "xlsx" ? "엑셀" : "PPT";
  return [
    "",
    `활성 파일은 사용자가 그린 그림(png)입니다: ${imageAbs}`,
    `그림을 읽어 적힌 글·숫자·항목을 그대로 옮긴 Markdown 메모를 ${memoAbs} 파일에 쓰세요.`,
    target === "xlsx"
      ? "표는 `| 열 | 열 |` 표나 `이름: 값` 줄로 적으세요."
      : "슬라이드마다 `# 제목` 줄과 `- 항목` 줄로 적으세요.",
    "그림에 없는 숫자는 지어내지 마세요.",
    `${doc} 파일은 직접 만들지 마세요. 사용자가 '읽은 내용 확인' 카드에서 적용하면 studio가 이 메모로 ${doc}를 만듭니다.`,
  ];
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

/** 확인 카드를 기다리는 그림 메모 (ID → 메모 상대 경로·결과 종류). */
export interface PendingMemo {
  memo: string;
  target: DrawingTarget;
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
): Promise<{ id: string; memo: string; target: DrawingTarget; text: string } | null> {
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
  const id = randomUUID();
  store.set(id, { memo: rel, target });
  return { id, memo: rel, target, text: text.slice(0, MEMO_PREVIEW_CHARS) };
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
