import { useEffect, useRef, useState } from "react";
import {
  applyEvent,
  canTranslate,
  decidePreview,
  preflightText,
  runExclusive,
  saveThenTranslate,
  type SaveResult,
  sendChat,
  setMemoStatus,
  setPreviewStatus,
  setStrokesStatus,
  sourceRef,
  type ChatEvent,
  type ChatItem,
  isCompareTool,
  isVisibleTool,
  toolLabel,
  parseComparison,
  TRANSLATE_SAVE_FAILED,
  type VersionComparison,
} from "./chat";
import {
  agentStrokesPreview,
  applyAgentStrokes,
  decideDrawingMemo,
  DRAWING_SAVE_FAILED,
  saveDrawingBeforeChat,
  STROKES_APPLY_FAILED,
  targetLabel,
} from "./drawing";
import type { SentenceRef } from "./sentences";

/** '그림 미리보기' 카드 이미지: 카드가 처음 보일 때의 그림 위에 에이전트 획을 얹은 사본 (캔버스는 그대로). */
function StrokesPreviewImage(props: { item: Extract<ChatItem, { kind: "strokes" }> }) {
  const { drawing, strokes, width, height } = props.item;
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    setUrl(agentStrokesPreview(drawing, strokes, width, height));
  }, [drawing, strokes, width, height]);
  if (!url) return null;
  return <img className="strokes-preview" src={url} alt={`${drawing} 그림 미리보기`} />;
}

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
  /** 답의 출처를 누르면 원본 탭을 열고 근거 위치를 강조한다. */
  onSource: (ref: SentenceRef) => void;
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

  // '읽은 내용 확인' 카드 (FR-67): 적용하면 메모로 문서를 만들어 새 탭으로 열고, 취소하면 카드만 지운다.
  const decideMemo = async (action: "apply" | "cancel", memoId: string): Promise<void> => {
    setItems((s) => setMemoStatus(s, memoId, "working"));
    const result = await decideDrawingMemo(action, memoId);
    if (!result.ok) {
      setItems((s) => setMemoStatus(s, memoId, "pending"));
      setError(result.error);
      return;
    }
    setItems((s) =>
      action === "cancel"
        ? s.filter((it) => !(it.kind === "memo" && it.memoId === memoId))
        : setMemoStatus(s, memoId, "applied"),
    );
    if (action === "apply" && result.path) pathsRef.current([result.path]);
  };

  // '그림 미리보기' 카드 (FR-68): 적용하면 열린 그림판의 그리기 기록에 한 묶음으로 더하고(저장은 사용자가 한다),
  // 취소하면 카드만 지운다. 획 파일은 서버가 이미 지웠다.
  const decideStrokes = (action: "apply" | "cancel", it: Extract<ChatItem, { kind: "strokes" }>): void => {
    if (action === "cancel") {
      setItems((s) => s.filter((x) => !(x.kind === "strokes" && x.id === it.id)));
      return;
    }
    if (!applyAgentStrokes(it.drawing, it.strokes)) {
      setError(STROKES_APPLY_FAILED);
      return;
    }
    setError(null);
    setItems((s) => setStrokesStatus(s, it.id, "applied"));
  };

  // 채팅 요청(보내기·제안·번역하기·점검)이 겹치지 않게 동기적으로 잡는 실행 가드.
  // busy state는 렌더가 끝나야 바뀌어 이미 만들어진 핸들러가 옛 값을 보므로 가드로 대신하지 않는다.
  const running = useRef(false);

  // 가드를 잡은 호출자만 부른다.
  const runChat = async (message: string): Promise<void> => {
    setError(null);
    setBusy(true);
    setItems((s) => [...s, { kind: "user", id: ++counter.current, text: message }]);
    const onEvent = (e: ChatEvent): void => {
      if (e.type === "error") setError(e.message);
      else if (e.type === "tool_result" && e.paths.length > 0) pathsRef.current(e.paths);
      const id = ++counter.current;
      setItems((s) => applyEvent(s, e, id));
    };
    try {
      await sendChat({ message, tabs: props.tabs, active: props.active }, onEvent);
    } finally {
      setBusy(false);
    }
  };

  const submit = async (override?: string): Promise<void> => {
    const message = (override ?? text).trim();
    if (!message || running.current) return;
    if (override === undefined) setText("");
    await runExclusive(running, async () => {
      // 그림 탭이면 화면의 획을 먼저 저장한다. 저장하지 못하면 보내지 않는다 (FR-67).
      if (!(await saveDrawingBeforeChat(props.active, props.onSave))) {
        setError(DRAWING_SAVE_FAILED);
        if (override === undefined) setText(message);
        return;
      }
      await runChat(message);
    });
  };

  // 저장하지 않은 편집도 번역되도록 먼저 저장하고, 저장에 실패하면 요청을 보내지 않는다.
  const translate = (): void => {
    const path = props.active;
    if (!canTranslate(path)) return;
    void saveThenTranslate(running, path, props.onSave, runChat, () => setError(TRANSLATE_SAVE_FAILED));
  };

  // 에이전트 없이 preflight 도구를 바로 불러 항목별 결과를 채팅에 보여준다.
  const runPreflightCheck = async (): Promise<void> => {
    const path = props.active;
    if (!path) return;
    await runExclusive(running, async () => {
      setError(null);
      setBusy(true);
      setItems((s) => [...s, { kind: "user", id: ++counter.current, text: "보내기 전 점검" }]);
      try {
        // 저장하지 않은 편집도 점검되도록 먼저 저장하고, 저장이 끝난 파일로 점검한다.
        const text = await preflightText(path, props.onSave);
        setItems((s) => [...s, { kind: "assistant", id: ++counter.current, text }]);
      } finally {
        setBusy(false);
      }
    });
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
          onClick={translate}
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
          ) : it.kind === "sources" ? (
            <div key={it.id} data-role="sources" className="tool-card">
              <strong>출처</strong>
              <ul>
                {it.sources.map((s, i) => (
                  <li key={`${i}:${s.path}:${s.label}`}>
                    <button
                      type="button"
                      className="ghost"
                      data-role="source-link"
                      title={s.excerpt}
                      onClick={() => props.onSource(sourceRef(s))}
                    >
                      {s.path} ({s.label})
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ) : it.kind === "tool" ? (
            // 내부 호출(ToolSearch·Bash 등)은 숨기고, docmill 작업은 한 줄로 보인다. 자세한 결과는 펼쳐야 보인다.
            isVisibleTool(it.name) && (
              <details key={it.id} data-role="tool-card" className="tool-card compact">
                <summary>
                  {it.result === undefined ? "⏳" : "✓"} {toolLabel(it.name).label}
                  <span className="tool-name"> · {toolLabel(it.name).short}</span>
                </summary>
                {isCompareTool(it.name) && parseComparison(it.result) ? (
                  <ComparisonTable comparison={parseComparison(it.result) as VersionComparison} />
                ) : (
                  <pre>{it.result ?? "실행 중…"}</pre>
                )}
              </details>
            )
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
          ) : it.kind === "memo" ? (
            <div key={it.id} data-role="preview-card" className="tool-card">
              <strong>읽은 내용 확인</strong>
              <p className="hint">
                그림에서 읽은 내용이에요 ({it.memo}). 맞으면 적용을 눌러 {targetLabel(it.target)}로 만드세요.
              </p>
              <pre className="memo-preview">{it.text}</pre>
              {it.status === "applied" && <p className="hint">{targetLabel(it.target)}로 만들었어요.</p>}
              {(it.status === "pending" || it.status === "working") && (
                <div>
                  <button
                    type="button"
                    disabled={it.status === "working"}
                    onClick={() => void decideMemo("apply", it.memoId)}
                  >
                    적용
                  </button>
                  <button
                    type="button"
                    disabled={it.status === "working"}
                    onClick={() => void decideMemo("cancel", it.memoId)}
                  >
                    취소
                  </button>
                </div>
              )}
            </div>
          ) : it.kind === "strokes" ? (
            <div key={it.id} data-role="preview-card" className="tool-card">
              <strong>그림 미리보기</strong>
              <p className="hint">
                에이전트가 {it.drawing}에 그릴 획 {it.strokes.length}개예요. 적용하면 그림에 더해지고, 되돌리기 한 번에 모두 빠져요.
              </p>
              <StrokesPreviewImage item={it} />
              {it.status === "applied" && <p className="hint">그림에 더했어요. 저장을 눌러야 파일에 남아요.</p>}
              {(it.status === "pending" || it.status === "working") && (
                <div>
                  <button type="button" disabled={it.status === "working"} onClick={() => decideStrokes("apply", it)}>
                    적용
                  </button>
                  <button type="button" disabled={it.status === "working"} onClick={() => decideStrokes("cancel", it)}>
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
