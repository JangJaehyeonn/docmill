import { useCallback, useEffect, useRef, useState } from "react";
import { enqueueMemo, isAgentReload, MEMO_AUTOSAVE_MS, memoDrafts as drafts, takeAgentReload } from "./memo";

interface Props {
  path: string;
  /** 저장 함수를 바깥(채팅 전 저장 등)에서 부를 수 있게 등록한다. */
  register: (path: string, flush: (() => Promise<boolean>) | null) => void;
}

const LOAD_FAILED = "메모를 불러오지 못했어요.";
const AGENT_RELOADED =
  "에이전트가 바꾼 내용을 불러왔어요. 저장하지 않은 입력은 덮어쓰지 않고 초안으로 남겼어요. 탭을 닫았다 다시 열면 이어서 쓸 수 있어요.";

/** 서버가 알려준 불러오기 실패 이유. */
class MemoLoadError extends Error {}

/** 단순 메모 편집기: 글자 입력란과 저장 버튼, 입력이 멈추고 1초 뒤 자동 저장. */
export function MemoEditor({ path, register }: Props) {
  const [text, setText] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const latest = useRef("");
  const dirty = useRef(false);
  const ready = useRef(false);
  // 에이전트 결과를 보여 주면서 초안으로만 남겨 둔 입력. 결과를 저장해도 지우지 않는다.
  const held = useRef<string | undefined>(undefined);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const url = `/api/memo?path=${encodeURIComponent(path)}`;

  const flush = useCallback(async (): Promise<boolean> => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    // 불러오기 전에는 빈 내용으로 기존 메모를 덮어쓰지 않도록 거부한다.
    if (!ready.current) return false;
    return enqueueMemo(path, async () => {
      // 에이전트 결과를 다시 불러오는 중이면 대기 중이던 저장도 결과를 덮지 않는다.
      if (isAgentReload(path)) {
        if (dirty.current) drafts.set(path, latest.current);
        return false;
      }
      const sending = latest.current;
      try {
        const res = await fetch(url, {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ text: sending }),
        });
        if (!res.ok) throw new Error("save");
        if (latest.current === sending) {
          dirty.current = false;
          if (drafts.get(path) !== held.current) drafts.delete(path);
        }
        setMessage("저장했어요.");
        return true;
      } catch {
        // 더 새로 입력한 내용이 있으면 그것을 초안으로 남긴다.
        drafts.set(path, latest.current);
        setMessage("저장하지 못했어요. 저장 버튼으로 다시 시도해 주세요.");
        return false;
      }
    });
  }, [url, path]);

  useEffect(() => {
    let stopped = false;
    // 같은 메모의 앞선 저장이 끝난 뒤에 읽어야 오래된 내용으로 초안을 덮지 않는다.
    enqueueMemo(path, async () => {
      const r = await fetch(url);
      const b = (await r.json()) as { text?: unknown; error?: unknown };
      if (r.ok && typeof b.text === "string") return b.text;
      throw new MemoLoadError(typeof b.error === "string" ? b.error : LOAD_FAILED);
    })
      .then((saved) => {
        if (stopped) return;
        const draft = drafts.get(path);
        if (draft === saved) drafts.delete(path);
        // 에이전트 결과 재로드면 결과를 보여 주고, 남은 입력은 초안으로만 둔다.
        const agent = takeAgentReload(path);
        const keep = agent ? undefined : draft;
        held.current = agent && draft !== saved ? draft : undefined;
        latest.current = keep ?? saved;
        dirty.current = keep !== undefined && keep !== saved;
        ready.current = true;
        setText(latest.current);
        setLoaded(true);
        if (agent && draft !== undefined && draft !== saved) setMessage(AGENT_RELOADED);
        else if (dirty.current) setMessage("저장하지 못한 입력이 남아 있어요. 저장 버튼을 눌러 주세요.");
      })
      .catch((err: unknown) => {
        if (!stopped) setMessage(err instanceof MemoLoadError ? err.message : LOAD_FAILED);
      });
    return () => {
      stopped = true;
    };
  }, [url, path]);

  useEffect(() => {
    register(path, flush);
    return () => {
      register(path, null);
      if (isAgentReload(path)) {
        // 에이전트 결과를 다시 불러올 때는 종료 저장으로 결과를 덮지 않고 초안으로만 남긴다.
        if (timer.current) clearTimeout(timer.current);
        timer.current = null;
        if (dirty.current) drafts.set(path, latest.current);
        return;
      }
      // 탭을 닫거나 바꿀 때 아직 저장하지 않은 입력은 저장한다.
      if (dirty.current) {
        drafts.set(path, latest.current);
        void flush();
      }
    };
  }, [path, flush, register]);

  const onChange = (value: string): void => {
    latest.current = value;
    dirty.current = true;
    setText(value);
    setMessage(null);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => void flush(), MEMO_AUTOSAVE_MS);
  };

  return (
    <div className="memo-editor">
      <div className="editor-bar">
        <button type="button" className="primary" disabled={!loaded} onClick={() => void flush()}>
          저장
        </button>
        {message && <span className="hint">{message}</span>}
      </div>
      {/* 내용을 다 읽은 뒤에 입력란을 보인다. 빈 입력란이 먼저 보이면 읽기 전 값을 읽거나 덮을 수 있다. */}
      {loaded ? (
        <label className="memo-label">
          메모
          <textarea value={text} onChange={(e) => onChange(e.target.value)} />
        </label>
      ) : (
        <p className="hint">메모를 불러오는 중…</p>
      )}
    </div>
  );
}
