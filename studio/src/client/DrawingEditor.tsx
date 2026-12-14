import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  agentStrokesOp,
  canvasPoint,
  paintStrokes,
  registerStrokeTarget,
  extendStroke,
  claimDrawingDraft,
  discardDrawingDraft,
  DRAWING_GENERATION_HEADER,
  getDrawingDraft,
  markDrawingSaved,
  PAPER,
  queueDrawingSave,
  renderPlan,
  saveDrawingStatus,
  setDrawingDraft,
  startStroke,
  undo,
  type DrawOp,
  type PenSize,
} from "./drawing";

interface Props {
  path: string;
  /** 저장 함수를 바깥(채팅 전 저장 등)에서 부를 수 있게 등록한다. */
  register: (path: string, flush: (() => Promise<boolean>) | null) => void;
}

/** 그림판 탭: 캔버스에 펜(굵기 2단계)·지우개로 그리고, 되돌리기·전체 지우기·저장을 한다 (FR-67). */
export function DrawingEditor({ path, register }: Props) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const base = useRef<ImageBitmap | null>(null);
  const ops = useRef<DrawOp[]>([]);
  // 획 목록이 바뀐 횟수와 마지막으로 저장한 번호. 둘이 다르면 저장하지 않은 획이 있다.
  const version = useRef(0);
  const savedVersion = useRef(0);
  // 초안 소유 토큰(마운트 세대)과 초안 계보. 소유하지 않은 초안은 고치지 않는다.
  const owner = useRef(0);
  const epoch = useRef(0);
  // 그림을 읽을 때 서버가 준 파일 세대. 저장 요청에 실어 옛 파일 대상 저장을 서버가 거부하게 한다.
  const generation = useRef<string | undefined>(undefined);
  const drawingNow = useRef(false);
  const [loaded, setLoaded] = useState(false);
  const [tool, setTool] = useState<"pen" | "eraser">("pen");
  const [size, setSize] = useState<PenSize>("thin");
  const [count, setCount] = useState(0);
  const [message, setMessage] = useState<string | null>(null);
  const [dims, setDims] = useState({ width: 960, height: 600 });
  // 다른 곳에서 같은 그림이 바뀌어 저장이 거부됐는지(409). 사용자가 다시 불러오기를 고를 때까지 초안은 남긴다.
  const [stale, setStale] = useState(false);
  // 다시 불러오기를 누를 때마다 올라, 그림 읽기를 처음부터 다시 한다.
  const [reloadKey, setReloadKey] = useState(0);
  // 그림 읽기가 실패했는지. 실패하면 같은 편집기에서 다시 불러오기를 할 수 있게 버튼을 보인다.
  const [loadFailed, setLoadFailed] = useState(false);

  const redraw = useCallback(() => {
    const c = canvas.current;
    const ctx = c?.getContext("2d");
    if (!c || !ctx) return;
    const plan = renderPlan(ops.current);
    ctx.fillStyle = PAPER;
    ctx.fillRect(0, 0, c.width, c.height);
    if (plan.showBase && base.current) ctx.drawImage(base.current, 0, 0);
    paintStrokes(ctx, plan.strokes);
  }, []);

  // 탭을 옮겨도 이어서 그릴 수 있게 지금 상태를 경로별 초안으로 남긴다.
  const remember = useCallback(() => {
    if (!base.current) return;
    setDrawingDraft(path, owner.current, {
      base: base.current,
      ops: ops.current,
      version: version.current,
      savedVersion: savedVersion.current,
      epoch: epoch.current,
      generation: generation.current,
    });
  }, [path]);

  const update = (next: DrawOp[]): void => {
    ops.current = next;
    version.current += 1;
    setCount(next.length);
    setMessage(null);
    redraw();
    remember();
  };

  useEffect(() => {
    let stopped = false;
    const { token, draft } = claimDrawingDraft(path);
    owner.current = token;
    epoch.current = draft ? draft.epoch : token;
    if (draft) {
      // 저장하지 않은 획·되돌리기 기록이 남은 초안이 있으면 디스크 그림 대신 그것으로 다시 연다.
      base.current = draft.base;
      ops.current = draft.ops;
      version.current = draft.version;
      savedVersion.current = draft.savedVersion;
      generation.current = draft.generation;
      setCount(draft.ops.length);
      setDims({ width: draft.base.width, height: draft.base.height });
      setLoaded(true);
      return;
    }
    fetch(`/api/drawing?path=${encodeURIComponent(path)}`, { cache: "no-store" })
      .then(async (r) => {
        if (!r.ok) throw new Error("load");
        const gen = r.headers.get(DRAWING_GENERATION_HEADER) ?? undefined;
        return { img: await createImageBitmap(await r.blob()), gen };
      })
      .then(({ img, gen }) => {
        if (stopped) return;
        base.current = img;
        generation.current = gen;
        ops.current = [];
        version.current = 0;
        savedVersion.current = 0;
        // 캔버스 크기는 불러온 그림 크기를 따른다. 캔버스는 불러온 뒤에 보이고, 보이자마자 그림을 그린다.
        setDims({ width: img.width, height: img.height });
        setLoaded(true);
      })
      .catch(() => {
        if (stopped) return;
        setMessage("그림을 불러오지 못했어요.");
        setLoadFailed(true);
      });
    return () => {
      stopped = true;
    };
  }, [path, redraw, reloadKey]);

  // 캔버스가 화면에 붙거나 크기가 바뀌면(내용이 지워진다) 그리기 전에 다시 그린다.
  useLayoutEffect(() => {
    if (loaded) redraw();
  }, [loaded, dims, redraw]);

  // 저장은 경로별 줄에서 한다: 스냅샷(toBlob)부터 PUT 응답까지 앞 저장이 끝난 뒤에 시작한다.
  // 실패해도 획 목록(초안)은 그대로 두어 다시 저장할 수 있다.
  const save = useCallback(
    (onlyIfDirty: boolean): Promise<boolean> =>
      queueDrawingSave(path, async () => {
        const c = canvas.current;
        // 이전 편집기가 끝낸 저장도 초안의 저장 번호로 반영한다.
        const draft = getDrawingDraft(path);
        if (draft && draft.epoch === epoch.current) {
          savedVersion.current = Math.max(savedVersion.current, draft.savedVersion);
        }
        if (onlyIfDirty && version.current === savedVersion.current) return true;
        if (!c || !base.current) return false;
        const at = version.current;
        const mine = epoch.current;
        // 세대는 픽셀을 뜨기 전에 고정한다. 인코딩 중 다시 불러오기로 세대가 바뀌어도 옛 픽셀은 옛 세대로 보내져 409로 거부된다.
        const gen = generation.current;
        const png = await new Promise<Blob | null>((r) => c.toBlob(r, "image/png"));
        const status = png === null ? "failed" : await saveDrawingStatus(path, png, gen);
        const ok = status === "saved";
        if (ok) {
          savedVersion.current = Math.max(savedVersion.current, at);
          // 초안의 획 목록은 소유한 편집기만 바꾸고, 저장 번호는 이 스냅샷 기준으로만 올린다.
          markDrawingSaved(path, mine, at);
        }
        remember();
        setStale(status === "conflict");
        setMessage(
          ok
            ? "저장했어요."
            : status === "conflict"
              ? "다른 곳에서 이 그림이 바뀌어 저장하지 못했어요."
              : "저장하지 못했어요. 다시 시도해 주세요.",
        );
        return ok;
      }),
    [path, remember],
  );

  // 세대 충돌 뒤 사용자가 고르면, 저장하지 않은 초안을 버리고 지금 디스크의 그림을 다시 읽는다.
  const reload = (): void => {
    discardDrawingDraft(path);
    base.current = null;
    ops.current = [];
    setCount(0);
    setStale(false);
    setLoadFailed(false);
    setMessage(null);
    setLoaded(false);
    setReloadKey((k) => k + 1);
  };

  // 바깥(채팅 전 저장)에서는 저장하지 않은 획이 있을 때만 저장한다.
  const flush = useCallback(() => save(true), [save]);

  useEffect(() => {
    register(path, flush);
    return () => register(path, null);
  }, [path, flush, register]);

  // 채팅의 '그림 미리보기' 카드(FR-68)가 미리보기 이미지를 만들고 적용할 수 있게 손잡이를 내준다.
  const updateRef = useRef(update);
  updateRef.current = update;
  useEffect(() => {
    return registerStrokeTarget(path, {
      preview: (strokes) => {
        const c = canvas.current;
        if (!c) return null;
        const copy = document.createElement("canvas");
        copy.width = c.width;
        copy.height = c.height;
        const ctx = copy.getContext("2d");
        if (!ctx) return null;
        ctx.drawImage(c, 0, 0);
        const op = agentStrokesOp(strokes);
        if (op.kind === "group") paintStrokes(ctx, op.strokes);
        return copy.toDataURL("image/png");
      },
      apply: (strokes) => {
        if (!canvas.current || !base.current) return false;
        updateRef.current([...ops.current, agentStrokesOp(strokes)]);
        return true;
      },
    });
  }, [path]);

  const pointAt = (e: React.PointerEvent<HTMLCanvasElement>): [number, number] => {
    const c = e.currentTarget;
    return canvasPoint(e.clientX, e.clientY, c.getBoundingClientRect(), c.width, c.height);
  };

  return (
    <div className="drawing-editor">
      <div className="editor-bar" role="toolbar" aria-label="그림 도구">
        <button type="button" aria-pressed={tool === "pen"} onClick={() => setTool("pen")}>
          펜
        </button>
        <button type="button" aria-pressed={tool === "eraser"} onClick={() => setTool("eraser")}>
          지우개
        </button>
        <button type="button" aria-pressed={size === "thin"} onClick={() => setSize("thin")}>
          가늘게
        </button>
        <button type="button" aria-pressed={size === "thick"} onClick={() => setSize("thick")}>
          굵게
        </button>
        <button type="button" disabled={count === 0} onClick={() => update(undo(ops.current))}>
          되돌리기
        </button>
        <button type="button" disabled={!loaded} onClick={() => update([...ops.current, { kind: "clear" }])}>
          전체 지우기
        </button>
        <button type="button" className="primary" disabled={!loaded} onClick={() => void save(false)}>
          저장
        </button>
        {message && <span className="hint">{message}</span>}
        {stale && (
          <button type="button" onClick={reload}>
            지금 그림 다시 불러오기 (그린 내용 버림)
          </button>
        )}
        {loadFailed && (
          <button type="button" onClick={reload}>
            다시 불러오기
          </button>
        )}
      </div>
      {!loaded && !message && <p className="hint">그림을 불러오는 중…</p>}
      {loaded && (
      <canvas
        ref={canvas}
        className="drawing-canvas"
        aria-label="그림판"
        width={dims.width}
        height={dims.height}
        onPointerDown={(e) => {
          if (!loaded) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          drawingNow.current = true;
          update([...ops.current, startStroke(tool, size, pointAt(e))]);
        }}
        onPointerMove={(e) => {
          if (!drawingNow.current) return;
          ops.current = extendStroke(ops.current, pointAt(e));
          version.current += 1;
          redraw();
          remember();
        }}
        onPointerUp={() => {
          drawingNow.current = false;
        }}
        onPointerCancel={() => {
          drawingNow.current = false;
        }}
      />
      )}
    </div>
  );
}
