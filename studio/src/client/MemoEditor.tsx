import { useCallback, useEffect, useRef, useState } from "react";
import { MEMO_AUTOSAVE_MS } from "./memo";

interface Props {
  path: string;
  /** 저장 함수를 바깥(채팅 전 저장 등)에서 부를 수 있게 등록한다. */
  register: (path: string, flush: (() => Promise<boolean>) | null) => void;
}

/** 단순 메모 편집기: 글자 입력란과 저장 버튼, 입력이 멈추고 1초 뒤 자동 저장. */
export function MemoEditor({ path, register }: Props) {
  const [text, setText] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const latest = useRef("");
  const dirty = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const url = `/api/memo?path=${encodeURIComponent(path)}`;

  const flush = useCallback(async (): Promise<boolean> => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    const sending = latest.current;
    try {
      const res = await fetch(url, {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ text: sending }),
      });
      if (!res.ok) throw new Error("save");
      if (latest.current === sending) dirty.current = false;
      setMessage("저장했어요.");
      return true;
    } catch {
      setMessage("저장하지 못했어요.");
      return false;
    }
  }, [url]);

  useEffect(() => {
    let stopped = false;
    fetch(url)
      .then((r) => r.json() as Promise<{ text?: string }>)
      .then((b) => {
        if (stopped) return;
        latest.current = b.text ?? "";
        setText(latest.current);
        setLoaded(true);
      })
      .catch(() => {
        if (!stopped) setMessage("메모를 불러오지 못했어요.");
      });
    return () => {
      stopped = true;
    };
  }, [url]);

  useEffect(() => {
    register(path, flush);
    return () => {
      register(path, null);
      // 탭을 닫거나 바꿀 때 아직 저장하지 않은 입력은 저장한다.
      if (dirty.current) void flush();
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
