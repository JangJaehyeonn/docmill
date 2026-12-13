import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { createApp } from "./app";
import { defaultAgentCommand, escapeRulePath } from "./chat";
import {
  createDrawing,
  DrawingGenerations,
  drawingPromptLines,
  drawingTarget,
  dropAllMemoSnapshotsSync,
  dropMemoSnapshot,
  MEMO_CONFIRM_TTL_MS,
  isDrawingFile,
  isPng,
  memoPathFor,
  memoStamp,
  parseMemoDoc,
  pickDrawingMemo,
  safeOutputDir,
  type PendingMemo,
} from "./drawing";
import { listFiles, resolveInWorkspace } from "./workspace";

/** PNG 시그니처로 시작하는 작은 시험용 바이트 (내용은 n 으로 구분한다). */
function fakePng(n: number): Buffer {
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), Buffer.from([n])]);
}

function workspace(): string {
  const root = path.join(realpathSync(mkdtempSync(path.join(tmpdir(), "studio-draw-"))), "ws");
  mkdirSync(root);
  return root;
}

describe("drawing helpers", () => {
  it("PNG 시그니처로 그림 파일인지 본다", () => {
    expect(isPng(fakePng(1))).toBe(true);
    expect(isPng(Buffer.from("not png"))).toBe(false);
  });

  it("그림 이름 옆에 .memo.md 메모 경로를 만든다", () => {
    expect(memoPathFor("스케치.png")).toBe("스케치.memo.md");
    expect(memoPathFor("sub/a.PNG")).toBe("sub/a.memo.md");
    expect(isDrawingFile("sub/a.PNG")).toBe(true);
    expect(isDrawingFile("a.pptx")).toBe(false);
  });

  it("메시지에 엑셀·표 이야기가 있으면 xlsx, 아니면 PPT 를 고른다", () => {
    expect(drawingTarget("PPT로 만들어 줘")).toBe("ppt");
    expect(drawingTarget("엑셀로 옮겨 줘")).toBe("xlsx");
    expect(drawingTarget("표로 정리해 줘")).toBe("xlsx");
    expect(drawingTarget("정리해 줘")).toBe("ppt");
  });

  it("PPT·엑셀을 직접 말했으면 표 이야기보다 먼저 따른다", () => {
    expect(drawingTarget("PPT로 만들어 줘. 내용은 표로 정리해 줘")).toBe("ppt");
    expect(drawingTarget("파워포인트 슬라이드로, 표로 정리")).toBe("ppt");
    expect(drawingTarget("표로 정리해서 엑셀로 줘")).toBe("xlsx");
    expect(drawingTarget("엑셀로 만들고 나중에 PPT도")).toBe("xlsx");
    expect(drawingTarget("시트에 정리해 줘")).toBe("xlsx");
  });

  it("'표로'가 없어도 표 요청이면 xlsx, 발표·표지 이야기는 PPT 를 고른다", () => {
    expect(drawingTarget("표 만들어 줘")).toBe("xlsx");
    expect(drawingTarget("이 내용을 표에 넣어 줘")).toBe("xlsx");
    expect(drawingTarget("발표용으로 정리해 줘")).toBe("ppt");
    expect(drawingTarget("표지 넣어서 정리해 줘")).toBe("ppt");
    expect(drawingTarget("PPT 안에 표 만들어 줘")).toBe("ppt");
  });

  it("그림 세대: 모르는 경로는 허용하고, 바뀐 뒤에는 지금 세대의 저장만 허용한다", () => {
    const gens = new DrawingGenerations();
    expect(gens.current("a.png")).toBe("0");
    expect(gens.accepts("a.png", undefined)).toBe(true);
    gens.bump("a.png");
    expect(gens.accepts("a.png", "0")).toBe(false);
    expect(gens.accepts("a.png", undefined)).toBe(false);
    expect(gens.accepts("a.png", gens.current("a.png"))).toBe(true);
    expect(gens.accepts("b.png", "0")).toBe(true);
  });

  it("에이전트 안내에 그림·메모 절대 경로와 결과 종류가 들어간다", () => {
    const text = drawingPromptLines("/w/a.png", "/w/a.memo.md", "xlsx").join("\n");
    expect(text).toContain("/w/a.png");
    expect(text).toContain("/w/a.memo.md");
    expect(text).toContain("엑셀 파일은 직접 만들지 마세요");
  });

  it("기본 에이전트 명령은 메모 파일 하나에만 쓰기를 허락한다", () => {
    expect(defaultAgentCommand()).not.toContain("Edit(");
    expect(defaultAgentCommand()).toContain("mcp__docmill__*");
    if (process.platform !== "win32") {
      expect(defaultAgentCommand(["/w/it's.memo.md"])).toContain(`'Edit(//w/it'\\''s.memo.md)'`);
    }
  });

  it("권한 규칙 경로의 glob 문자를 이스케이프해 파일 이름 그대로 맞춘다", () => {
    expect(escapeRulePath("/w/보고서[초안]*?.memo.md")).toBe("/w/보고서\\[초안\\]\\*\\?.memo.md");
    expect(escapeRulePath("/w/a.memo.md")).toBe("/w/a.memo.md");
    if (process.platform !== "win32") {
      expect(defaultAgentCommand(["/w/보고서[초안].memo.md"])).toContain("'Edit(//w/보고서\\[초안\\].memo.md)'");
    }
  });

  it("그림 세션에는 docmill 문서 생성 도구(memo_to_ppt 등)를 허락하지 않는다", () => {
    const cmd = defaultAgentCommand(["/w/a.memo.md"]);
    expect(cmd).not.toContain("mcp__docmill");
    expect(cmd).not.toContain("--mcp-config");
    expect(cmd).toContain("--allowedTools");
    expect(cmd).toContain("Edit(//w/a.memo.md)");
  });

  it("그림 세션은 설정 파일의 MCP 서버를 무시하고 Bash·MCP 도구를 거부 규칙으로 막는다", () => {
    const cmd = defaultAgentCommand(["/w/a.memo.md"]);
    expect(cmd).toContain("--strict-mcp-config");
    const q = process.platform === "win32" ? '"' : "'";
    expect(cmd).toContain(`--disallowedTools ${q}Bash${q} ${q}mcp__*${q} --allowedTools`);
    // 메모 쓰기 허용은 그대로 둔다. 일반 문서 채팅은 거부 규칙 없이 기존 권한을 쓴다.
    expect(cmd).toContain("Edit(");
    expect(defaultAgentCommand()).not.toContain("--disallowedTools");
    expect(defaultAgentCommand()).not.toContain("--strict-mcp-config");
  });

  it("memo-doc 출력에서 경로나 오류를 읽는다", () => {
    expect(parseMemoDoc('{"path": "/w/결과/a.pptx", "run_id": "x"}')).toEqual({ path: "/w/결과/a.pptx" });
    expect(parseMemoDoc('{"error": "없는 숫자", "step": "verify_numbers"}')).toEqual({ error: "없는 숫자" });
    expect("error" in parseMemoDoc("oops")).toBe(true);
  });
});

describe("drawing files", () => {
  it("새 그림은 작업 폴더 안 png 로 만들어지고 목록에 보인다", async () => {
    const root = workspace();
    expect(await createDrawing(root, "선그림", fakePng(1))).toBe("선그림.png");
    expect(readFileSync(path.join(root, "선그림.png")).equals(fakePng(1))).toBe(true);
    expect(await listFiles(root)).toContain("선그림.png");
    expect(await resolveInWorkspace(root, "선그림.png")).toBe("선그림.png");
    await expect(createDrawing(root, "선그림", fakePng(2))).rejects.toThrow("이미");
    await expect(createDrawing(root, "../밖", fakePng(1))).rejects.toThrow("작업 폴더");
    await expect(createDrawing(root, "글자", Buffer.from("x"))).rejects.toThrow("PNG");
  });

  it("메모가 새로 생기거나 바뀐 경우에만 확인 카드를 만든다", async () => {
    const root = workspace();
    const store = new Map<string, PendingMemo>();
    const memo = path.join(root, "a.memo.md");
    expect(await pickDrawingMemo(store, root, "a.memo.md", null, "ppt")).toBeNull();
    writeFileSync(memo, "# 제목\n");
    const before = await memoStamp(memo);
    expect(await pickDrawingMemo(store, root, "a.memo.md", before, "ppt")).toBeNull();
    const made = await pickDrawingMemo(store, root, "a.memo.md", null, "xlsx");
    expect(made).toMatchObject({ memo: "a.memo.md", target: "xlsx", text: "# 제목\n" });
    // 확인 카드에는 적용할 메모 전체를 보낸다 (긴 메모도 자르지 않는다).
    const long = `# 긴 메모\n${"- 항목\n".repeat(2000)}`;
    writeFileSync(path.join(root, "long.memo.md"), long);
    const longCard = await pickDrawingMemo(store, root, "long.memo.md", null, "ppt");
    expect(longCard?.text).toBe(long);
    const longPending = store.get(longCard?.id ?? "");
    if (longPending) await dropMemoSnapshot(longPending);
    const pending = store.get(made?.id ?? "");
    expect(pending).toMatchObject({ memo: "a.memo.md", target: "xlsx" });
    // 확인 시점 내용의 사본을 원래 파일 이름으로 떠 둔다: 뒤에 메모가 바뀌어도 사본은 그대로다.
    expect(path.basename(pending?.snapshot ?? "")).toBe("a.memo.md");
    writeFileSync(memo, "# 바뀐 제목\n");
    expect(readFileSync(pending?.snapshot ?? "", "utf-8")).toBe("# 제목\n");
    if (pending) await dropMemoSnapshot(pending);
    expect(existsSync(pending?.snapshot ?? "")).toBe(false);
  });

  it("새 카드를 만들 때 만료된 카드의 대기 항목과 사본을 지우고 정상 카드는 둔다", async () => {
    const root = workspace();
    const store = new Map<string, PendingMemo>();
    const t0 = 1_000_000;
    writeFileSync(path.join(root, "old.memo.md"), "# 옛 카드\n");
    const old = await pickDrawingMemo(store, root, "old.memo.md", null, "ppt", t0);
    writeFileSync(path.join(root, "live.memo.md"), "# 대기 카드\n");
    const live = await pickDrawingMemo(store, root, "live.memo.md", null, "ppt", t0 + MEMO_CONFIRM_TTL_MS - 10);
    const oldSnap = store.get(old?.id ?? "")?.snapshot ?? "";
    const liveSnap = store.get(live?.id ?? "")?.snapshot ?? "";
    expect(store.get(old?.id ?? "")?.expires).toBe(t0 + MEMO_CONFIRM_TTL_MS);
    // 옛 카드가 만료된 뒤 새 카드를 만든다.
    writeFileSync(path.join(root, "new.memo.md"), "# 새 카드\n");
    const fresh = await pickDrawingMemo(store, root, "new.memo.md", null, "xlsx", t0 + MEMO_CONFIRM_TTL_MS);
    expect(store.has(old?.id ?? "")).toBe(false);
    expect(existsSync(oldSnap)).toBe(false);
    expect(store.has(live?.id ?? "")).toBe(true);
    expect(readFileSync(liveSnap, "utf-8")).toBe("# 대기 카드\n");
    expect(store.has(fresh?.id ?? "")).toBe(true);
    // 서버를 끝내면 남은 카드의 사본도 모두 지운다.
    const freshSnap = store.get(fresh?.id ?? "")?.snapshot ?? "";
    dropAllMemoSnapshotsSync(store);
    expect(store.size).toBe(0);
    expect(existsSync(liveSnap)).toBe(false);
    expect(existsSync(freshSnap)).toBe(false);
  });
});

describe.skipIf(process.platform === "win32")("output folder check", () => {
  it("작업 폴더 안 출력 폴더만 쓰고, 밖을 가리키는 링크는 거부한다", async () => {
    const root = workspace();
    expect(await safeOutputDir(root, "결과")).toBe(path.join(root, "결과"));
    const outside = realpathSync(mkdtempSync(path.join(tmpdir(), "studio-out-")));
    symlinkSync(outside, path.join(root, "밖"));
    expect(await safeOutputDir(root, "밖")).toBeNull();
    writeFileSync(path.join(root, "파일"), "x");
    expect(await safeOutputDir(root, "파일")).toBeNull();
  });
});

describe.skipIf(process.platform === "win32")("drawing API", () => {
  let server: ReturnType<typeof createApp> | null = null;
  afterEach(() => {
    server?.close();
    server = null;
  });

  function start(root: string, agentCmd?: string): Promise<number> {
    const base = path.dirname(root);
    mkdirSync(path.join(base, "client"), { recursive: true });
    writeFileSync(path.join(base, "client", "index.html"), "<html></html>");
    server = createApp({ workspace: root, clientDir: path.join(base, "client"), recentFile: path.join(base, "r.json"), agentCmd });
    const s = server;
    return new Promise((resolve) => s.listen(0, "127.0.0.1", () => resolve((s.address() as AddressInfo).port)));
  }

  it("그림을 만들고 읽고 PNG 만 저장한다", async () => {
    const root = workspace();
    const port = await start(root);
    const base = `http://127.0.0.1:${port}`;
    const create = (type: string, body: Buffer): Promise<Response> =>
      fetch(`${base}/api/drawing/new?name=${encodeURIComponent("그림")}`, {
        method: "POST",
        headers: { "content-type": type },
        body: new Uint8Array(body),
      });
    expect((await create("application/json", fakePng(1))).status).toBe(415);
    expect((await create("image/png", Buffer.from("nope"))).status).toBe(400);
    const made = await create("image/png", fakePng(1));
    expect(await made.json()).toEqual({ path: "그림.png", name: "그림.png" });
    const url = `${base}/api/drawing?path=${encodeURIComponent("그림.png")}`;
    const read = await fetch(url);
    const gen = read.headers.get("x-drawing-generation") ?? "";
    expect(Buffer.from(await read.arrayBuffer()).equals(fakePng(1))).toBe(true);
    const put = (type: string, body: Buffer): Promise<Response> =>
      fetch(url, {
        method: "PUT",
        headers: { "content-type": type, "x-drawing-generation": gen },
        body: new Uint8Array(body),
      });
    // 세대 없이 보낸 저장은 새로 만든 그림을 덮지 않는다.
    expect(
      (await fetch(url, { method: "PUT", headers: { "content-type": "image/png" }, body: new Uint8Array(fakePng(9)) }))
        .status,
    ).toBe(409);
    expect((await put("text/plain", fakePng(2))).status).toBe(415);
    expect((await put("image/png", Buffer.from("nope"))).status).toBe(400);
    expect((await put("image/png", fakePng(2))).status).toBe(200);
    expect(readFileSync(path.join(root, "그림.png")).equals(fakePng(2))).toBe(true);
    // 새 그림을 같은 경로에 다시 만들면, 그 전에 읽은 세대로 보낸 늦은 저장은 새 그림을 덮지 않는다.
    const oldGen = (await fetch(url)).headers.get("x-drawing-generation") ?? "";
    const putGen = (gen: string, body: Buffer): Promise<Response> =>
      fetch(url, {
        method: "PUT",
        headers: { "content-type": "image/png", "x-drawing-generation": gen },
        body: new Uint8Array(body),
      });
    expect((await putGen(oldGen, fakePng(3))).status).toBe(200);
    rmSync(path.join(root, "그림.png"));
    expect((await create("image/png", fakePng(4))).status).toBe(200);
    expect((await putGen(oldGen, fakePng(5))).status).toBe(409);
    expect(readFileSync(path.join(root, "그림.png")).equals(fakePng(4))).toBe(true);
    const newGen = (await fetch(url)).headers.get("x-drawing-generation") ?? "";
    expect(newGen).not.toBe(oldGen);
    expect((await putGen(newGen, fakePng(6))).status).toBe(200);
    expect(readFileSync(path.join(root, "그림.png")).equals(fakePng(6))).toBe(true);
    writeFileSync(path.join(root, "a.md"), "x");
    expect((await fetch(`${base}/api/drawing?path=a.md`)).status).toBe(400);
  });

  it("그림 탭 채팅: 에이전트가 쓴 메모를 확인 카드로 보내고, 적용하면 memo-doc 으로 문서를 만든다", async () => {
    const root = workspace();
    writeFileSync(path.join(root, "스케치.png"), fakePng(1));
    const bin = mkdtempSync(path.join(tmpdir(), "fake-docmill-"));
    const log = path.join(bin, "calls.txt");
    writeFileSync(
      path.join(bin, "docmill"),
      [
        "#!/bin/sh",
        `echo "$*" >> "${log}"`,
        'if [ "$1" = mask-doc ]; then cat > /dev/null; echo \'{"documents": [], "message": "엑셀로 옮겨 줘", "table": {}}\'; exit 0; fi',
        `if [ "$1" = memo-doc ]; then cp "$2" "${bin}/applied.md"; mkdir -p "${root}/결과"; echo x > "${root}/결과/스케치.memo.xlsx"; echo '{"path": "${root}/결과/스케치.memo.xlsx"}'; exit 0; fi`,
        "exit 1",
        "",
      ].join("\n"),
      { mode: 0o755 },
    );
    const agent = path.join(bin, "agent.sh");
    const memo = path.join(root, "스케치.memo.md");
    writeFileSync(
      agent,
      [
        "#!/bin/sh",
        `cat > "${bin}/prompt.txt"`,
        `printf '영업: 120\\n' > "${memo}"`,
        `echo '{"type":"assistant","message":{"content":[{"type":"tool_use","id":"t0","name":"Write","input":{}}]}}'`,
        `echo '{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"t0","content":"{\\"path\\": \\"${memo}\\"}"}]}}'`,
        "",
      ].join("\n"),
      { mode: 0o755 },
    );
    const oldPath = process.env.PATH;
    process.env.PATH = `${bin}${path.delimiter}${oldPath ?? ""}`;
    try {
      const port = await start(root, agent);
      const base = `http://127.0.0.1:${port}`;
      const res = await fetch(`${base}/api/chat`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ message: "엑셀로 옮겨 줘", tabs: ["스케치.png"], active: "스케치.png" }),
      });
      const events = (await res.text())
        .trim()
        .split("\n")
        .map((l) => JSON.parse(l) as Record<string, unknown>);
      const prompt = readFileSync(path.join(bin, "prompt.txt"), "utf-8");
      expect(prompt).toContain(`활성 파일: ${path.join(root, "스케치.png")}`);
      expect(prompt).toContain(memo);
      // 메모는 탭으로 열지 않는다
      const result = events.find((e) => e.type === "tool_result");
      expect(result?.paths).toEqual([]);
      const card = events.find((e) => e.type === "memo_preview");
      expect(card).toMatchObject({ memo: "스케치.memo.md", target: "xlsx", text: "영업: 120\n" });
      const decide = (action: string, id: unknown): Promise<Response> =>
        fetch(`${base}/api/drawing/${action}`, {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ id }),
        });
      // 카드를 띄운 뒤 메모가 바뀌어도 적용은 카드에 보여 준 내용으로 한다.
      writeFileSync(memo, "영업: 90\n");
      const applied = await decide("apply", card?.id);
      expect(await applied.json()).toEqual({ ok: true, path: "결과/스케치.memo.xlsx" });
      expect(readFileSync(path.join(bin, "applied.md"), "utf-8")).toBe("영업: 120\n");
      const call = readFileSync(log, "utf-8").split("\n").find((l) => l.startsWith("memo-doc ")) ?? "";
      expect(call).toMatch(/\/스케치\.memo\.md --kind xlsx --out-dir /);
      expect(call).toContain(`--out-dir ${root}/결과`);
      expect(call).not.toContain(`memo-doc ${memo} `);
      // 한 번 결정한 카드는 다시 적용할 수 없고, 이미 없어진 카드의 취소는 성공으로 닫는다
      expect((await decide("apply", card?.id)).status).toBe(404);
      expect((await decide("cancel", card?.id)).status).toBe(200);
      // 카드를 취소하면 memo-doc 을 부르지 않는다
      const again = await fetch(`${base}/api/chat`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ message: "엑셀로 옮겨 줘", tabs: ["스케치.png"], active: "스케치.png" }),
      });
      const card2 = (await again.text())
        .trim()
        .split("\n")
        .map((l) => JSON.parse(l) as Record<string, unknown>)
        .find((e) => e.type === "memo_preview");
      expect(card2).toBeTruthy();
      const calls = readFileSync(log, "utf-8").split("memo-doc").length;
      expect((await decide("cancel", card2?.id)).status).toBe(200);
      expect(readFileSync(log, "utf-8").split("memo-doc").length).toBe(calls);
    } finally {
      process.env.PATH = oldPath;
    }
  });
});
