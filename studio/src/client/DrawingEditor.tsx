import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  canvasPoint,
  extendStroke,
  PAPER,
  renderPlan,
  saveDrawing,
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
  const drawingNow = useRef(false);
  const [loaded, setLoaded] = useState(false);
  const [tool, setTool] = useState<"pen" | "eraser">("pen");
  const [size, setSize] = useState<PenSize>("thin");
  const [count, setCount] = useState(0);
  const [message, setMessage] = useState<string | null>(null);
  const [dims, setDims] = useState({ width: 960, height: 600 });

  const redraw = useCallback(() => {
    const c = canvas.current;
    const ctx = c?.getContext("2d");
    if (!c || !ctx) return;
    const plan = renderPlan(ops.current);
    ctx.fillStyle = PAPER;
    ctx.fillRect(0, 0, c.width, c.height);
    if (plan.showBase && base.current) ctx.drawImage(base.current, 0, 0);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    for (const s of plan.strokes) {
      const [first, ...rest] = s.points;
      if (!first) continue;
      ctx.strokeStyle = s.color;
      ctx.fillStyle = s.color;
      ctx.lineWidth = s.width;
      if (rest.length === 0) {
        ctx.beginPath();
        ctx.arc(first[0], first[1], s.width / 2, 0, Math.PI * 2);
        ctx.fill();
        continue;
      }
      ctx.beginPath();
      ctx.moveTo(first[0], first[1]);
      for (const p of rest) ctx.lineTo(p[0], p[1]);
      ctx.stroke();
    }
  }, []);

  const update = (next: DrawOp[]): void => {
    ops.current = next;
    setCount(next.length);
    setMessage(null);
    redraw();
  };

  useEffect(() => {
    let stopped = false;
    fetch(`/api/drawing?path=${encodeURIComponent(path)}`, { cache: "no-store" })
      .then(async (r) => {
        if (!r.ok) throw new Error("load");
        return createImageBitmap(await r.blob());
      })
      .then((img) => {
        if (stopped) return;
        base.current = img;
        ops.current = [];
        // 캔버스 크기는 불러온 그림 크기를 따른다. 캔버스는 불러온 뒤에 보이고, 보이자마자 그림을 그린다.
        setDims({ width: img.width, height: img.height });
        setLoaded(true);
      })
      .catch(() => {
        if (!stopped) setMessage("그림을 불러오지 못했어요.");
      });
    return () => {
      stopped = true;
    };
  }, [path, redraw]);

  // 캔버스가 화면에 붙거나 크기가 바뀌면(내용이 지워진다) 그리기 전에 다시 그린다.
  useLayoutEffect(() => {
    if (loaded) redraw();
  }, [loaded, dims, redraw]);

  const flush = useCallback(async (): Promise<boolean> => {
    const c = canvas.current;
    if (!c || !base.current) return false;
    const png = await new Promise<Blob | null>((r) => c.toBlob(r, "image/png"));
    const ok = png !== null && (await saveDrawing(path, png));
    setMessage(ok ? "저장했어요." : "저장하지 못했어요. 다시 시도해 주세요.");
    return ok;
  }, [path]);

  useEffect(() => {
    register(path, flush);
    return () => register(path, null);
  }, [path, flush, register]);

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
        <button type="button" className="primary" disabled={!loaded} onClick={() => void flush()}>
          저장
        </button>
        {message && <span className="hint">{message}</span>}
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
          redraw();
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
