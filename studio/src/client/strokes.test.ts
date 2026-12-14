import { describe, expect, it } from "vitest";
import { applyEvent, setStrokesStatus, type AgentStroke, type ChatItem } from "./chat";
import { agentStrokesOp, applyAgentStrokes, registerStrokeTarget, renderPlan, undo, type DrawOp } from "./drawing";

const agent: AgentStroke[] = [
  { color: "#ff0000", width: 8, points: [[10, 10], [100, 60]] },
  { color: "#0000ff", width: 4, points: [[20, 150]] },
];
const pen: DrawOp = { kind: "stroke", color: "#111111", width: 3, points: [[1, 1]] };

describe("agent strokes (FR-68)", () => {
  it("에이전트 획은 한 묶음으로 그려지고 되돌리기 한 번에 모두 빠진다", () => {
    const ops = [pen, agentStrokesOp(agent)];
    expect(renderPlan(ops).strokes.map((s) => s.color)).toEqual(["#111111", "#ff0000", "#0000ff"]);
    expect(undo(ops)).toEqual([pen]);
  });

  it("전체 지우기 뒤에는 앞 묶음을 그리지 않는다", () => {
    const plan = renderPlan([agentStrokesOp(agent), { kind: "clear" }, pen]);
    expect(plan.showBase).toBe(false);
    expect(plan.strokes).toEqual([pen]);
  });

  it("그림 미리보기 이벤트로 카드를 만들고 적용 상태를 바꾼다", () => {
    const items = applyEvent(
      [],
      { type: "strokes_preview", drawing: "그림1.png", width: 960, height: 600, strokes: agent },
      7,
    );
    expect(items).toEqual([
      { kind: "strokes", id: 7, drawing: "그림1.png", width: 960, height: 600, strokes: agent, status: "pending" },
    ]);
    const applied = setStrokesStatus(items, 7, "applied") as Extract<ChatItem, { kind: "strokes" }>[];
    expect(applied[0]?.status).toBe("applied");
  });

  it("열린 그림판에만 적용하고, 닫힌 편집기의 손잡이는 새 편집기를 지우지 않는다", () => {
    expect(applyAgentStrokes("a.png", agent)).toBe(false);
    const got: AgentStroke[][] = [];
    const first = registerStrokeTarget("a.png", { preview: () => null, apply: () => false });
    const drop = registerStrokeTarget("a.png", { preview: () => null, apply: (s) => (got.push(s), true) });
    first();
    expect(applyAgentStrokes("a.png", agent)).toBe(true);
    expect(got).toEqual([agent]);
    drop();
    expect(applyAgentStrokes("a.png", agent)).toBe(false);
  });
});
