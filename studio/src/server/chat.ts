import { spawn } from "node:child_process";
import path from "node:path";
import { hwpTarget, sourceLabel, type HwpTarget } from "./sentences.js";

/** 에이전트가 이 시간 안에 끝나지 않으면 실패로 처리한다. */
export const AGENT_TIMEOUT_MS = 120_000;

/** 에이전트에 넘기지 않는 환경 변수 (구독 인증만 쓰고 API 키는 쓰지 않는다). */
const BLOCKED_ENV = ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"];

/** 채팅으로 만든 결과 파일을 모으는 작업 폴더 안 하위 폴더. */
export const OUTPUT_SUBDIR = "결과";

export interface ChatRequest {
  message: string;
  tabs: string[];
  active: string | null;
  /** 개인정보를 가린 열린 문서 내용 (경로는 작업 폴더 기준 상대 경로). */
  documents?: { path: string; text: string }[];
  /** 사용자 설정(부서·결재 라인 등)을 옮긴 줄. 에이전트 입력에 그대로 들어간다. */
  settingsLines?: string[];
  /** 활성 파일 종류에 따라 붙이는 안내 줄 (예: 그림 탭의 메모 안내, FR-67). */
  extraLines?: string[];
}

/** 에이전트가 그림에 더할 획 하나 (FR-68). 좌표는 캔버스 픽셀이며 서버가 캔버스 안으로 잘라 둔다. */
export interface AgentStroke {
  color: string;
  width: number;
  points: [number, number][];
}

/** 답의 근거 출처 하나 (FR-61 `docmill agent` result 이벤트의 `sources` 항목). */
export interface ChatSource {
  /** 작업 폴더 기준 원본 경로. */
  path: string;
  /** 근거 위치 문구 (예: `2~3번째 문단`, `시트!A1:B3`). */
  label: string;
  /** 근거 본문 발췌. */
  excerpt: string;
  /** 한글 원본이면 편집기에서 바로 이동할 본문 문단. */
  target: HwpTarget | null;
}

/** 클라이언트로 흘려보내는 채팅 이벤트. */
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

/**
 * 에이전트 실행 환경: 현재 환경에서 API 키 계열을 빼고, 작업 폴더가 있으면 docmill 도구의 결과 저장 폴더
 * (`DOCMILL_OUTPUT_DIR`)를 작업 폴더의 `결과/`로 맞춘다. 그래야 채팅으로 만든 파일이 작업 폴더 안에 생겨 새 탭으로
 * 열리고, 출처·미리보기 같은 부속 파일이 작업 폴더 맨 위를 어지럽히지 않는다.
 */
export function agentEnv(base: NodeJS.ProcessEnv, workspace?: string): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = {};
  for (const [k, v] of Object.entries(base)) {
    if (!BLOCKED_ENV.includes(k.toUpperCase())) env[k] = v;
  }
  if (workspace) env.DOCMILL_OUTPUT_DIR = path.join(workspace, OUTPUT_SUBDIR);
  return env;
}

/** 셸 인자 하나로 감싼다 (Windows 는 큰따옴표, 그 밖은 작은따옴표). */
function shellQuote(value: string, win: boolean): string {
  return win ? `"${value.replace(/"/g, '\\"')}"` : `'${value.replace(/'/g, "'\\''")}'`;
}

/**
 * Claude Code 권한 규칙의 경로는 gitignore 식 패턴이라 `*`·`?`·`[`·`]`·`\\` 가 특수 문자다.
 * 파일 이름 그대로 맞도록 앞에 `\\` 를 붙여 이스케이프한다.
 */
export function escapeRulePath(p: string): string {
  return p.replace(/[\\*?[\]]/g, "\\$&");
}

/**
 * 그림 세션(FR-67·FR-68)의 권한 인자: 설정 파일의 MCP 서버를 무시하고(`--strict-mcp-config`), `Bash`·모든 MCP 도구를
 * 거부 규칙으로 막고, `writable` 파일들에만 쓰기(`Edit(//<절대 경로>)`, Write 에도 적용)를 허락한다.
 * 기본 claude 명령과 사용자가 정한 에이전트 명령(DOCMILL_STUDIO_AGENT_CMD) 뒤에 똑같이 붙인다.
 */
export function writeLimitArgs(writable: string[]): string {
  const win = process.platform === "win32";
  // Claude Code 권한 규칙: `//` 로 시작하면 절대 경로, Edit 규칙은 Write 에도 적용된다.
  const rules = writable.map((p) => shellQuote(`Edit(/${escapeRulePath(p.split(path.sep).join("/")).replace(/^\/?/, "/")})`, win));
  const deny = ["Bash", "mcp__*"].map((t) => shellQuote(t, win)).join(" ");
  return `--strict-mcp-config --disallowedTools ${deny} --allowedTools ${rules.join(" ")}`;
}

/**
 * 기본 에이전트 명령(claude CLI + docmill MCP 서버).
 * `writable` 을 주면(그림 메모 세션, FR-67) docmill MCP 서버를 붙이지 않고 그 파일들에만 쓰기를 허락한다.
 * `--allowedTools` 는 허용을 더할 뿐이므로, 설정 파일의 MCP 서버는 `--strict-mcp-config` 로 무시하고
 * `Bash`·모든 MCP 도구는 거부 규칙(허용 규칙보다 우선)으로 막는다. 그래야 사용자·프로젝트 설정에 허용 규칙이 있어도
 * '읽은 내용 확인' 카드에서 적용하기 전에 에이전트가 memo_to_ppt·memo_to_xlsx·`docmill memo-doc` 로 문서를 만들 수 없다.
 */
export function defaultAgentCommand(writable: string[] = []): string {
  const win = process.platform === "win32";
  const head = "claude -p --output-format stream-json --verbose";
  if (writable.length > 0) return `${head} ${writeLimitArgs(writable)}`;
  const mcp = JSON.stringify({ mcpServers: { docmill: { command: "docmill", args: ["mcp"] } } });
  return `${head} --mcp-config ${shellQuote(mcp, win)} --allowedTools "mcp__docmill__*"`;
}

/** 에이전트 stdin 으로 넘길 프롬프트: 열린 탭 목록·활성 파일(절대 경로)과 사용자 메시지. */
export function buildPrompt(workspace: string, req: ChatRequest): string {
  const abs = (p: string): string => path.join(workspace, ...p.split("/"));
  const lines = [
    `작업 폴더: ${workspace}`,
    `활성 파일: ${req.active ? abs(req.active) : "(없음)"}`,
    "열린 탭:",
    ...req.tabs.map((t) => `- ${path.basename(t)} → ${abs(t)}`),
    "사용자가 파일 이름으로 다른 탭을 가리키면 위 목록의 경로를 쓰고, 결과 파일은 새 파일로 저장하세요.",
    ...(req.settingsLines?.length ? ["", ...req.settingsLines] : []),
    ...(req.documents ?? []).flatMap((d) => ["", `문서 내용 (${path.basename(d.path)}, 개인정보는 [주민번호1] 같은 자리표로 가림):`, d.text]),
    ...(req.extraLines ?? []),
    "",
    "사용자 메시지:",
    req.message,
  ];
  return lines.join("\n") + "\n";
}

/** 도구 결과 텍스트(JSON)에서 `path` 키의 문자열 값을 모은다. JSON 이 아니면 빈 목록. */
export function extractPaths(text: string): string[] {
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    return [];
  }
  const found: string[] = [];
  const walk = (v: unknown, depth: number): void => {
    if (depth > 6 || v === null || typeof v !== "object") return;
    if (Array.isArray(v)) {
      v.forEach((x) => walk(x, depth + 1));
      return;
    }
    for (const [k, x] of Object.entries(v)) {
      if (k === "path" && typeof x === "string") found.push(x);
      else walk(x, depth + 1);
    }
  };
  walk(data, 0);
  return found;
}

function resultText(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .map((c: unknown) => {
      const text = (c as { text?: unknown } | null)?.text;
      return typeof text === "string" ? text : "";
    })
    .join("");
}

/** result 이벤트의 `sources`에서 형식이 맞는 출처만 꺼낸다 (작업 폴더 밖 경로는 뺀다). */
export function parseSources(value: unknown): ChatSource[] {
  if (!Array.isArray(value)) return [];
  const out: ChatSource[] = [];
  for (const raw of value as unknown[]) {
    if (typeof raw !== "object" || raw === null) continue;
    const item = raw as Record<string, unknown>;
    const file = item.path;
    if (typeof file !== "string" || file === "" || path.isAbsolute(file) || file.split(/[\\/]/).includes("..")) {
      continue;
    }
    const location =
      typeof item.location === "object" && item.location !== null ? (item.location as Record<string, unknown>) : {};
    out.push({
      path: file,
      label: typeof item.label === "string" && item.label !== "" ? item.label : sourceLabel(location),
      excerpt: typeof item.excerpt === "string" ? item.excerpt : "",
      target: hwpTarget(location),
    });
  }
  return out;
}

/** stream-json 한 줄을 채팅 이벤트 목록으로 바꾼다. 알 수 없는 줄은 무시한다. */
export function parseLine(line: string): ChatEvent[] {
  let obj: { type?: string; message?: { content?: unknown }; sources?: unknown };
  try {
    obj = JSON.parse(line) as typeof obj;
  } catch {
    return [];
  }
  if (obj?.type === "result") {
    const sources = parseSources(obj.sources);
    return sources.length > 0 ? [{ type: "sources", sources }] : [];
  }
  const content = obj?.message?.content;
  if (!Array.isArray(content)) return [];
  const events: ChatEvent[] = [];
  for (const raw of content as Record<string, unknown>[]) {
    if (obj.type === "assistant" && raw.type === "tool_use") {
      events.push({ type: "tool", id: String(raw.id), name: String(raw.name), input: raw.input });
    } else if (obj.type === "assistant" && raw.type === "text" && typeof raw.text === "string") {
      events.push({ type: "assistant", text: raw.text });
    } else if (obj.type === "user" && raw.type === "tool_result") {
      const text = resultText(raw.content);
      events.push({ type: "tool_result", id: String(raw.tool_use_id), text, paths: extractPaths(text) });
    }
  }
  return events;
}

/** 시간 초과·중단 뒤 에이전트 프로세스가 닫히기를 기다리는 최대 시간. */
export const KILL_WAIT_MS = 5_000;

/**
 * 에이전트를 실행하고 이벤트를 `emit` 으로 보낸다. 실패·시간 초과도 error 이벤트로 알리고 예외는 던지지 않는다.
 * `signal` 이 중단되면 프로세스를 정리한다. 시간 초과·중단 때도 프로세스(트리)가 닫힌 뒤에 `done` 을 보내고
 * 끝나므로, 호출부는 반환 뒤 에이전트가 더 이상 파일을 쓰지 않는다고 볼 수 있다 (닫히지 않으면 `killWaitMs` 뒤 끝낸다).
 */
export function runAgent(opts: {
  command: string;
  cwd: string;
  prompt: string;
  emit: (e: ChatEvent) => void;
  signal?: AbortSignal;
  timeoutMs?: number;
  killWaitMs?: number;
}): Promise<void> {
  const timeoutMs = opts.timeoutMs ?? AGENT_TIMEOUT_MS;
  const killWaitMs = opts.killWaitMs ?? KILL_WAIT_MS;
  return new Promise((resolve) => {
    const win = process.platform === "win32";
    const child = spawn(opts.command, {
      cwd: opts.cwd,
      env: agentEnv(process.env, opts.cwd),
      shell: true,
      detached: !win,
      stdio: ["pipe", "pipe", "pipe"],
    });
    let stopped = false; // 더 이상 이벤트를 내보내지 않는다
    let settled = false;
    let stderr = "";
    let buffer = "";
    let markClosed: () => void = () => undefined;
    const closed = new Promise<void>((r) => (markClosed = r));
    /** 프로세스 트리를 끝낸다. Windows 는 taskkill 이 끝날 때까지 기다린다. */
    const kill = (): Promise<void> => {
      try {
        if (win && child.pid) {
          const tk = spawn("taskkill", ["/pid", String(child.pid), "/t", "/f"], { stdio: "ignore" });
          return new Promise((r) => {
            tk.once("exit", () => r());
            tk.once("error", () => r());
          });
        }
        if (child.pid) process.kill(-child.pid, "SIGKILL");
      } catch {
        child.kill("SIGKILL");
      }
      return Promise.resolve();
    };
    const settle = (): void => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      opts.signal?.removeEventListener("abort", onAbort);
      opts.emit({ type: "done" });
      resolve();
    };
    /** 정상 종료·실행 실패: 프로세스가 이미 끝났으므로 바로 마친다. */
    const finish = (error?: string): void => {
      if (stopped) return;
      stopped = true;
      if (error) opts.emit({ type: "error", message: error });
      settle();
    };
    /** 시간 초과·중단: 오류는 바로 알리고, 프로세스가 닫힌 뒤(또는 상한 뒤)에 마친다. */
    const stop = (error?: string): void => {
      if (stopped) return;
      stopped = true;
      clearTimeout(timer);
      if (error) opts.emit({ type: "error", message: error });
      let cap: NodeJS.Timeout | undefined;
      const limit = new Promise<void>((r) => (cap = setTimeout(r, killWaitMs)));
      void Promise.race([Promise.all([kill(), closed]), limit]).then(() => {
        clearTimeout(cap);
        settle();
      });
    };
    const timer = setTimeout(() => {
      stop(`에이전트가 ${Math.round(timeoutMs / 1000)}초 안에 끝나지 않아 중단했어요 (시간 초과).`);
    }, timeoutMs);
    const onAbort = (): void => stop();
    opts.signal?.addEventListener("abort", onAbort);
    child.stdout.on("data", (chunk: Buffer) => {
      buffer += chunk.toString("utf-8");
      let nl: number;
      while ((nl = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, nl).trim();
        buffer = buffer.slice(nl + 1);
        if (line && !stopped) parseLine(line).forEach(opts.emit);
      }
    });
    child.stderr.on("data", (chunk: Buffer) => {
      stderr = (stderr + chunk.toString("utf-8")).slice(-2000);
    });
    child.stdin.on("error", () => undefined);
    child.on("error", (err) => {
      markClosed();
      finish(`에이전트를 실행하지 못했어요: ${err.message}`);
    });
    child.on("close", (code) => {
      markClosed();
      if (stopped) return;
      if (buffer.trim()) parseLine(buffer.trim()).forEach(opts.emit);
      if (code === 0) return finish();
      const detail = stderr.trim();
      finish(`에이전트가 오류로 끝났어요 (종료 코드 ${code ?? "알 수 없음"})${detail ? `: ${detail}` : ""}`);
    });
    child.stdin.end(opts.prompt);
  });
}
