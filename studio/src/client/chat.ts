import type { HwpTarget, SentenceRef } from "./sentences";

/** 답의 근거 출처 하나 (서버가 `docmill agent` result 이벤트에서 꺼낸다, FR-61). */
export interface ChatSource {
  path: string;
  label: string;
  excerpt: string;
  target: HwpTarget | null;
}

/** 채팅 화면에 쌓이는 항목. */
export type ChatItem =
  | { kind: "user"; id: number; text: string }
  | { kind: "sources"; id: number; sources: ChatSource[] }
  | { kind: "tool"; id: number; toolId: string; name: string; result?: string }
  | { kind: "assistant"; id: number; text: string }
  | {
      kind: "preview";
      id: number;
      previewId: string;
      path: string;
      summary: string[];
      status: PreviewStatus;
    }
  | {
      /** 그림을 읽어 옮긴 메모의 '읽은 내용 확인' 카드 (FR-67). */
      kind: "memo";
      id: number;
      memoId: string;
      memo: string;
      target: "ppt" | "xlsx";
      text: string;
      status: PreviewStatus;
    }
  | {
      /** 에이전트가 남긴 획을 그림 위에 얹어 보이는 '그림 미리보기' 카드 (FR-68). */
      kind: "strokes";
      id: number;
      drawing: string;
      width: number;
      height: number;
      strokes: AgentStroke[];
      status: PreviewStatus;
    };

/** 에이전트가 그림에 더할 획 하나 (서버가 검사하고 캔버스 안으로 잘라 보낸다, FR-68). */
export interface AgentStroke {
  color: string;
  width: number;
  points: [number, number][];
}

/** 미리보기 카드 상태: 결정 대기 / 처리 중 / 적용됨 (취소하면 카드가 사라진다). */
export type PreviewStatus = "pending" | "working" | "applied";

/** 서버가 흘려보내는 채팅 이벤트 (studio/src/server/chat.ts 와 같은 모양). */
export type ChatEvent =
  | { type: "tool"; id: string; name: string; input: unknown }
  | { type: "sources"; sources: ChatSource[] }
  | { type: "tool_result"; id: string; text: string; paths: string[] }
  | { type: "preview"; id: string; path: string; summary: string[] }
  | { type: "memo_preview"; id: string; memo: string; target: "ppt" | "xlsx"; text: string }
  | { type: "strokes_preview"; drawing: string; width: number; height: number; strokes: AgentStroke[] }
  | { type: "assistant"; text: string }
  | { type: "error"; message: string }
  | { type: "done" };

/** `compare_versions` 결과의 변경 한 건. */
export interface VersionChange {
  kind: string;
  location: string;
  old: string;
  new: string;
}

/** `compare_versions` 결과를 표로 그릴 수 있게 해석한 모양. */
export interface VersionComparison {
  changes: VersionChange[];
  summary: string;
  error?: string;
}

/** 도구 이름이 `compare_versions`(MCP 접두어 허용)인지 확인한다. */
export function isCompareTool(name: string): boolean {
  return name === "compare_versions" || name.endsWith("__compare_versions");
}

/** `compare_versions` 결과 글자를 해석한다. 모양이 맞지 않으면 null (원문 그대로 보여준다). */
export function parseComparison(text: string | undefined): VersionComparison | null {
  if (!text) return null;
  try {
    const body = JSON.parse(text) as Record<string, unknown>;
    if (!body || !Array.isArray(body.changes)) return null;
    const changes: VersionChange[] = [];
    for (const c of body.changes as Record<string, unknown>[]) {
      if (typeof c?.kind !== "string" || typeof c.location !== "string") return null;
      changes.push({
        kind: c.kind,
        location: c.location,
        old: String(c.old ?? ""),
        new: String(c.new ?? ""),
      });
    }
    return {
      changes,
      summary: typeof body.summary === "string" ? body.summary : "",
      error: typeof body.error === "string" ? body.error : undefined,
    };
  } catch {
    return null;
  }
}


/** docmill MCP 도구 이름 앞부분. docmill이 아닌 도구(ToolSearch·Bash 등)는 내부 호출이라 채팅에 보이지 않는다. */
const DOCMILL_PREFIX = "mcp__docmill__";

/** 채팅에 보여 줄 docmill 도구의 한국어 작업 이름. 목록에 없으면 도구 이름을 그대로 쓴다. */
const TOOL_LABELS: Record<string, string> = {
  excel_to_report_ppt: "보고서 PPT 만들기",
  doc_to_task_table: "할 일 표 만들기",
  apply_template: "양식 적용",
  verify_numbers: "숫자 검증",
  suggest_actions: "작업 제안",
  guarded_edit: "범위 지켜 고치기",
  review_map: "확인할 곳 찾기",
  preflight: "보내기 전 점검",
  refresh_links: "원본 값으로 새로 고침",
  check_official_style: "공문 서식 점검",
  mask_text: "개인정보 가리기",
  unmask_text: "개인정보 되돌리기",
  find_contradictions: "숫자 모순 찾기",
  compare_versions: "버전 비교",
  insert_image: "이미지 넣기",
  register_reviewer: "결재자 기준 등록",
  rehearse_review: "결재 리허설",
  extract_segments: "번역할 글 뽑기",
  apply_translation: "번역본 만들기",
  make_translation_notes: "번역 정리본 만들기",
  consolidate_workbooks: "엑셀 합치기",
  compare_periods: "기간 비교",
  make_hwpx_report: "한글 보고서 만들기",
  index_workspace: "문서 색인",
  search_docs: "문서 검색",
  memo_to_ppt: "메모로 PPT 만들기",
  memo_to_xlsx: "메모로 엑셀 만들기",
  save_recipe: "레시피 저장",
  run_recipe: "레시피 실행",
};

/**
 * 사용자에게 보여 줄 도구인지: docmill 업무 도구만 보인다. Claude Code는 `mcp__docmill__` 접두어를 붙이고,
 * 사내용 `docmill agent`(FR-61)는 접두어 없이 도구 이름만 보내므로 알려진 도구 이름도 보인다.
 */
export function isVisibleTool(name: string): boolean {
  return name.startsWith(DOCMILL_PREFIX) || Object.hasOwn(TOOL_LABELS, name);
}

/** 도구 카드에 쓸 이름: 접두어를 뗀 도구 이름과 한국어 작업 이름. */
export function toolLabel(name: string): { short: string; label: string } {
  const short = name.startsWith(DOCMILL_PREFIX) ? name.slice(DOCMILL_PREFIX.length) : name;
  return { short, label: (Object.hasOwn(TOOL_LABELS, short) && TOOL_LABELS[short]) || short };
}

/** 이벤트 하나를 항목 목록에 반영한 새 목록을 돌려준다. */
export function applyEvent(items: ChatItem[], event: ChatEvent, nextId: number): ChatItem[] {
  if (event.type === "tool") {
    return [...items, { kind: "tool", id: nextId, toolId: event.id, name: event.name }];
  }
  if (event.type === "tool_result") {
    return items.map((it) =>
      it.kind === "tool" && it.toolId === event.id ? { ...it, result: event.text } : it,
    );
  }
  if (event.type === "preview") {
    const card: ChatItem = {
      kind: "preview",
      id: nextId,
      previewId: event.id,
      path: event.path,
      summary: event.summary,
      status: "pending",
    };
    return [...items, card];
  }
  if (event.type === "memo_preview") {
    const card: ChatItem = {
      kind: "memo",
      id: nextId,
      memoId: event.id,
      memo: event.memo,
      target: event.target,
      text: event.text,
      status: "pending",
    };
    return [...items, card];
  }
  if (event.type === "strokes_preview") {
    const card: ChatItem = {
      kind: "strokes",
      id: nextId,
      drawing: event.drawing,
      width: event.width,
      height: event.height,
      strokes: event.strokes,
      status: "pending",
    };
    return [...items, card];
  }
  if (event.type === "assistant") {
    return [...items, { kind: "assistant", id: nextId, text: event.text }];
  }
  if (event.type === "sources" && event.sources.length > 0) {
    return [...items, { kind: "sources", id: nextId, sources: event.sources }];
  }
  return items;
}

/** 출처를 눌렀을 때 원본 탭에서 강조할 근거 (문장 출처와 같은 동작을 쓴다). */
export function sourceRef(source: ChatSource): SentenceRef {
  return {
    text: source.excerpt || source.label,
    source: source.path,
    label: source.label,
    target: source.target,
  };
}

/** NDJSON 조각을 줄 단위 이벤트로 나눈다. 끝의 덜 온 줄은 `rest` 로 돌려준다. */
export function splitEvents(buffer: string): { events: ChatEvent[]; rest: string } {
  const lines = buffer.split("\n");
  const rest = lines.pop() ?? "";
  const events: ChatEvent[] = [];
  for (const line of lines) {
    if (!line.trim()) continue;
    try {
      events.push(JSON.parse(line) as ChatEvent);
    } catch {
      // 깨진 줄은 무시한다.
    }
  }
  return { events, rest };
}

/** 메시지를 서버에 보내고 이벤트를 하나씩 `onEvent` 로 넘긴다. 실패하면 error 이벤트로 알린다. */
export async function sendChat(
  body: { message: string; tabs: string[]; active: string | null },
  onEvent: (e: ChatEvent) => void,
): Promise<void> {
  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok || !res.body) {
      const err = (await res.json().catch(() => ({}))) as { error?: string };
      onEvent({ type: "error", message: err.error ?? `에이전트를 호출하지 못했어요 (${res.status}).` });
      return;
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const split = splitEvents(buffer);
      buffer = split.rest;
      split.events.forEach(onEvent);
    }
    splitEvents(buffer + "\n").events.forEach(onEvent);
  } catch {
    onEvent({ type: "error", message: "에이전트와 연결이 끊겼어요. 다시 시도하세요." });
  }
}

/** `/api/preflight` 응답 모양. */
export interface PreflightBody {
  checks: { name: string; status: string; count: number }[];
  error?: string;
}

/** 점검 결과를 채팅에 보일 줄 단위 글자로 만든다 (항목: 상태 · 위치 n곳). */
export function formatPreflight(body: PreflightBody): string {
  if (body.error) return `보내기 전 점검 실패: ${body.error}`;
  const lines = body.checks.map(
    (c) => `${c.name}: ${c.status}${c.count > 0 ? ` (${c.count}곳)` : ""}`,
  );
  return ["보내기 전 점검 결과", ...lines].join("\n");
}

/**
 * 저장 결과.
 * - saved: 편집 내용이 작업 폴더 파일에 반영됐다 (문서 서버 콜백까지 끝남).
 * - no-editor: 저장할 편집 세션이 없다 (편집기가 안 열림). 디스크 파일이 곧 최신이다.
 * - failed: 저장 요청·콜백이 실패했거나 시간 안에 끝나지 않았다. 디스크 파일이 낡았을 수 있다.
 */
export type SaveResult = "saved" | "no-editor" | "failed";

export const PREFLIGHT_NO_EDITOR_NOTE = "편집기가 열려 있지 않아 저장된 파일을 점검했어요.";
export const PREFLIGHT_UNSAVED_NOTE =
  "⚠ 저장하지 못해 마지막으로 저장된 파일을 점검했어요. 편집기에서 고친 내용은 이 결과에 없어요.";
export const PREFLIGHT_FAILED = "점검을 실행하지 못했어요. 잠시 뒤 다시 시도해 주세요.";

/**
 * 먼저 저장하고(서버는 문서 서버 콜백이 파일을 다 쓴 뒤 응답한다), 디스크 파일로 점검해 채팅 글자를 만든다.
 * 저장하지 못했으면 점검은 하되, 결과 위에 편집 내용이 빠졌다는 경고 한 줄을 붙인다 (재현 요청).
 * 편집 세션이 없으면 디스크 파일이 최신이므로 안내 한 줄을 붙인다.
 */
export async function preflightText(
  path: string,
  save: (path: string) => Promise<SaveResult>,
  fetchFn: typeof fetch = fetch,
): Promise<string> {
  let saved: SaveResult;
  try {
    saved = await save(path);
  } catch {
    saved = "failed";
  }
  let body: string;
  try {
    const res = await fetchFn(`/api/preflight?path=${encodeURIComponent(path)}`);
    body = formatPreflight((await res.json()) as PreflightBody);
  } catch {
    return PREFLIGHT_FAILED;
  }
  if (saved === "saved") return body;
  return `${saved === "no-editor" ? PREFLIGHT_NO_EDITOR_NOTE : PREFLIGHT_UNSAVED_NOTE}\n${body}`;
}

/** 미리보기 카드의 상태를 바꾼다. */
export function setPreviewStatus(
  items: ChatItem[],
  previewId: string,
  status: PreviewStatus,
): ChatItem[] {
  return items.map((it) =>
    it.kind === "preview" && it.previewId === previewId ? { ...it, status } : it,
  );
}

/** 그림 메모 확인 카드의 상태를 바꾼다. */
export function setMemoStatus(items: ChatItem[], memoId: string, status: PreviewStatus): ChatItem[] {
  return items.map((it) => (it.kind === "memo" && it.memoId === memoId ? { ...it, status } : it));
}

/** '그림 미리보기' 카드(채팅 항목 id)의 상태를 바꾼다 (FR-68). */
export function setStrokesStatus(items: ChatItem[], id: number, status: PreviewStatus): ChatItem[] {
  return items.map((it) => (it.kind === "strokes" && it.id === id ? { ...it, status } : it));
}

/** 미리보기를 적용(apply)하거나 취소(cancel)한다. 성공하면 true. */
export async function decidePreview(action: "apply" | "cancel", id: string): Promise<boolean> {
  try {
    const res = await fetch(`/api/preview/${action}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ id }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

const TRANSLATABLE = [".docx", ".pptx", ".xlsx", ".hwp", ".hwpx"];

/** 번역할 수 있는 문서(docx·pptx·xlsx·hwp·hwpx)인지 확장자로 본다 (FR-52). */
export function canTranslate(path: string | null): path is string {
  if (!path) return false;
  const lower = path.toLowerCase();
  return TRANSLATABLE.some((ext) => lower.endsWith(ext));
}

/**
 * [번역하기] 제안이 에이전트에 보낼 문구 (FR-52). 번역은 에이전트가 하고, 문서 작업은 docmill 도구로 한다.
 * 한글(hwp·hwpx)은 번역본 파일을 만들 수 없어 정리본만 요청한다.
 */
export function translateMessage(path: string): string {
  const hwp = /\.hwpx?$/i.test(path);
  const steps = hwp
    ? "make_translation_notes로 원문·번역 대조 정리본(docx)을 만들어 줘"
    : "apply_translation으로 서식이 그대로인 번역본을 만들고, make_translation_notes로 정리본도 만들어 줘";
  return (
    `${path} 문서를 한국어로 번역해 줘. extract_segments로 옮길 글을 뽑아 translate가 true인 조각을 번역한 뒤, ` +
    `${steps}. 핵심 요약과 용어 정리도 함께 넣어 줘.`
  );
}

/** 채팅 요청이 하나만 돌도록 동기적으로 잡는 실행 가드 (React `useRef<boolean>`와 같은 모양). */
export interface RunGuard {
  current: boolean;
}

/**
 * 가드가 비어 있을 때만 `task`를 실행한다. 가드는 즉시(동기적으로) 잡고, 작업이 끝나면(성공·실패 모두) 푼다.
 * 이미 다른 요청이 돌고 있으면 실행하지 않고 false를 돌려준다.
 */
export async function runExclusive(guard: RunGuard, task: () => Promise<void>): Promise<boolean> {
  if (guard.current) return false;
  guard.current = true;
  try {
    await task();
  } finally {
    guard.current = false;
  }
  return true;
}

export const TRANSLATE_SAVE_FAILED = "저장하지 못해 번역을 시작하지 않았어요. 다시 시도해 주세요.";

/**
 * [번역하기] 흐름 (FR-52): 가드를 잡은 채로 먼저 저장하고, 저장에 성공하면 번역 요청을 보낸다.
 * 저장이 실패하면 요청을 보내지 않고 `onSaveFailed`를 부른다. 저장 중에도 가드가 잡혀 있어
 * 다른 보내기·번역하기는 시작되지 않는다. 실행하지 않았으면 false.
 */
export function saveThenTranslate(
  guard: RunGuard,
  path: string,
  save: (path: string) => Promise<SaveResult>,
  send: (message: string) => Promise<void>,
  onSaveFailed: () => void,
): Promise<boolean> {
  return runExclusive(guard, async () => {
    let saved: SaveResult;
    try {
      saved = await save(path);
    } catch {
      saved = "failed";
    }
    if (saved === "failed") onSaveFailed();
    else await send(translateMessage(path));
  });
}
