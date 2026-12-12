import { useCallback, useEffect, useRef, useState } from "react";
import { MEMO_AUTOSAVE_MS } from "./memo";

interface Props {
  path: string;
  /** 저장 함수를 바깥(채팅 전 저장 등)에서 부를 수 있게 등록한다. */
  register: (path: string, flush: (() => Promise<boolean>) | null) => void;
}

/** 메모별 저장 대기열: 앞선 저장이 끝난 뒤에 다음 저장을 보낸다. */
const queues = new Map<string, Promise<unknown>>();
/** 저장하지 못한 입력 초안. 탭이 닫혀도 다시 열면 이어서 쓸 수 있다. */
const drafts = new Map<string, string>();

const LOAD_FAILED = "메모를 불러오지 못했어요.";

/** 서버가 알려준 불러오기 실패 이유. */
class MemoLoadError extends Error {}

function enqueue<T>(key: string, task: () => Promise<T>): Promise<T> {
  const run = (queues.get(key) ?? Promise.resolve()).then(task, task);
  queues.set(key, run.catch(() => undefined));
  return run;
}

/** 단순 메모 편집기: 글자 입력란과 저장 버튼, 입력이 멈추고 1초 뒤 자동 저장. */
export function MemoEditor({ path, register }: Props) {
  const [text, setText] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const latest = useRef("");
  const dirty = useRef(false);
  const ready = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const url = `/api/memo?path=${encodeURIComponent(path)}`;

  const flush = useCallback(async (): Promise<boolean> => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    // 불러오기 전에는 빈 내용으로 기존 메모를 덮어쓰지 않도록 거부한다.
    if (!ready.current) return false;
    return enqueue(path, async () => {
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
          drafts.delete(path);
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
    fetch(url)
      .then(async (r) => {
        const b = (await r.json()) as { text?: unknown; error?: unknown };
        if (r.ok && typeof b.text === "string") return b.text;
        throw new MemoLoadError(typeof b.error === "string" ? b.error : LOAD_FAILED);
      })
      .then((saved) => {
        if (stopped) return;
        const draft = drafts.get(path);
        if (draft === saved) drafts.delete(path);
        latest.current = draft ?? saved;
        dirty.current = draft !== undefined && draft !== saved;
        ready.current = true;
        setText(latest.current);
        setLoaded(true);
        if (dirty.current) setMessage("저장하지 못한 입력이 남아 있어요. 저장 버튼을 눌러 주세요.");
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
      <label className="memo-label">
        메모
        <textarea value={text} disabled={!loaded} onChange={(e) => onChange(e.target.value)} />
      </label>
    </div>
  );
}
