import { useEffect, useRef, useState } from "react";
import {
  applyEvent,
  canTranslate,
  decidePreview,
  preflightText,
  type SaveResult,
  sendChat,
  setPreviewStatus,
  type ChatEvent,
  type ChatItem,
  isCompareTool,
  parseComparison,
  translateMessage,
  type VersionComparison,
} from "./chat";

/** 버전 비교 결과(종류·위치·이전 값·새 값)를 표로 보여준다. */
function ComparisonTable(props: { comparison: VersionComparison }) {
  const { changes, summary, error } = props.comparison;
  if (error) return <p role="alert">{error}</p>;
  if (changes.length === 0) return <p className="hint">바뀐 곳이 없어요.</p>;
  return (
    <div>
      <p className="hint">{summary}</p>
      <table className="compare-table">
        <caption>버전 비교 결과</caption>
        <thead>
          <tr>
            <th scope="col">종류</th>
            <th scope="col">위치</th>
            <th scope="col">이전 값</th>
            <th scope="col">새 값</th>
          </tr>
        </thead>
        <tbody>
          {changes.map((c, i) => (
            <tr key={`${c.location}-${i}`}>
              <td>{c.kind}</td>
              <td>{c.location}</td>
              <td>{c.old}</td>
              <td>{c.new}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface Suggestion {
  label: string;
  tool: string;
  message: string;
}

/** 오른쪽 채팅 패널. 결과로 바뀌거나 생긴 파일 경로는 `onPaths` 로 알린다. */
export function ChatPanel(props: {
  tabs: string[];
  active: string | null;
  onPaths: (paths: string[]) => void;
  onSave: (path: string) => Promise<SaveResult>;
}) {
  const [items, setItems] = useState<ChatItem[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const counter = useRef(0);
  const pathsRef = useRef(props.onPaths);
  pathsRef.current = props.onPaths;

  // 활성 파일이 바뀌면 그 파일의 작업 제안을 불러온다 (규칙 기반, AI 없음).
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  useEffect(() => {
    const path = props.active;
    setSuggestions([]);
    if (!path) return;
    let stale = false;
    fetch(`/api/suggest?path=${encodeURIComponent(path)}`)
      .then((r) => (r.ok ? r.json() : { suggestions: [] }))
      .then((b: { suggestions?: Suggestion[] }) => {
        if (!stale) setSuggestions(b.suggestions ?? []);
      })
      .catch(() => undefined);
    return () => {
      stale = true;
    };
  }, [props.active]);

  const decide = async (action: "apply" | "cancel", id: string, path: string): Promise<void> => {
    setItems((s) => setPreviewStatus(s, id, "working"));
    const ok = await decidePreview(action, id);
    if (!ok) {
      setItems((s) => setPreviewStatus(s, id, "pending"));
      setError(action === "apply" ? "변경을 적용하지 못했어요." : "미리보기를 취소하지 못했어요.");
      return;
    }
    // 취소하면 카드를 지우고, 적용하면 결과만 남긴다.
    setItems((s) =>
      action === "cancel"
        ? s.filter((it) => !(it.kind === "preview" && it.previewId === id))
        : setPreviewStatus(s, id, "applied"),
    );
    if (action === "apply") pathsRef.current([path]);
  };

  const submit = async (override?: string): Promise<void> => {
    const message = (override ?? text).trim();
    if (!message || busy) return;
    if (override === undefined) setText("");
    setError(null);
    setBusy(true);
    setItems((s) => [...s, { kind: "user", id: ++counter.current, text: message }]);
    const onEvent = (e: ChatEvent): void => {
      if (e.type === "error") setError(e.message);
      else if (e.type === "tool_result" && e.paths.length > 0) pathsRef.current(e.paths);
      const id = ++counter.current;
      setItems((s) => applyEvent(s, e, id));
    };
    await sendChat({ message, tabs: props.tabs, active: props.active }, onEvent);
    setBusy(false);
  };

  // 에이전트 없이 preflight 도구를 바로 불러 항목별 결과를 채팅에 보여준다.
  const runPreflightCheck = async (): Promise<void> => {
    const path = props.active;
    if (!path || busy) return;
    setError(null);
    setBusy(true);
    setItems((s) => [...s, { kind: "user", id: ++counter.current, text: "보내기 전 점검" }]);
    // 저장하지 않은 편집도 점검되도록 먼저 저장하고, 저장이 끝난 파일로 점검한다.
    const text = await preflightText(path, props.onSave);
    setItems((s) => [...s, { kind: "assistant", id: ++counter.current, text }]);
    setBusy(false);
  };

  return (
    <aside className="chat" aria-label="AI 채팅">
      <h2>AI 채팅</h2>
      {suggestions.length > 0 && (
        <div className="suggestions" role="group" aria-label="작업 제안">
          {suggestions.map((s) => (
            <button
              key={s.tool + s.label}
              type="button"
              disabled={busy}
              title={s.message}
              onClick={() => void submit(s.message)}
            >
              {s.label}
            </button>
          ))}
        </div>
      )}
      <div className="suggestions">
        <button type="button" className="ghost" disabled={busy || !props.active} onClick={() => void runPreflightCheck()}>
          보내기 전 점검
        </button>
        <button
          type="button"
          className="ghost"
          disabled={busy || !canTranslate(props.active)}
          onClick={() => {
            const path = props.active;
            if (!path || !canTranslate(path)) return;
            // 저장하지 않은 편집도 번역되도록 먼저 저장하고, 저장에 실패하면 요청을 보내지 않는다.
            void props.onSave(path).then((saved) => {
              if (saved === "failed") setError("저장하지 못해 번역을 시작하지 않았어요. 다시 시도해 주세요.");
              else void submit(translateMessage(path));
            });
          }}
        >
          번역하기
        </button>
      </div>
      <div className="chat-log" role="log" aria-live="polite">
        {items.map((it) =>
          it.kind === "user" ? (
            <div key={it.id} data-role="user" className="bubble user">
              {it.text}
            </div>
          ) : it.kind === "tool" ? (
            <details key={it.id} data-role="tool-card" className="tool-card">
              <summary>도구 호출: {it.name}</summary>
              {isCompareTool(it.name) && parseComparison(it.result) ? (
                <ComparisonTable comparison={parseComparison(it.result) as VersionComparison} />
              ) : (
                <pre>{it.result ?? "실행 중…"}</pre>
              )}
            </details>
          ) : it.kind === "preview" ? (
            <div key={it.id} data-role="preview-card" className="tool-card">
              <strong>{it.path} 변경 미리보기</strong>
              <ul>
                {it.summary.map((l) => (
                  <li key={l}>{l}</li>
                ))}
              </ul>
              {it.status === "applied" && <p className="hint">적용했어요.</p>}
              {(it.status === "pending" || it.status === "working") && (
                <div>
                  <button
                    type="button"
                    disabled={it.status === "working"}
                    onClick={() => void decide("apply", it.previewId, it.path)}
                  >
                    적용
                  </button>
                  <button
                    type="button"
                    disabled={it.status === "working"}
                    onClick={() => void decide("cancel", it.previewId, it.path)}
                  >
                    취소
                  </button>
                </div>
              )}
            </div>
          ) : (
            <div key={it.id} data-role="assistant" className="bubble assistant">
              {it.text}
            </div>
          ),
        )}
        {busy && <p className="hint">에이전트가 작업 중이에요…</p>}
      </div>
      {error && (
        <div role="alert" className="alert">
          {error}
        </div>
      )}
      <form
        className="chat-form"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <label>
          메시지
          <textarea value={text} rows={3} placeholder="예: 이 표로 보고서 PPT 만들어 줘" onChange={(e) => setText(e.target.value)} />
        </label>
        <button type="submit" className="primary" disabled={busy}>
          보내기
        </button>
      </form>
    </aside>
  );
}
