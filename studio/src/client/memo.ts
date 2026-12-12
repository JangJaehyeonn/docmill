/** 메모(.md·.txt) 파일인지 확인한다. */
export function isMemoPath(path: string): boolean {
  return /\.(md|txt)$/i.test(path);
}

/** 입력이 멈춘 뒤 자동 저장까지 기다리는 시간(밀리초). */
export const MEMO_AUTOSAVE_MS = 1000;

/** 메모별 저장 대기열: 앞선 저장이 끝난 뒤에 다음 저장을 보낸다. */
const queues = new Map<string, Promise<unknown>>();
/** 저장하지 못한 입력 초안. 탭이 닫혀도 다시 열면 이어서 쓸 수 있다. */
export const memoDrafts = new Map<string, string>();
/** 에이전트 결과로 다시 불러올 메모 경로. 이때는 종료 저장으로 결과를 덮지 않는다. */
const agentReloads = new Set<string>();

/** 같은 메모의 저장·불러오기를 앞선 작업이 끝난 뒤에 차례로 실행한다. */
export function enqueueMemo<T>(key: string, task: () => Promise<T>): Promise<T> {
  const run = (queues.get(key) ?? Promise.resolve()).then(task, task);
  queues.set(key, run.catch(() => undefined));
  return run;
}

/** 에이전트 결과 재로드를 표시한다. 편집기는 종료 저장 대신 입력을 초안으로만 남긴다. */
export function markAgentReload(path: string): void {
  agentReloads.add(path);
}

/** 에이전트 결과 재로드 중인지 확인한다. */
export function isAgentReload(path: string): boolean {
  return agentReloads.has(path);
}

/** 재로드 표시를 지우고, 표시가 있었는지 돌려준다. */
export function takeAgentReload(path: string): boolean {
  return agentReloads.delete(path);
}

export type NewMemoResult = { path: string; name: string } | { error: string };

/** 새 메모를 만든다. 연결 오류도 실패 이유로 돌려준다. */
export async function requestNewMemo(name: string, fetchFn: typeof fetch = fetch): Promise<NewMemoResult> {
  try {
    const res = await fetchFn("/api/memo/new", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ name }),
    });
    const body = (await res.json()) as { path?: unknown; name?: unknown; error?: unknown };
    if (res.ok && typeof body.path === "string" && typeof body.name === "string") {
      return { path: body.path, name: body.name };
    }
    return { error: typeof body.error === "string" ? body.error : "메모를 만들지 못했어요." };
  } catch {
    return { error: "메모를 만들지 못했어요. 연결 상태를 확인하고 다시 시도해 주세요." };
  }
}
