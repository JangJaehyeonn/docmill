import { promises as fs } from "node:fs";
import { createHash, randomBytes } from "node:crypto";
import http from "node:http";
import path from "node:path";
import {
  buildEditorConfig,
  signPath,
  verifyPathSig,
  documentKey,
  isOnlyofficeFile,
  normalizeUrl,
  rebaseDownloadUrl,
  replaceFile,
  shouldSave,
} from "./onlyoffice.js";
import {
  buildPrompt,
  defaultAgentCommand,
  OUTPUT_SUBDIR,
  runAgent,
  writeLimitArgs,
  type ChatEvent,
  type ChatRequest,
} from "./chat.js";
import {
  applyPreview,
  cancelPreview,
  parsePreview,
  registerPreview,
  type PendingPreview,
} from "./preview.js";
import { hasInsertJournal, isCellRange, runInsert, runRecover } from "./dropin.js";
import { linkStatus, runRefresh, sourcesInside } from "./links.js";
import { countLinkedDocs, runTrash } from "./trash.js";
import { maskInput, registeredNames, unmaskFile, unmaskText, type MaskTable } from "./mask.js";
import { addRecent, listRecent } from "./recent.js";
import { convertToPdf, failedChecks, failureLine, parseKind, pdfTargetOf, runExportDoc, writePdf } from "./export.js";
import { runPreflight } from "./preflight.js";
import { isHwpFile, serveRhwp } from "./rhwp.js";
import { fetchSimilar } from "./similar.js";
import { fetchSuggestions } from "./suggest.js";
import { readSettings, settingsLines, writeSettings } from "./settings.js";
import { createMemo, listFiles, resolveInWorkspace, resolveMemo, WorkspaceError } from "./workspace.js";
import { sentenceRefs } from "./sentences.js";
import {
  createDrawing,
  DRAWING_GENERATION_HEADER,
  DrawingGenerations,
  drawingPromptLines,
  drawingSize,
  drawingTarget,
  dropAllMemoSnapshotsSync,
  dropMemoSnapshot,
  isDrawingFile,
  isMemoExpired,
  isPng,
  MAX_DRAWING_BYTES,
  memoPathFor,
  memoStamp,
  pickDrawingMemo,
  runMemoDoc,
  safeOutputDir,
  strokesPathFor,
  lockPath,
  takeDrawingStrokes,
  type CanvasSize,
  type PendingMemo,
} from "./drawing.js";

export interface AppOptions {
  workspace: string;
  recentFile: string;
  clientDir: string;
  /** 문서 서버(ONLYOFFICE) 주소. 없으면 연결 안내를 보여준다. */
  onlyofficeUrl?: string;
  /** 문서 서버가 studio 서버에 접근할 때 쓰는 호스트. */
  publicHost?: string;
  /** /onlyoffice/* 주소 서명용 비밀값. 없으면 프로세스마다 새로 만든다. */
  secret?: string;
  /** 채팅 에이전트 명령(DOCMILL_STUDIO_AGENT_CMD). 없으면 claude CLI. */
  agentCmd?: string;
  /** rhwp 편집기 빌드 폴더(RHWP_STUDIO_DIST). `/rhwp/` 아래로 내보낸다. */
  rhwpDist?: string;
  /** 강제 저장 뒤 문서 서버 콜백이 파일을 쓸 때까지 기다리는 시간(ms). 기본 30초. */
  saveWaitMs?: number;
  /** 강제 저장이 error 1(편집 세션 없음)을 돌려줄 때 다시 시도하는 시간(초). 기본 5초. */
  forceSaveRetryOneSec?: number;
}

/** 한글 파일 저장 요청 본문의 최대 크기 (256MB). */
const MAX_HWP_BYTES = 256 * 1024 * 1024;

/** 편집기 세션의 문서 키 (강제 저장 요청에 쓴다). 경로별로 가장 최근 키를 기억한다. */
const sessionKeys = new Map<string, string>();
const fileLocks = new Map<string, Promise<void>>();

/** 같은 문서에 대한 저장 반영과 숫자 갱신을 한 번에 하나씩 차례로 실행한다. */
async function withFileLock<T>(rel: string, fn: () => Promise<T>): Promise<T> {
  const prev = fileLocks.get(rel) ?? Promise.resolve();
  let release!: () => void;
  const mine = new Promise<void>((r) => (release = r));
  const tail = prev.then(() => mine);
  fileLocks.set(rel, tail);
  await prev;
  try {
    return await fn();
  } finally {
    release();
    if (fileLocks.get(rel) === tail) fileLocks.delete(rel);
  }
}

/**
 * 강제 저장 요청별 대기자 (요청 토큰 → 결과 알림). 토큰은 forcesave 명령의 userdata로 보내고,
 * 문서 서버가 그 저장의 콜백에 userdata로 돌려준다. 문서 서버는 명령을 접수만 하고 파일은 나중에
 * 콜백으로 보내므로, 저장 응답을 "이 요청의" 콜백 처리 뒤로 미뤄야 저장 직후 디스크 파일을 읽는 쪽
 * (보내기 전 점검 등)이 최신 내용을 본다. 앞선 저장의 콜백은 뒤 요청을 깨우지 않는다.
 */
const saveWaiters = new Map<string, (ok: boolean) => void>();

interface SaveWait {
  token: string;
  promise: Promise<boolean | null>;
  /** 명령이 접수된 뒤 호출해 콜백 대기 시간을 잰다. 시간이 지나면 promise가 null로 끝난다. */
  start: (ms: number) => void;
  cancel: () => void;
}

/** 강제 저장 한 번의 콜백 결과를 기다린다 (명령을 보내기 전에 만들어 빠른 콜백도 놓치지 않는다). */
function waitForSaved(): SaveWait {
  const token = randomBytes(12).toString("hex");
  let timer: NodeJS.Timeout | undefined;
  let done: (ok: boolean | null) => void = () => undefined;
  const promise = new Promise<boolean | null>((resolve) => {
    done = resolve;
  });
  const finish = (ok: boolean | null): void => {
    if (timer) clearTimeout(timer);
    saveWaiters.delete(token);
    done(ok);
  };
  saveWaiters.set(token, (ok) => finish(ok));
  return {
    token,
    promise,
    start: (ms) => {
      if (saveWaiters.has(token)) timer = setTimeout(() => finish(null), ms);
    },
    cancel: () => finish(null),
  };
}

/** 저장 콜백 처리 결과를 그 요청을 기다리던 쪽에만 알린다. */
function notifySaveWaiter(token: unknown, ok: boolean): void {
  if (typeof token === "string") saveWaiters.get(token)?.(ok);
}

/** 적용·취소를 기다리는 미리보기 (ID → 원본·사본). */
const pendingPreviews = new Map<string, PendingPreview>();

/** '읽은 내용 확인' 카드를 기다리는 그림 메모 (ID → 메모·결과 종류, FR-67). */
const pendingMemos = new Map<string, PendingMemo>();
/** 경로별 그림 파일 세대 (옛 파일을 대상으로 한 늦은 저장을 거부한다). */
const drawingGenerations = new DrawingGenerations();

const NO_SERVER_ERROR = "문서 서버에 연결되지 않아 PDF로 내보낼 수 없어요.";

const MIME: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".svg": "image/svg+xml",
  ".json": "application/json; charset=utf-8",
};

function sendJson(res: http.ServerResponse, status: number, body: unknown): void {
  res.writeHead(status, { "content-type": "application/json; charset=utf-8" });
  res.end(JSON.stringify(body));
}

async function readBody(req: http.IncomingMessage): Promise<unknown> {
  const chunks: Buffer[] = [];
  for await (const chunk of req) chunks.push(chunk as Buffer);
  try {
    return JSON.parse(Buffer.concat(chunks).toString("utf-8"));
  } catch {
    return {};
  }
}

/** 설정 저장 본문: JSON 객체만 받는다. 구문 오류나 객체가 아니면 null. */
async function readJsonObject(req: http.IncomingMessage): Promise<Record<string, unknown> | null> {
  const chunks: Buffer[] = [];
  for await (const chunk of req) chunks.push(chunk as Buffer);
  try {
    const parsed: unknown = JSON.parse(Buffer.concat(chunks).toString("utf-8"));
    return typeof parsed === "object" && parsed !== null && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

async function handleApi(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
  pathname: string,
  query: URLSearchParams,
): Promise<void> {
  if (req.method === "GET" && pathname === "/api/files") {
    return sendJson(res, 200, { files: await listFiles(opts.workspace) });
  }
  if (req.method === "GET" && pathname === "/api/recent") {
    const root = await fs.realpath(opts.workspace);
    const recent = await listRecent(opts.recentFile, root);
    const existing: string[] = [];
    for (const rel of recent) {
      try {
        existing.push(await resolveInWorkspace(root, rel));
      } catch {
        // 지워졌거나 열 수 없는 파일은 목록에서 뺀다.
      }
    }
    return sendJson(res, 200, { recent: existing });
  }
  if (req.method === "POST" && pathname === "/api/open") {
    const body = (await readBody(req)) as { path?: unknown };
    if (typeof body.path !== "string" || body.path === "") {
      return sendJson(res, 400, { error: "열 파일 경로가 없습니다." });
    }
    try {
      const rel = await resolveInWorkspace(opts.workspace, body.path);
      await addRecent(opts.recentFile, await fs.realpath(opts.workspace), rel);
      return sendJson(res, 200, { path: rel, name: path.posix.basename(rel) });
    } catch (err) {
      if (err instanceof WorkspaceError) return sendJson(res, 403, { error: err.message });
      throw err;
    }
  }
  if (pathname === "/api/memo/new" && req.method === "POST") return newMemo(opts, req, res);
  if (pathname === "/api/memo") return memoFile(opts, req, res, query);
  if (pathname === "/api/drawing/new" && req.method === "POST") return newDrawing(opts, req, res, query);
  if (pathname === "/api/drawing") return drawingFile(opts, req, res, query);
  if (req.method === "POST" && pathname === "/api/drawing/apply") return decideMemo(opts, req, res, "apply");
  if (req.method === "POST" && pathname === "/api/drawing/cancel") return decideMemo(opts, req, res, "cancel");
  if (req.method === "GET" && pathname === "/api/settings") {
    return sendJson(res, 200, await readSettings(await fs.realpath(opts.workspace)));
  }
  if (req.method === "PUT" && pathname === "/api/settings") {
    if (!String(req.headers["content-type"] ?? "").startsWith("application/json")) {
      return sendJson(res, 415, { error: "요청 형식이 맞지 않습니다." });
    }
    const body = await readJsonObject(req);
    if (body === null) return sendJson(res, 400, { error: "설정 형식이 맞지 않습니다." });
    const saved = await writeSettings(await fs.realpath(opts.workspace), body);
    return sendJson(res, 200, saved);
  }
  if (req.method === "GET" && pathname === "/api/onlyoffice") {
    return sendJson(res, 200, { url: normalizeUrl(opts.onlyofficeUrl) });
  }
  if (req.method === "GET" && pathname === "/api/editor-config") {
    return editorConfig(opts, req, res, query);
  }
  if (req.method === "GET" && pathname === "/api/suggest") {
    const file = await resolveQuery(opts, res, query);
    if (!file) return;
    return sendJson(res, 200, { suggestions: await fetchSuggestions(file.abs) });
  }
  if (req.method === "GET" && pathname === "/api/similar") {
    const q = (query.get("q") ?? "").trim();
    if (q === "") return sendJson(res, 400, { error: "작업 이름을 입력하세요." });
    return sendJson(res, 200, { similar: await fetchSimilar(await fs.realpath(opts.workspace), q) });
  }
  if (req.method === "GET" && pathname === "/api/preflight") {
    const file = await resolveQuery(opts, res, query);
    if (!file) return;
    return sendJson(res, 200, await runPreflight(file.abs, await fs.realpath(opts.workspace)));
  }
  if (req.method === "GET" && pathname === "/api/links") {
    const file = await resolveQuery(opts, res, query);
    if (!file) return;
    const root = await fs.realpath(opts.workspace);
    return sendJson(res, 200, { sources: await linkStatus(root, file.abs) });
  }
  if (req.method === "GET" && pathname === "/api/sentences") {
    const file = await resolveQuery(opts, res, query);
    if (!file) return;
    const root = await fs.realpath(opts.workspace);
    return sendJson(res, 200, { sentences: await sentenceRefs(root, file.abs) });
  }
  if (req.method === "GET" && pathname === "/api/trash-info") {
    const file = await resolveQuery(opts, res, query);
    if (!file) return;
    const root = await fs.realpath(opts.workspace);
    return sendJson(res, 200, { linked: await countLinkedDocs(root, file.rel) });
  }
  if (req.method === "POST" && pathname === "/api/trash") return moveToTrash(opts, req, res, "trash");
  if (req.method === "POST" && pathname === "/api/trash/restore") {
    return moveToTrash(opts, req, res, "restore");
  }
  if (req.method === "POST" && pathname === "/api/links/refresh") return refreshLinks(opts, req, res);
  if (req.method === "POST" && pathname === "/api/export") return exportDocument(opts, req, res);
  if (req.method === "POST" && pathname === "/api/insert-range") return insertRange(opts, req, res);
  if (req.method === "POST" && pathname === "/api/chat") return chat(opts, req, res);
  if (req.method === "POST" && pathname === "/api/preview/apply") {
    return decide(opts, req, res, "apply");
  }
  if (req.method === "POST" && pathname === "/api/preview/cancel") {
    return decide(opts, req, res, "cancel");
  }
  if (pathname === "/api/hwp") return hwpFile(opts, req, res, query);
  if (req.method === "POST" && pathname === "/api/save") {
    return forceSave(opts, res, query);
  }
  sendJson(res, 404, { error: "알 수 없는 요청입니다." });
}

/** 새 메모를 만든다: 작업 폴더 안에 `<이름>.md` 빈 파일. */
async function newMemo(opts: AppOptions, req: http.IncomingMessage, res: http.ServerResponse): Promise<void> {
  if (!String(req.headers["content-type"] ?? "").startsWith("application/json")) {
    return sendJson(res, 415, { error: "요청 형식이 맞지 않습니다." });
  }
  const body = await readJsonObject(req);
  if (body === null) return sendJson(res, 400, { error: "요청 형식이 맞지 않습니다." });
  let rel: string;
  try {
    rel = await createMemo(opts.workspace, typeof body.name === "string" ? body.name : "");
  } catch (err) {
    if (err instanceof WorkspaceError) return sendJson(res, 400, { error: err.message });
    throw err;
  }
  try {
    await addRecent(opts.recentFile, await fs.realpath(opts.workspace), rel);
  } catch (err) {
    // 메모는 이미 만들어졌으므로 최근 기록 실패는 기록만 하고 생성 결과를 돌려준다.
    console.error("최근 파일 기록 실패:", err);
  }
  sendJson(res, 200, { path: rel, name: path.posix.basename(rel) });
}

/** 메모가 아직 있을 때만 내용을 교체한다. 없으면 만들지 않고 false 를 돌려준다. */
export async function writeExistingMemo(abs: string, data: Buffer): Promise<boolean> {
  try {
    if (!(await fs.lstat(abs)).isFile()) return false;
  } catch {
    return false;
  }
  await replaceFile(abs, data);
  return true;
}

/** 메모 읽기(GET)와 저장(PUT, JSON `{text}`). */
async function memoFile(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
  query: URLSearchParams,
): Promise<void> {
  let abs: string;
  try {
    abs = await resolveMemo(opts.workspace, query.get("path") ?? "");
  } catch (err) {
    if (err instanceof WorkspaceError) return sendJson(res, 403, { error: err.message });
    throw err;
  }
  if (req.method === "GET") {
    const data = await fs.readFile(abs);
    let text: string;
    try {
      // 다른 인코딩을 대체 문자로 바꿔 열면 저장할 때 원본이 깨지므로 UTF-8 만 연다.
      text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(data);
    } catch {
      return sendJson(res, 415, { error: "UTF-8 텍스트 메모만 열 수 있습니다." });
    }
    return sendJson(res, 200, { text });
  }
  if (req.method === "PUT") {
    if (!String(req.headers["content-type"] ?? "").startsWith("application/json")) {
      return sendJson(res, 415, { error: "요청 형식이 맞지 않습니다." });
    }
    const body = await readJsonObject(req);
    if (body === null || typeof body.text !== "string") {
      return sendJson(res, 400, { error: "저장할 내용이 없습니다." });
    }
    const data = Buffer.from(body.text, "utf-8");
    const rel = path.relative(await fs.realpath(opts.workspace), abs).split(path.sep).join("/");
    // 휴지통 이동과 같은 잠금 안에서 확인하고 교체해, 지운 메모를 되살리지 않는다.
    const saved = await withFileLock(rel, () => writeExistingMemo(abs, data));
    if (!saved) return sendJson(res, 404, { error: "메모 파일이 없어 저장하지 못했습니다." });
    return sendJson(res, 200, { ok: true });
  }
  sendJson(res, 405, { error: "지원하지 않는 요청입니다." });
}

/** 새 그림을 만든다: 화면이 보낸 빈 캔버스 PNG(본문, image/png)로 작업 폴더 안에 `<이름>.png`. */
async function newDrawing(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
  query: URLSearchParams,
): Promise<void> {
  if (req.headers["content-type"] !== "image/png") {
    return sendJson(res, 415, { error: "요청 형식이 맞지 않습니다." });
  }
  const data = await readBytes(req, MAX_DRAWING_BYTES);
  if (!data) return sendJson(res, 413, { error: "그림이 너무 큽니다." });
  let rel: string;
  try {
    rel = await createDrawing(opts.workspace, query.get("name") ?? "", data);
  } catch (err) {
    if (err instanceof WorkspaceError) return sendJson(res, 400, { error: err.message });
    throw err;
  }
  // 같은 경로의 옛 그림을 대상으로 한 늦은 저장이 새 그림을 덮지 않게 세대를 올린다.
  drawingGenerations.bump(rel);
  try {
    await addRecent(opts.recentFile, await fs.realpath(opts.workspace), rel);
  } catch (err) {
    console.error("최근 파일 기록 실패:", err);
  }
  sendJson(res, 200, { path: rel, name: path.posix.basename(rel) });
}

/** 그림 읽기(GET)와 저장(PUT, image/png). 저장은 이미 있는 그림 파일만 통째로 바꾼다. */
async function drawingFile(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
  query: URLSearchParams,
): Promise<void> {
  if (req.method !== "GET" && req.method !== "PUT") {
    return sendJson(res, 405, { error: "지원하지 않는 요청입니다." });
  }
  const file = await resolveQuery(opts, res, query);
  if (!file) return;
  if (!isDrawingFile(file.rel)) return sendJson(res, 400, { error: "그림 파일(png)이 아닙니다." });
  if (req.method === "GET") {
    res.writeHead(200, {
      "content-type": "image/png",
      "cache-control": "no-store",
      [DRAWING_GENERATION_HEADER]: drawingGenerations.current(file.rel),
    });
    res.end(await fs.readFile(file.abs));
    return;
  }
  // 다른 웹페이지가 몰래 보내는 저장 요청을 막기 위해 단순 요청 형식이 아닌 것만 받는다.
  if (req.headers["content-type"] !== "image/png") {
    return sendJson(res, 415, { error: "저장 형식이 맞지 않습니다." });
  }
  const data = await readBytes(req, MAX_DRAWING_BYTES);
  if (!data) return sendJson(res, 413, { error: "그림이 너무 큽니다." });
  if (!isPng(data)) return sendJson(res, 400, { error: "PNG 그림이 아닙니다." });
  const requested = req.headers[DRAWING_GENERATION_HEADER];
  // 휴지통 이동과 같은 잠금 안에서 확인하고 교체해, 지운 그림을 되살리지 않는다.
  // 읽은 뒤 휴지통·새 그림으로 같은 경로의 파일이 바뀌었으면(세대가 다르면) 새 파일을 덮지 않는다.
  const saved = await withFileLock(file.rel, async () => {
    if (!drawingGenerations.accepts(file.rel, typeof requested === "string" ? requested : undefined)) return "stale";
    return (await writeExistingMemo(file.abs, data)) ? "ok" : "missing";
  });
  if (saved === "stale") {
    return sendJson(res, 409, { error: "그림 파일이 바뀌어 저장하지 않았어요. 그림을 다시 열어 주세요." });
  }
  if (saved === "missing") return sendJson(res, 404, { error: "그림 파일이 없어 저장하지 못했습니다." });
  sendJson(res, 200, { ok: true, bytes: data.length });
}

/**
 * '읽은 내용 확인' 카드의 적용·취소 (FR-67). 적용하면 그 메모로 docmill 도구(memo_to_ppt·memo_to_xlsx)를
 * 불러 작업 폴더의 `결과/`에 문서를 만들고 상대 경로를 돌려준다. 취소하면 아무 파일도 만들지 않는다.
 */
async function decideMemo(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
  action: "apply" | "cancel",
): Promise<void> {
  if (!String(req.headers["content-type"] ?? "").startsWith("application/json")) {
    return sendJson(res, 415, { error: "요청 형식이 맞지 않습니다." });
  }
  const body = (await readBody(req)) as { id?: unknown };
  const id = typeof body.id === "string" ? body.id : "";
  const pending = pendingMemos.get(id);
  // 이미 없어진(만료·처리된) 카드의 취소는 성공으로 처리해 화면이 카드를 닫을 수 있게 한다.
  if (!pending && action === "cancel") return sendJson(res, 200, { ok: true });
  if (!pending) return sendJson(res, 404, { error: "확인을 기다리는 메모가 아닙니다." });
  // 처리 전에 ID 를 가져가 같은 카드의 겹친 결정을 막는다.
  pendingMemos.delete(id);
  if (isMemoExpired(pending, Date.now())) {
    await dropMemoSnapshot(pending);
    if (action === "cancel") return sendJson(res, 200, { ok: true });
    return sendJson(res, 404, { error: "확인 시간이 지났어요. 그림 탭에서 다시 채팅해 주세요." });
  }
  if (action === "cancel") {
    await dropMemoSnapshot(pending);
    return sendJson(res, 200, { ok: true });
  }
  const root = await fs.realpath(opts.workspace);
  // 지금 메모 파일이 아니라 카드에 보여 준 내용의 사본으로 만든다 (뒤이은 채팅이 메모를 바꿔도 카드와 같다).
  // 출력 폴더의 실제 경로가 작업 폴더 안인지 문서를 만들기 전에 확인한다 (밖을 가리키는 링크면 만들지 않는다).
  const outDir = await safeOutputDir(root, OUTPUT_SUBDIR);
  if (!outDir) {
    pendingMemos.set(id, pending);
    return sendJson(res, 403, { error: `'${OUTPUT_SUBDIR}' 폴더가 작업 폴더 밖을 가리켜 문서를 만들지 않았어요.` });
  }
  const made = await runMemoDoc(pending.snapshot, pending.target, outDir, root);
  if ("error" in made) {
    pendingMemos.set(id, pending); // nothing was written: allow retry
    return sendJson(res, 502, { error: made.error });
  }
  await dropMemoSnapshot(pending);
  try {
    const rel = await resolveInWorkspace(root, made.path);
    sendJson(res, 200, { ok: true, path: rel });
  } catch {
    sendJson(res, 502, { error: "만든 문서가 작업 폴더 밖에 있어 열 수 없어요." });
  }
}

/** 미리보기 적용·취소. 서버가 만든 미리보기 ID 만 받는다. */
async function decide(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
  action: "apply" | "cancel",
): Promise<void> {
  if (!String(req.headers["content-type"] ?? "").startsWith("application/json")) {
    return sendJson(res, 415, { error: "요청 형식이 맞지 않습니다." });
  }
  const body = (await readBody(req)) as { id?: unknown };
  const root = await fs.realpath(opts.workspace);
  const id = typeof body.id === "string" ? body.id : "";
  try {
    if (action === "apply") {
      const rel = await applyPreview(pendingPreviews, root, id);
      if (rel === null) return sendJson(res, 404, { error: "대기 중인 미리보기가 아닙니다." });
      sessionKeys.delete(rel);
      return sendJson(res, 200, { ok: true, path: rel });
    }
    if (!(await cancelPreview(pendingPreviews, root, id))) {
      return sendJson(res, 404, { error: "대기 중인 미리보기가 아닙니다." });
    }
    sendJson(res, 200, { ok: true });
  } catch (err) {
    console.error("미리보기 처리 실패:", err);
    sendJson(res, 500, { error: "미리보기를 처리하지 못했어요." });
  }
}

/** 파일을 작업 폴더 휴지통으로 옮기거나 되돌린다 (docmill CLI trash·restore, AI 없음). */
async function moveToTrash(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
  command: "trash" | "restore",
): Promise<void> {
  if (!String(req.headers["content-type"] ?? "").startsWith("application/json")) {
    return sendJson(res, 415, { error: "요청 형식이 맞지 않습니다." });
  }
  const body = (await readBody(req)) as { path?: unknown };
  const file = await resolveQuery(opts, res, new URLSearchParams({ path: String(body.path ?? "") }));
  if (!file) return;
  const root = await fs.realpath(opts.workspace);
  const result = await withFileLock(file.rel, async () => {
    // 링크 여부는 CLI가 원래 경로로 검사하므로, 실제 경로로 바꾸지 않은 요청 경로를 넘긴다.
    const r = await runTrash(command, String(body.path ?? ""), root);
    if (!r.error) {
      sessionKeys.delete(file.rel);
      drawingGenerations.bump(file.rel);
    }
    return r;
  });
  // 되돌린 파일이 원래 경로에 다시 생기므로 그 경로의 그림 세대도 올린다.
  if (!result.error && result.path) drawingGenerations.bump(result.path);
  sendJson(res, result.error ? 400 : 200, result);
}

/** 연결된 원본의 최신 값으로 문서 숫자를 고친다 (docmill 도구 refresh_links, AI 없음). */
async function refreshLinks(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
): Promise<void> {
  if (!String(req.headers["content-type"] ?? "").startsWith("application/json")) {
    return sendJson(res, 415, { error: "요청 형식이 맞지 않습니다." });
  }
  const body = (await readBody(req)) as { path?: unknown };
  const file = await resolveQuery(opts, res, new URLSearchParams({ path: String(body.path ?? "") }));
  if (!file) return;
  const root = await fs.realpath(opts.workspace);
  // CLI 가 읽을 원본이 모두 작업 폴더 안에 있을 때만 고친다.
  if (!(await sourcesInside(root, file.abs))) {
    return sendJson(res, 403, { error: "작업 폴더 밖이거나 없는 원본이 연결돼 있어 숫자를 고치지 않았어요." });
  }
  const result = await withFileLock(file.rel, async () => {
    const r = await runRefresh(file.abs, root);
    // 파일이 바뀌었으니 열린 편집 세션 키를 버려 다시 열 때 새 내용을 읽게 한다.
    if (!r.error && r.changes.length > 0) sessionKeys.delete(file.rel);
    return r;
  });
  sendJson(res, result.error ? 502 : 200, { path: file.rel, ...result });
}

/**
 * 문서를 PDF·폴더·메일 초안(.eml)으로 내보낸다 (FR-46). 먼저 보내기 전 점검을 돌려, 실패가 있으면
 * 파일을 만들지 않고 `needsConfirm` 으로 확인을 요청한다. `confirmed` 로 다시 부르면 그대로 진행한다.
 * 메일은 .eml 파일만 만들고 직접 보내지 않는다.
 */
async function exportDocument(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
): Promise<void> {
  if (!String(req.headers["content-type"] ?? "").startsWith("application/json")) {
    return sendJson(res, 415, { error: "요청 형식이 맞지 않습니다." });
  }
  const body = (await readBody(req)) as {
    path?: unknown;
    kind?: unknown;
    folder?: unknown;
    confirmed?: unknown;
    checked?: unknown;
  };
  const kind = parseKind(body.kind);
  if (!kind) return sendJson(res, 400, { error: "내보내기 종류를 고르세요." });
  const file = await resolveQuery(opts, res, new URLSearchParams({ path: String(body.path ?? "") }));
  if (!file) return;
  const root = await fs.realpath(opts.workspace);
  const server = normalizeUrl(opts.onlyofficeUrl);
  if (kind === "pdf" && !isOnlyofficeFile(file.rel)) {
    return sendJson(res, 400, { error: "PDF 내보내기는 엑셀·PPT·워드 문서에서만 할 수 있어요." });
  }
  if (kind === "pdf" && !server) return sendJson(res, 409, { error: NO_SERVER_ERROR });
  type Reply = { path?: string; error?: string; needsConfirm?: boolean; failures?: string[]; checked?: string };
  const result = await withFileLock(file.rel, async (): Promise<Reply> => {
    // 점검은 잠금 안에서 내보내기 직전에 한다. 확인 뒤 내용이 바뀌었으면 다시 점검해 확인을 다시 받는다.
    // 확인 기준은 내용 해시다: 같은 내용으로 다시 저장해 수정 시각만 바뀐 경우(확인 뒤 HWP 재저장 등)는
    // 다시 묻지 않고, 실제로 내용이 바뀌었을 때만 다시 점검한다.
    const before = await fs.stat(file.abs);
    const checked = createHash("sha256").update(await fs.readFile(file.abs)).digest("hex");
    if (body.confirmed !== true || body.checked !== checked) {
      const check = await runPreflight(file.abs, root);
      if (check.error) return { error: check.error };
      const failures = failedChecks(check.checks);
      if (failures.length > 0) return { needsConfirm: true, failures: failures.map(failureLine), checked };
    }
    if (kind !== "pdf") {
      const folder = typeof body.folder === "string" ? body.folder : "";
      return runExportDoc(file.abs, kind, root, folder);
    }
    const origin = `http://${opts.publicHost || "127.0.0.1"}:${req.socket.localPort ?? 0}`;
    const sig = signPath(secretOf(opts), file.rel);
    const converted = await convertToPdf({
      server: server as string,
      fileUrl: `${origin}/onlyoffice/file?path=${encodeURIComponent(file.rel)}&sig=${sig}`,
      // 변환 전용 키: 열린 편집 세션과 겹치지 않게 접두사를 붙인다.
      key: "pdf" + documentKey(file.rel, before.mtimeMs, before.size),
      abs: file.abs,
    });
    if (!converted.bytes) return { error: converted.error };
    const target = pdfTargetOf(file.abs);
    const rel = path.relative(root, target).split(path.sep).join("/");
    // 같은 PDF(예: report.docx·report.pptx → report.pdf)를 만드는 작업은 출력 경로 잠금으로 차례로 쓴다.
    const r = await withFileLock(`pdf:${rel}`, () => writePdf(root, target, converted.bytes as Buffer));
    return r.path ? { path: rel } : r;
  });
  sendJson(res, result.error ? 502 : 200, { kind, ...result });
}

/** 엑셀 탭의 셀 범위를 pptx 문서에 표로 넣는다 (docmill 도구 insert_range, AI 없음). */
async function insertRange(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
): Promise<void> {
  if (!String(req.headers["content-type"] ?? "").startsWith("application/json")) {
    return sendJson(res, 415, { error: "요청 형식이 맞지 않습니다." });
  }
  const raw: unknown = await readBody(req);
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
    return sendJson(res, 400, { error: "요청 본문이 올바르지 않습니다." });
  }
  const body = raw as { target?: unknown; source?: unknown; range?: unknown; sheet?: unknown };
  if (typeof body.target !== "string" || typeof body.source !== "string") {
    return sendJson(res, 400, { error: "대상 문서와 원본 파일 경로가 필요합니다." });
  }
  if (body.sheet !== undefined && typeof body.sheet !== "string") {
    return sendJson(res, 400, { error: "시트 이름이 올바르지 않습니다." });
  }
  const sheet = body.sheet ?? "";
  const range = typeof body.range === "string" ? body.range : "";
  if (!isCellRange(range)) return sendJson(res, 400, { error: "셀 범위를 A1:C16 형식으로 입력하세요." });
  const target = await resolveQuery(opts, res, new URLSearchParams({ path: body.target }));
  if (!target) return;
  const source = await resolveQuery(opts, res, new URLSearchParams({ path: body.source }));
  if (!source) return;
  if (!/\.pptx$/i.test(target.rel)) {
    return sendJson(res, 400, { error: "지금은 PPT(pptx) 탭에만 범위를 놓을 수 있어요." });
  }
  if (!/\.xlsx$/i.test(source.rel)) return sendJson(res, 400, { error: "엑셀(xlsx) 탭의 범위만 끌 수 있어요." });
  const root = await fs.realpath(opts.workspace);
  const result = await withFileLock(target.rel, async () => {
    const before = await fs.stat(target.abs);
    const r = await runInsert(target.abs, source.abs, range, root, sheet);
    // 파일이 바뀌었으니 열린 편집 세션 키를 버려 다시 열 때 새 내용을 읽게 한다.
    // 응답을 잃은 실패(시간 초과 등)라도 파일이 바뀌었다면 키를 버린다.
    const after = await fs.stat(target.abs).catch(() => before);
    if (!r.error || after.mtimeMs !== before.mtimeMs || after.size !== before.size) {
      sessionKeys.delete(target.rel);
    }
    return r;
  });
  sendJson(res, result.error ? 502 : 200, { path: target.rel, ...result });
}

/** 자리표 → 원래 값 대응표. 서버 메모리에만 두고 로그·파일에 쓰지 않는다 (FR-39). */
let maskTable: MaskTable = {};

/** 채팅 한 턴: 에이전트를 실행하고 이벤트를 줄 단위 JSON(NDJSON)으로 흘려보낸다. */
async function chat(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
): Promise<void> {
  if (!String(req.headers["content-type"] ?? "").startsWith("application/json")) {
    return sendJson(res, 415, { error: "요청 형식이 맞지 않습니다." });
  }
  const body = (await readBody(req)) as Partial<ChatRequest>;
  if (typeof body.message !== "string" || body.message.trim() === "") {
    return sendJson(res, 400, { error: "보낼 메시지가 없습니다." });
  }
  const root = await fs.realpath(opts.workspace);
  const tabs: string[] = [];
  for (const t of Array.isArray(body.tabs) ? body.tabs : []) {
    try {
      tabs.push(await resolveInWorkspace(root, String(t)));
    } catch {
      // 작업 폴더 밖이거나 없는 탭은 에이전트에 알리지 않는다.
    }
  }
  let active: string | null = null;
  try {
    if (typeof body.active === "string") active = await resolveInWorkspace(root, body.active);
  } catch {
    active = null;
  }
  // 그림 탭이 활성이면 에이전트가 그림을 읽어 `<그림 이름>.memo.md` 에 옮겨 적게 한다 (FR-67).
  const drawing = active && isDrawingFile(active) ? active : null;
  const memoRel = drawing ? memoPathFor(drawing) : null;
  // 같은 그림의 채팅은 획 파일을 처리하고 지울 때까지 차례로 실행한다 (FR-68).
  // 잠금을 기다리는 동안 연결이 끊긴 요청은 에이전트를 시작하지 않는다.
  const abort = new AbortController();
  res.on("close", () => abort.abort());
  const unlock = drawing ? await lockPath(path.join(root, ...strokesPathFor(drawing).split("/"))) : null;
  try {
    if (abort.signal.aborted) return;
    const memoAbs = memoRel ? path.join(root, ...memoRel.split("/")) : null;
    const target = drawingTarget(body.message);
    const memoBefore = memoAbs ? await memoStamp(memoAbs) : null;
    // 그려 달라는 요청은 그림을 바꾸지 않고 `<그림 이름>.strokes.json` 에 획만 남기게 한다 (FR-68).
    const generation = drawing ? drawingGenerations.current(drawing) : "0";
    const size = drawing ? await drawingSize(path.join(root, ...drawing.split("/"))) : null;
    const strokesRel = drawing && size ? strokesPathFor(drawing) : null;
    const strokesAbs = strokesRel ? path.join(root, ...strokesRel.split("/")) : null;
    // 사용자 파일이 이미 그 경로에 있으면 에이전트가 덮어쓰지 못하게 요청을 멈추고 안내한다.
    // 내용은 읽지 않고 lstat 만으로 거부한다 (큰 파일을 읽느라 잠금을 오래 쥐지 않게).
    if (strokesAbs && (await fs.lstat(strokesAbs).then(() => true, () => false))) {
      return sendJson(res, 409, {
        error: `이미 ${strokesRel} 파일이 있어 그림을 그릴 수 없어요. 파일 이름을 바꾸거나 옮긴 뒤 다시 시도해 주세요.`,
      });
    }
    // 그림은 글자 문서가 아니므로 가린 문서 내용에 넣지 않는다.
    const docTabs = tabs.filter((t) => !isDrawingFile(t));
    // 개인정보를 가린 문서 내용만 에이전트에 넘긴다. 가리지 못하면 원문을 보내지 않고 멈춘다.
    const masked = await maskInput({
      paths: docTabs.map((t) => path.join(root, ...t.split("/"))),
      message: body.message,
      names: registeredNames(process.env),
      table: maskTable,
    });
    if (!masked) return sendJson(res, 502, { error: "개인정보를 가리지 못해 에이전트에 보내지 않았어요." });
    maskTable = masked.table;
    const table = maskTable;
    const prompt = buildPrompt(root, {
      message: masked.message,
      tabs,
      active,
      documents: masked.documents.map((d, i) => ({ path: docTabs[i] ?? d.path, text: d.text })),
      settingsLines: settingsLines(await readSettings(root)),
      extraLines:
        drawing && memoAbs
          ? drawingPromptLines(
              path.join(root, ...drawing.split("/")),
              memoAbs,
              target,
              strokesAbs && size ? { abs: strokesAbs, size } : undefined,
            )
          : [],
    });
    res.writeHead(200, {
      "content-type": "application/x-ndjson; charset=utf-8",
      "cache-control": "no-store",
    });
    // 경로 확인이 비동기라 순서가 뒤바뀌지 않도록 이벤트를 한 줄로 이어서 보낸다.
    let queue: Promise<void> = Promise.resolve();
    const send = async (e: ChatEvent): Promise<void> => {
      const info = e.type === "tool_result" ? parsePreview(e.text) : null;
      const reg = info ? await registerPreview(pendingPreviews, root, info) : null;
      const failed: string[] = [];
      if (e.type === "tool_result" && info && reg) {
        // 사본에 적용된 결과: 적용하기 전에 사본의 자리표를 원래 값으로 되돌린다.
        const copyRel = pendingPreviews.get(reg.id)?.copy;
        const restored = copyRel ? await unmaskFile(path.join(root, ...copyRel.split("/")), table) : false;
        if (!restored) {
          pendingPreviews.delete(reg.id);
          if (!res.writableEnded) {
            res.write(
              JSON.stringify({ type: "error", message: `개인정보 자리표를 되돌리지 못해 미리보기를 취소했어요: ${reg.rel}` }) +
                "\n",
            );
          }
          return;
        }
        // 원본은 건드리지 않고(경로 알림 없이) 결과 뒤에 미리보기 카드를 보낸다.
        if (!res.writableEnded) {
          res.write(JSON.stringify({ ...e, text: unmaskText(e.text, table), paths: [] }) + "\n");
        }
        e = { type: "preview", id: reg.id, path: reg.rel, summary: info.summary.map((s) => unmaskText(s, table)) };
      } else if (e.type === "tool_result") {
        // 작업 폴더 안의 문서 파일만 상대 경로로 바꿔 알린다.
        const rel: string[] = [];
        for (const p of e.paths) {
          try {
            const r = await resolveInWorkspace(root, p);
            // 그림 메모는 탭으로 열지 않고 끝난 뒤 '읽은 내용 확인' 카드로 보여 준다.
            if (r !== memoRel) rel.push(r);
          } catch {
            // 작업 폴더 밖·문서가 아닌 경로는 무시한다.
          }
        }
        // 파일이 바뀌었을 수 있으니 열린 편집 세션 키를 버려 다시 열 때 새 내용을 읽게 한다.
        for (const r of rel) {
          sessionKeys.delete(r);
          // 에이전트가 문서에 쓴 자리표는 원래 값으로 되돌린다. 되돌리지 못하면 완료로 알리지 않는다.
          if (isDrawingFile(r)) continue; // 그림에는 글자 자리표가 없다
          if (!(await unmaskFile(path.join(root, ...r.split("/")), table))) failed.push(r);
        }
        e = { ...e, paths: rel.filter((r) => !failed.includes(r)) };
      } else if (e.type === "sources") {
        // 답의 출처는 작업 폴더 안의 문서만 남기고 작업 폴더 기준 경로로 맞춘다 (FR-61).
        const kept = [];
        for (const s of e.sources) {
          try {
            kept.push({ ...s, path: await resolveInWorkspace(root, s.path) });
          } catch {
            // 작업 폴더 밖·없는 문서는 출처 링크로 보이지 않는다.
          }
        }
        if (kept.length === 0) return;
        e = { ...e, sources: kept };
      }
      if (failed.length > 0 && !res.writableEnded) {
        const message = `개인정보 자리표를 되돌리지 못한 문서가 있어요: ${failed.join(", ")}`;
        res.write(JSON.stringify({ type: "error", message }) + "\n");
      }
      if (e.type === "assistant") e = { ...e, text: unmaskText(e.text, table) };
      else if (e.type === "tool_result") e = { ...e, text: unmaskText(e.text, table) };
      if (!res.writableEnded) res.write(JSON.stringify(e) + "\n");
    };
    const held: ChatEvent[] = [];
    if (abort.signal.aborted) return;
    await runAgent({
      command: agentCommand(opts.agentCmd, [memoAbs, strokesAbs].filter((p): p is string => p !== null)),
      cwd: root,
      prompt,
      signal: abort.signal,
      emit: (e) => {
        // 문서를 되돌리는 결과는 에이전트가 끝날 때까지 붙잡아 둔다. 실행 중에 복원하면 에이전트의 저장을 덮어쓸 수 있다.
        // 순서가 바뀌지 않도록 한 번 붙잡기 시작하면 뒤따르는 이벤트도 함께 붙잡는다.
        if (held.length > 0 || (e.type === "tool_result" && (e.paths.length > 0 || parsePreview(e.text)))) {
          held.push(e);
          return;
        }
        queue = queue.then(() => send(e));
      },
    });
    await queue;
    for (const e of held) await send(e);
    // 메모 후처리가 실패해도 획 파일은 검사하고 지운다.
    if (memoRel && memoAbs) {
      try {
        await sendDrawingMemo(res, root, memoRel, memoAbs, memoBefore, target, table);
      } catch {
        if (!res.writableEnded) {
          res.write(JSON.stringify({ type: "error", message: `그림 메모를 처리하지 못했어요: ${memoRel}` }) + "\n");
        }
      }
    }
    if (drawing && strokesAbs && size) {
      const same = drawingGenerations.current(drawing) === generation;
      // 시작할 때 획 파일이 없었으므로(있으면 위에서 409) 기준 상태는 null 이다.
      await sendDrawingStrokes(res, drawing, strokesAbs, null, size, same);
    }
    res.end();
  } finally {
    unlock?.();
  }
}

/**
 * 채팅 에이전트 명령. 그림 세션(`writable` 이 있음)이면 사용자가 정한 명령에도 같은 쓰기 제한 인자를 붙여
 * 메모·획 파일 밖의 쓰기와 Bash·MCP 도구를 막는다 (FR-67·FR-68).
 */
export function agentCommand(custom: string | undefined, writable: string[]): string {
  if (!custom) return defaultAgentCommand(writable);
  return writable.length > 0 ? `${custom} ${writeLimitArgs(writable)}` : custom;
}

/** 에이전트가 획 파일을 새로 남겼으면 검사해 '그림 미리보기' 카드 이벤트나 오류를 보낸다. 획 파일은 지운다 (FR-68). */
async function sendDrawingStrokes(
  res: http.ServerResponse,
  drawing: string,
  strokesAbs: string,
  before: string | null,
  size: CanvasSize,
  sameDrawing: boolean,
): Promise<void> {
  const checked = await takeDrawingStrokes(strokesAbs, before, size);
  if (!checked || res.writableEnded) return;
  const event: ChatEvent = !sameDrawing
    ? { type: "error", message: "채팅 중에 그림이 바뀌어 획을 적용하지 않았어요." }
    : "error" in checked
      ? { type: "error", message: checked.error }
      : { type: "strokes_preview", drawing, width: size.width, height: size.height, strokes: checked.strokes };
  res.write(JSON.stringify(event) + "\n");
}

/** 에이전트가 그림 메모를 새로 쓰거나 바꿨으면 자리표를 되돌린 뒤 '읽은 내용 확인' 카드를 보낸다. */
async function sendDrawingMemo(
  res: http.ServerResponse,
  root: string,
  memoRel: string,
  memoAbs: string,
  before: string | null,
  target: "ppt" | "xlsx",
  table: MaskTable,
): Promise<void> {
  if ((await memoStamp(memoAbs)) === before) return;
  if (!(await unmaskFile(memoAbs, table))) {
    if (!res.writableEnded) {
      res.write(JSON.stringify({ type: "error", message: `개인정보 자리표를 되돌리지 못한 메모가 있어요: ${memoRel}` }) + "\n");
    }
    return;
  }
  const picked = await pickDrawingMemo(pendingMemos, root, memoRel, before, target);
  if (!picked || res.writableEnded) return;
  const event: ChatEvent = { type: "memo_preview", ...picked };
  res.write(JSON.stringify(event) + "\n");
}

async function resolveQuery(
  opts: AppOptions,
  res: http.ServerResponse,
  query: URLSearchParams,
): Promise<{ rel: string; abs: string } | null> {
  try {
    const rel = await resolveInWorkspace(opts.workspace, query.get("path") ?? "");
    const abs = path.join(await fs.realpath(opts.workspace), ...rel.split("/"));
    return { rel, abs };
  } catch (err) {
    if (err instanceof WorkspaceError) sendJson(res, 403, { error: err.message });
    else throw err;
    return null;
  }
}

async function editorConfig(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
  query: URLSearchParams,
): Promise<void> {
  const server = normalizeUrl(opts.onlyofficeUrl);
  if (!server) return sendJson(res, 404, { error: "문서 서버에 연결되지 않았어요." });
  const file = await resolveQuery(opts, res, query);
  if (!file) return;
  if (!isOnlyofficeFile(file.rel)) return sendJson(res, 400, { error: "지원하지 않는 형식입니다." });
  if (/\.pptx$/i.test(file.rel) && (await hasInsertJournal(file.abs))) {
    // studio가 삽입 중에 꺼졌다면, 편집을 열기 전에 끊긴 삽입부터 정리한다.
    const root = await fs.realpath(opts.workspace);
    const { state } = await withFileLock(file.rel, () => runRecover(file.abs, root));
    if (state === "failed") {
      return sendJson(res, 409, { error: "지난 범위 넣기를 정리하지 못해 열 수 없어요. 잠시 뒤 다시 열어 주세요." });
    }
  }
  const info = await fs.stat(file.abs);
  // 열린 편집 세션이 있으면 같은 키를 쓴다 (강제 저장으로 파일이 바뀌어도 세션을 유지).
  const key = sessionKeys.get(file.rel) ?? documentKey(file.rel, info.mtimeMs, info.size);
  sessionKeys.set(file.rel, key);
  const port = req.socket.localPort ?? 0;
  const origin = `http://${opts.publicHost || "127.0.0.1"}:${port}`;
  const sig = signPath(secretOf(opts), file.rel);
  sendJson(res, 200, { server, config: buildEditorConfig(file.rel, key, origin, sig) });
}

async function readBytes(req: http.IncomingMessage, limit = MAX_HWP_BYTES): Promise<Buffer | null> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req) {
    size += (chunk as Buffer).length;
    if (size > limit) return null;
    chunks.push(chunk as Buffer);
  }
  return Buffer.concat(chunks);
}

/** 한글 파일 읽기(GET)와 저장(PUT). 저장은 작업 폴더의 원본 파일을 통째로 바꾼다. */
async function hwpFile(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
  query: URLSearchParams,
): Promise<void> {
  if (req.method !== "GET" && req.method !== "PUT") {
    return sendJson(res, 405, { error: "허용되지 않는 요청입니다." });
  }
  const file = await resolveQuery(opts, res, query);
  if (!file) return;
  if (!isHwpFile(file.rel)) return sendJson(res, 400, { error: "한글 파일(hwp, hwpx)이 아닙니다." });
  if (req.method === "GET") {
    res.writeHead(200, { "content-type": "application/octet-stream", "cache-control": "no-store" });
    res.end(await fs.readFile(file.abs));
    return;
  }
  // 다른 웹페이지가 몰래 보내는 저장 요청을 막기 위해 단순 요청 형식이 아닌 것만 받는다.
  if (req.headers["content-type"] !== "application/octet-stream") {
    return sendJson(res, 415, { error: "저장 형식이 맞지 않습니다." });
  }
  const data = await readBytes(req);
  if (!data) return sendJson(res, 413, { error: "파일이 너무 큽니다." });
  if (data.length === 0) return sendJson(res, 400, { error: "빈 파일은 저장할 수 없습니다." });
  await withFileLock(file.rel, () => replaceFile(file.abs, data));
  sendJson(res, 200, { ok: true, bytes: data.length });
}

async function serveDocument(
  opts: AppOptions,
  res: http.ServerResponse,
  query: URLSearchParams,
): Promise<void> {
  const file = await resolveQuery(opts, res, query);
  if (!file) return;
  if (!verifyPathSig(secretOf(opts), file.rel, query.get("sig"))) {
    return sendJson(res, 403, { error: "서명이 없거나 맞지 않는 요청입니다." });
  }
  const data = await fs.readFile(file.abs);
  res.writeHead(200, { "content-type": "application/octet-stream" });
  res.end(data);
}

async function saveCallback(
  opts: AppOptions,
  req: http.IncomingMessage,
  res: http.ServerResponse,
  query: URLSearchParams,
): Promise<void> {
  const signed = await resolveQuery(opts, res, query);
  if (!signed) return;
  // 문서 서버에 준 콜백 주소(서명 포함)로 온 요청만 받는다.
  if (!verifyPathSig(secretOf(opts), signed.rel, query.get("sig"))) {
    return sendJson(res, 403, { error: "서명이 없거나 맞지 않는 요청입니다." });
  }
  const body = (await readBody(req)) as {
    status?: unknown;
    url?: unknown;
    key?: unknown;
    userdata?: unknown;
    forcesavetype?: unknown;
  };
  console.error("저장 콜백 수신: status=%s", String(body.status));
  const server = normalizeUrl(opts.onlyofficeUrl);
  if (body.status === 4 && typeof body.key === "string") {
    // 상태 4 = 변경 없이 닫힘: 일치하는 세션이면 키를 폐기해 다음에 열 때 새 키를 발급한다.
    const closed = await resolveQuery(opts, res, query);
    if (!closed) return;
    if (sessionKeys.get(closed.rel) === body.key) sessionKeys.delete(closed.rel);
  }
  if (shouldSave(body.status) && typeof body.url === "string" && server) {
    const file = await resolveQuery(opts, res, query);
    if (!file) return;
    // 열려 있는 편집 세션의 키와 일치하는 콜백만 받는다.
    if (typeof body.key !== "string" || sessionKeys.get(file.rel) !== body.key) {
      console.error("저장 콜백 거부: %s 편집 세션 키 불일치 (status=%s)", file.rel, String(body.status));
      return sendJson(res, 403, { error: "편집 세션과 일치하지 않는 저장 요청입니다." });
    }
    try {
      const download = await fetch(rebaseDownloadUrl(body.url, server));
      if (!download.ok) throw new Error(`내려받기 실패 (${download.status})`);
      const bytes = Buffer.from(await download.arrayBuffer());
      // 진단용 (#162): 받은 파일 크기·지문과, 이 콜백이 기다리는 강제 저장 요청의 것인지 남긴다.
      const own = typeof body.userdata === "string" && saveWaiters.has(body.userdata);
      console.error(
        "저장 콜백 내려받음: %s %d바이트 sha256=%s forcesavetype=%s 요청 일치=%s",
        file.rel,
        bytes.length,
        createHash("sha256").update(bytes).digest("hex").slice(0, 12),
        String(body.forcesavetype ?? "-"),
        body.userdata === undefined ? "없음" : own ? "예" : "아니오",
      );
      const kept = await withFileLock(file.rel, async () => {
        // 내려받는 사이 갱신 등으로 세션이 끝났다면 이 저장은 버린다 (갱신 결과를 덮지 않는다).
        if (sessionKeys.get(file.rel) !== body.key) return false;
        await replaceFile(file.abs, bytes);
        // 상태 2 = 최종 저장: 세션이 끝났으니 다음에 열 때 새 키를 발급한다.
        if (body.status === 2) sessionKeys.delete(file.rel);
        return true;
      });
      notifySaveWaiter(body.userdata, kept);
      // 파일에 쓰지 않은 저장은 문서 서버에도 성공으로 알리지 않는다.
      if (!kept) {
        console.error("저장 콜백 버림: %s 내려받는 사이 편집 세션이 끝남", file.rel);
        return sendJson(res, 200, { error: 1 });
      }
    } catch (err) {
      console.error("저장 콜백 처리 실패:", err);
      notifySaveWaiter(body.userdata, false);
      return sendJson(res, 200, { error: 1 });
    }
  }
  sendJson(res, 200, { error: 0 });
}

/** 편집이 없었다고 알린 저장에서 error 4(변경 없음)를 다시 확인하는 횟수 (1초 간격). */
const UNEDITED_RETRY_FOUR = 2;

async function commandForceSave(server: string, key: string, userdata: string): Promise<number> {
  const r = await fetch(`${server}/coauthoring/CommandService.ashx`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    // userdata는 이 저장의 콜백에 그대로 돌아와, 어떤 요청의 저장인지 구분하는 데 쓴다.
    body: JSON.stringify({ c: "forcesave", key, userdata }),
  });
  return ((await r.json()) as { error?: number }).error ?? -1;
}

async function forceSave(
  opts: AppOptions,
  res: http.ServerResponse,
  query: URLSearchParams,
): Promise<void> {
  const server = normalizeUrl(opts.onlyofficeUrl);
  const rel = query.get("path") ?? "";
  const key = sessionKeys.get(rel);
  if (!server || !key) return sendJson(res, 409, { error: "저장할 편집기가 열려 있지 않습니다." });
  // 명령을 보내기 전에 대기를 걸어 두어야 빠르게 오는 콜백도 놓치지 않는다.
  const saved = waitForSaved();
  try {
    // error 4 = 아직 반영할 변경이 없음. 편집 내용이 문서 서버에 닿을 시간을 주고 몇 번 다시 요청한다.
    // error 1 = 이 키의 편집 세션이 아직 문서 서버에 없음. 방금 한 편집이 아직 닿지 않았을 수도 있으므로
    // 잠깐(최대 retryOneSec초) 다시 요청하고, 그래도 1이면 편집이 없는 것으로 본다 (연 뒤 바로 점검하는 경우).
    // 화면이 지난 저장 뒤 편집이 없었다고 알리면(edited=0) error 4는 정말 변경이 없는 것이므로 오래 기다리지 않는다
    // (편집 없이 내보내기·점검할 때 30초씩 걸리던 문제). 알림이 없으면 예전처럼 넉넉히 기다린다.
    const retryOneSec = opts.forceSaveRetryOneSec ?? 5;
    const retryFour = query.get("edited") === "0" ? UNEDITED_RETRY_FOUR : 30;
    let code = await commandForceSave(server, key, saved.token);
    const codes = [code];
    for (let i = 0; i < 30 && ((code === 4 && i < retryFour) || (code === 1 && i < retryOneSec)); i++) {
      await new Promise((r) => setTimeout(r, 1000));
      code = await commandForceSave(server, key, saved.token);
      codes.push(code);
    }
    // 진단용: 강제 저장 응답 코드 흐름 (예: 4,4,0). 간헐 저장 누락(#162)을 CI 로그에서 추적한다.
    const trace = (query.get("trace") ?? "").replace(/[^tf+0-9,]/g, "").slice(0, 200);
    console.error(
      `강제 저장 응답: ${rel} → ${codes.join(",")} (편집기 동기화=${query.get("sync") ?? "?"} 알림=${trace || "없음"})`,
    );
    const unchanged = code === 1 || code === 4;
    if (code !== 0 && !unchanged) throw new Error(`문서 서버 오류 ${code}`);
    if (unchanged) {
      saved.cancel();
      return sendJson(res, 200, { ok: true, unchanged });
    }
    // 접수됨(0): 대기 시간은 지금(접수 시점)부터 잰다. 이 요청의 콜백이 파일을 다 쓸 때까지 기다린다.
    saved.start(opts.saveWaitMs ?? 30_000);
    const ok = await saved.promise;
    if (ok === null) return sendJson(res, 504, { error: "문서 서버의 저장이 시간 안에 끝나지 않았습니다." });
    if (!ok) return sendJson(res, 502, { error: "문서 서버에서 받은 파일을 쓰지 못했습니다." });
    sendJson(res, 200, { ok: true, unchanged: false });
  } catch (err) {
    saved.cancel();
    console.error("저장 요청 실패:", err);
    sendJson(res, 502, { error: "문서 서버에 저장을 요청하지 못했습니다." });
  }
}

async function serveStatic(
  opts: AppOptions,
  res: http.ServerResponse,
  pathname: string,
): Promise<void> {
  const root = path.resolve(opts.clientDir);
  const target = path.resolve(root, "." + (pathname === "/" ? "/index.html" : pathname));
  const rel = path.relative(root, target);
  const inside = !rel.startsWith("..") && !path.isAbsolute(rel);
  const file = inside ? target : path.join(root, "index.html");
  try {
    const data = await fs.readFile(file);
    res.writeHead(200, { "content-type": MIME[path.extname(file)] ?? "application/octet-stream" });
    res.end(path.extname(file) === ".html" ? await withBootFiles(opts, data) : data);
  } catch {
    // 알 수 없는 경로는 앱 화면(index.html)으로 돌려보낸다.
    const data = await fs.readFile(path.join(root, "index.html"));
    res.writeHead(200, { "content-type": MIME[".html"] as string });
    res.end(await withBootFiles(opts, data));
  }
}

/** 앱 화면 HTML 맨 앞에 작업 폴더 파일 목록을 넣어, 화면이 뜨자마자 목록을 보이게 한다. */
async function withBootFiles(opts: AppOptions, html: Buffer): Promise<Buffer> {
  let files: string[] = [];
  try {
    files = await listFiles(opts.workspace);
  } catch {
    // 목록을 못 읽으면 화면이 직접 조회해 오류를 보여 준다.
  }
  const json = JSON.stringify(files).replace(/</g, "\\u003c");
  const tag = `<script>window.__DOCMILL_FILES__=${json};</script>`;
  const text = html.toString("utf8");
  // doctype 앞에 넣으면 호환 모드가 되므로 <head> 안에 넣는다.
  const at = text.search(/<\/head>/i);
  return Buffer.from(at >= 0 ? text.slice(0, at) + tag + text.slice(at) : text + tag);
}

const secrets = new WeakMap<AppOptions, string>();

/** 이 앱의 서명 비밀값 (옵션에 없으면 처음 쓸 때 무작위로 만든다). */
function secretOf(opts: AppOptions): string {
  let s = opts.secret ?? secrets.get(opts);
  if (!s) {
    s = randomBytes(32).toString("hex");
    secrets.set(opts, s);
  }
  return s;
}

/** 요청이 같은 컴퓨터(루프백)에서 왔는지. */
export function isLoopback(address: string | undefined): boolean {
  return (
    address === "127.0.0.1" ||
    address === "::1" ||
    address === "::ffff:127.0.0.1" ||
    (address ?? "").startsWith("127.")
  );
}

/** studio HTTP 서버를 만든다 (listen 은 호출자가 한다). */
export function createApp(opts: AppOptions): http.Server {
  const server = http.createServer((req, res) => {
    let pathname: string;
    let query: URLSearchParams;
    try {
      const parsed = new URL(req.url ?? "/", "http://localhost");
      pathname = parsed.pathname;
      query = parsed.searchParams;
    } catch {
      sendJson(res, 400, { error: "잘못된 요청 주소입니다." });
      return;
    }
    // 앱 화면과 API는 같은 컴퓨터에서만 쓴다. 다른 호스트(예: Docker 문서 서버)는 서명된 /onlyoffice/* 만 부를 수 있다.
    if (!pathname.startsWith("/onlyoffice/") && !isLoopback(req.socket.remoteAddress)) {
      sendJson(res, 403, { error: "이 컴퓨터에서만 열 수 있습니다." });
      return;
    }
    let task: Promise<void>;
    if (pathname.startsWith("/api/")) task = handleApi(opts, req, res, pathname, query);
    else if (req.method === "GET" && pathname.startsWith("/rhwp/")) {
      task = serveRhwp(opts.rhwpDist, res, pathname);
    } else if (req.method === "GET" && pathname === "/onlyoffice/file") {
      task = serveDocument(opts, res, query);
    } else if (req.method === "POST" && pathname === "/onlyoffice/callback") {
      task = saveCallback(opts, req, res, query);
    } else task = serveStatic(opts, res, pathname);
    task.catch((err: unknown) => {
      console.error("요청 처리 실패:", err);
      if (!res.headersSent) sendJson(res, 500, { error: "서버 오류가 났습니다." });
      else res.end();
    });
  });
  // 서버를 끝내면 확인 카드도 쓸 수 없으므로 남은 메모 사본(임시 폴더)을 지운다.
  server.on("close", () => dropAllMemoSnapshotsSync(pendingMemos));
  return server;
}
