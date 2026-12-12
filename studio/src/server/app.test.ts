import { createHash } from "node:crypto";
import { mkdtempSync, mkdirSync, readFileSync, realpathSync, rmSync, utimesSync, writeFileSync } from "node:fs";
import type { AddressInfo } from "node:net";
import http from "node:http";
import net from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { format } from "node:util";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, isLoopback, writeExistingMemo } from "./app";

let lastWorkspace = "";

function makeApp(
  extra: { onlyofficeUrl?: string; saveWaitMs?: number; forceSaveRetryOneSec?: number } = {},
): ReturnType<typeof createApp> {
  const base = mkdtempSync(path.join(tmpdir(), "studio-app-"));
  const workspace = path.join(base, "ws");
  lastWorkspace = workspace;
  const clientDir = path.join(base, "client");
  mkdirSync(workspace);
  mkdirSync(clientDir);
  writeFileSync(path.join(workspace, "a.xlsx"), "x");
  writeFileSync(path.join(clientDir, "index.html"), "<html></html>");
  return createApp({ workspace, clientDir, recentFile: path.join(base, "recent.json"),
    ...extra,
  });
}

function listen(server: ReturnType<typeof createApp>): Promise<number> {
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => resolve((server.address() as AddressInfo).port));
  });
}

/** 클라이언트 라이브러리를 거치지 않고 요청 줄을 그대로 보내 상태 코드를 받는다. */
function rawStatus(port: number, target: string): Promise<number> {
  return new Promise((resolve, reject) => {
    const socket = net.connect(port, "127.0.0.1", () => {
      socket.write(`GET ${target} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n`);
    });
    let data = "";
    socket.on("data", (chunk: Buffer) => (data += chunk.toString("utf-8")));
    socket.on("end", () => resolve(Number(/^HTTP\/1\.1 (\d{3})/.exec(data)?.[1])));
    socket.on("error", reject);
  });
}

describe("createApp", () => {
  let server: ReturnType<typeof createApp> | null = null;
  afterEach(() => {
    server?.close();
    server = null;
  });

  it.skipIf(process.platform === "win32")(
    "끊긴 삽입 저널이 남은 pptx는 열기 전에 정리하고, 정리에 실패하면 열지 않는다",
    async () => {
      server = makeApp({ onlyofficeUrl: "http://localhost" });
      const port = await listen(server);
      const doc = path.join(lastWorkspace, "deck.pptx");
      writeFileSync(doc, "p");
      const bin = mkdtempSync(path.join(tmpdir(), "fake-docmill-"));
      const log = path.join(bin, "calls.txt");
      writeFileSync(
        path.join(bin, "docmill"),
        `#!/bin/sh\necho "$1" >> "${log}"\n[ "$FAKE_RECOVER" = fail ] && exit 1\necho '{"recovered": true, "state": "rolled_back"}'\n`,
        { mode: 0o755 },
      );
      const real = realpathSync(doc);
      const digest = createHash("sha256").update(real, "utf8").digest("hex").slice(0, 24);
      const journal = path.join(tmpdir(), `docmill-insert-${digest}`);
      const oldPath = process.env.PATH;
      process.env.PATH = `${bin}${path.delimiter}${oldPath ?? ""}`;
      mkdirSync(journal, { recursive: true });
      try {
        const url = `http://127.0.0.1:${port}/api/editor-config?path=deck.pptx`;
        process.env.FAKE_RECOVER = "fail";
        expect((await fetch(url)).status).toBe(409);
        delete process.env.FAKE_RECOVER;
        expect((await fetch(url)).status).toBe(200);
        expect(readFileSync(log, "utf-8").trim().split("\n")).toEqual(["recover-insert", "recover-insert"]);
      } finally {
        process.env.PATH = oldPath;
        delete process.env.FAKE_RECOVER;
        rmSync(journal, { recursive: true, force: true });
      }
    },
  );

  it.skipIf(process.platform === "win32")(
    "내보내기 확인은 내용 기준이라 같은 내용으로 다시 저장해도 다시 묻지 않고, 내용이 바뀌면 다시 점검한다",
    async () => {
      server = makeApp();
      const port = await listen(server);
      const doc = path.join(lastWorkspace, "memo.docx");
      writeFileSync(doc, "v1");
      const bin = mkdtempSync(path.join(tmpdir(), "fake-docmill-"));
      const log = path.join(bin, "calls.txt");
      writeFileSync(
        path.join(bin, "docmill"),
        [
          "#!/bin/sh",
          `echo "$1" >> "${log}"`,
          'if [ "$1" = preflight ]; then echo \'{"checks": [{"name": "개인정보", "status": "실패", "locations": [1]}]}\'; exit 0; fi',
          'if [ "$1" = export-doc ]; then echo \'{"path": "내보내기/memo.docx"}\'; exit 0; fi',
          "exit 1",
          "",
        ].join("\n"),
        { mode: 0o755 },
      );
      const oldPath = process.env.PATH;
      process.env.PATH = `${bin}${path.delimiter}${oldPath ?? ""}`;
      const post = async (extra: Record<string, unknown>) => {
        const r = await fetch(`http://127.0.0.1:${port}/api/export`, {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ path: "memo.docx", kind: "folder", ...extra }),
        });
        return (await r.json()) as { needsConfirm?: boolean; checked?: string; path?: string };
      };
      try {
        const first = await post({});
        expect(first.needsConfirm).toBe(true);
        // 확인 직전 같은 내용으로 다시 저장된 경우 (수정 시각만 바뀜)
        writeFileSync(doc, "v1");
        utimesSync(doc, new Date(2031, 0, 1), new Date(2031, 0, 1));
        const done = await post({ confirmed: true, checked: first.checked });
        expect(done.path).toBe("내보내기/memo.docx");
        expect(readFileSync(log, "utf-8").trim().split("\n")).toEqual(["preflight", "export-doc"]);
        // 확인 뒤 내용이 바뀌면 다시 점검하고 확인을 다시 받는다
        const again = await post({});
        writeFileSync(doc, "v2");
        const changed = await post({ confirmed: true, checked: again.checked });
        expect(changed.needsConfirm).toBe(true);
        expect(changed.checked).not.toBe(again.checked);
      } finally {
        process.env.PATH = oldPath;
      }
    },
  );

  it("주소를 해석할 수 없는 요청에는 400을 돌려주고 서버는 계속 동작한다", async () => {
    server = makeApp();
    const port = await listen(server);
    expect(await rawStatus(port, "//")).toBe(400);
    expect(await rawStatus(port, "/api/files")).toBe(200);
  });

  it("변경 없이 닫힌 세션(status 4)은 키를 폐기해 다음 열기에 새 키를 준다", async () => {
    server = makeApp({ onlyofficeUrl: "http://localhost" });
    const port = await listen(server);
    const base = `http://127.0.0.1:${port}`;
    const getKey = async (): Promise<string> => {
      const r = await fetch(`${base}/api/editor-config?path=a.xlsx`);
      return ((await r.json()) as { config: { document: { key: string } } }).config.document.key;
    };
    const first = await getKey();
    expect(await getKey()).toBe(first);
    const r = await fetch(`${base}/api/editor-config?path=a.xlsx`);
    const cfg = (await r.json()) as { config: { editorConfig: { callbackUrl: string } } };
    const cbPath = new URL(cfg.config.editorConfig.callbackUrl).search;
    const cb = await fetch(`${base}/onlyoffice/callback${cbPath}`, {
      method: "POST",
      body: JSON.stringify({ status: 4, key: first }),
    });
    expect(cb.status).toBe(200);
    // 외부 도구가 원본을 바꾼 상황.
    const target = path.join(lastWorkspace, "a.xlsx");
    writeFileSync(target, "changed-content");
    utimesSync(target, new Date(2030, 0, 1), new Date(2030, 0, 1));
    expect(await getKey()).not.toBe(first);
  });

  it("문서 서버 주소(/onlyoffice/*)는 편집기 설정에 담긴 서명이 있어야 쓸 수 있다", async () => {
    server = makeApp({ onlyofficeUrl: "http://localhost" });
    const port = await listen(server);
    const base = `http://127.0.0.1:${port}`;
    const r = await fetch(`${base}/api/editor-config?path=a.xlsx`);
    const cfg = (await r.json()) as {
      config: { document: { url: string; key: string }; editorConfig: { callbackUrl: string } };
    };
    const fileQuery = new URL(cfg.config.document.url).search;
    expect(fileQuery).toContain("sig=");
    expect((await fetch(`${base}/onlyoffice/file${fileQuery}`)).status).toBe(200);
    expect((await fetch(`${base}/onlyoffice/file?path=a.xlsx`)).status).toBe(403);
    expect((await fetch(`${base}/onlyoffice/file?path=a.xlsx&sig=00`)).status).toBe(403);
    const forged = await fetch(`${base}/onlyoffice/callback?path=a.xlsx`, {
      method: "POST",
      body: JSON.stringify({ status: 6, key: cfg.config.document.key, url: "http://localhost/x" }),
    });
    expect(forged.status).toBe(403);
  });

  it.each([
    [1, 200, true],
    [3, 502, undefined],
  ])("강제 저장 결과 error %i에 %i를 돌려준다", async (code, status, unchanged) => {
    // 가짜 문서 서버: CommandService가 정해진 error 코드를 돌려준다.
    const fake = http.createServer((_req, res) => {
      res.setHeader("content-type", "application/json");
      res.end(JSON.stringify({ error: code }));
    });
    const fakePort = await new Promise<number>((resolve) =>
      fake.listen(0, "127.0.0.1", () => resolve((fake.address() as AddressInfo).port)),
    );
    try {
      server = makeApp({ onlyofficeUrl: `http://127.0.0.1:${fakePort}`, forceSaveRetryOneSec: 1 });
      const port = await listen(server);
      const base = `http://127.0.0.1:${port}`;
      await fetch(`${base}/api/editor-config?path=a.xlsx`);
      const r = await fetch(`${base}/api/save?path=a.xlsx`, { method: "POST" });
      expect(r.status).toBe(status);
      if (status === 200) expect(await r.json()).toEqual({ ok: true, unchanged });
    } finally {
      fake.close();
    }
  });

  it("편집이 없었다고 알린 저장은 error 4(변경 없음)를 오래 기다리지 않는다", async () => {
    let calls = 0;
    const fake = http.createServer((_req, res) => {
      calls += 1;
      res.setHeader("content-type", "application/json");
      res.end(JSON.stringify({ error: 4 }));
    });
    const fakePort = await new Promise<number>((resolve) =>
      fake.listen(0, "127.0.0.1", () => resolve((fake.address() as AddressInfo).port)),
    );
    try {
      server = makeApp({ onlyofficeUrl: `http://127.0.0.1:${fakePort}` });
      const port = await listen(server);
      const base = `http://127.0.0.1:${port}`;
      await fetch(`${base}/api/editor-config?path=a.xlsx`);
      const started = Date.now();
      const r = await fetch(`${base}/api/save?path=a.xlsx&edited=0`, { method: "POST" });
      expect(r.status).toBe(200);
      expect(await r.json()).toEqual({ ok: true, unchanged: true });
      expect(calls).toBe(3); // 첫 요청 + 다시 확인 2번
      expect(Date.now() - started).toBeLessThan(5000);
    } finally {
      fake.close();
    }
  });

  /** 가짜 문서 서버: 강제 저장을 받으면 error 0을 돌려주고, mode에 따라 저장 콜백을 보낸다. */
  async function fakeDocServer(
    mode: "callback" | "silent" | "bad-download" | "late-session" | "stale-callback",
    callbackUrl: () => string,
    key: () => string,
  ): Promise<{ url: string; close: () => void }> {
    let port = 0;
    let calls = 0;
    const fake = http.createServer((req, res) => {
      if (req.url?.startsWith("/coauthoring/CommandService.ashx")) {
        let raw = "";
        req.on("data", (c: Buffer) => (raw += c.toString()));
        req.on("end", () => {
          const { userdata } = JSON.parse(raw) as { userdata?: string };
          res.setHeader("content-type", "application/json");
          // late-session: 방금 한 편집이 아직 문서 서버에 안 닿아 처음엔 error 1(세션 없음)을 돌려준다.
          if (mode === "late-session" && calls++ === 0) return void res.end(JSON.stringify({ error: 1 }));
          res.end(JSON.stringify({ error: 0 }));
          if (mode === "silent") return;
          // 실제 문서 서버처럼 접수 응답 뒤 조금 있다가 그 요청의 userdata를 담아 콜백을 보낸다.
          // stale-callback: 앞선 다른 저장의 콜백만 온다 (이 요청을 끝내면 안 된다).
          setTimeout(() => {
            const file = mode === "bad-download" ? "/missing.xlsx" : "/saved.xlsx";
            void fetch(callbackUrl(), {
              method: "POST",
              body: JSON.stringify({
                status: 6,
                key: key(),
                url: `http://127.0.0.1:${port}${file}`,
                userdata: mode === "stale-callback" ? "earlier-request" : userdata,
              }),
            });
          }, 200);
        });
        return;
      }
      if (req.url === "/saved.xlsx") return void res.end("saved-content");
      res.statusCode = 404;
      res.end();
    });
    port = await new Promise<number>((resolve) =>
      fake.listen(0, "127.0.0.1", () => resolve((fake.address() as AddressInfo).port)),
    );
    return { url: `http://127.0.0.1:${port}`, close: () => fake.close() };
  }

  it.each([
    ["callback", 200],
    ["late-session", 200],
    ["silent", 504],
    ["stale-callback", 504],
    ["bad-download", 502],
  ] as const)("강제 저장 접수 뒤 콜백 결과(%s)를 기다려 %i를 돌려준다", async (mode, status) => {
    let cfg: { document: { key: string }; editorConfig: { callbackUrl: string } } | undefined;
    let base = "";
    const fake = await fakeDocServer(
      mode,
      () => `${base}/onlyoffice/callback${new URL(cfg?.editorConfig.callbackUrl ?? "http://x").search}`,
      () => cfg?.document.key ?? "",
    );
    try {
      server = makeApp({ onlyofficeUrl: fake.url, saveWaitMs: 2000, forceSaveRetryOneSec: 3 });
      const port = await listen(server);
      base = `http://127.0.0.1:${port}`;
      const r0 = await fetch(`${base}/api/editor-config?path=a.xlsx`);
      cfg = ((await r0.json()) as { config: typeof cfg }).config;
      const r = await fetch(`${base}/api/save?path=a.xlsx`, { method: "POST" });
      expect(r.status).toBe(status);
      if (status === 200) {
        expect(await r.json()).toEqual({ ok: true, unchanged: false });
        // 응답을 받은 시점에 이미 파일이 바뀌어 있어야 한다 (저장 직후 점검이 최신 내용을 읽도록).
        expect(readFileSync(path.join(lastWorkspace, "a.xlsx"), "utf8")).toBe("saved-content");
      }
    } finally {
      fake.close();
    }
  });

  it("저장 콜백 처리 결과를 진단 로그로 남긴다 (받은 크기·지문·요청 일치, 세션 키 불일치)", async () => {
    let cfg: { document: { key: string }; editorConfig: { callbackUrl: string } } | undefined;
    let base = "";
    const fake = await fakeDocServer(
      "callback",
      () => `${base}/onlyoffice/callback${new URL(cfg?.editorConfig.callbackUrl ?? "http://x").search}`,
      () => cfg?.document.key ?? "",
    );
    const logs: string[] = [];
    const spy = vi.spyOn(console, "error").mockImplementation((...args: unknown[]) => {
      logs.push(format(...args));
    });
    try {
      server = makeApp({ onlyofficeUrl: fake.url, saveWaitMs: 2000 });
      const port = await listen(server);
      base = `http://127.0.0.1:${port}`;
      cfg = ((await (await fetch(`${base}/api/editor-config?path=a.xlsx`)).json()) as { config: typeof cfg }).config;
      expect((await fetch(`${base}/api/save?path=a.xlsx`, { method: "POST" })).status).toBe(200);
      const sha = createHash("sha256").update("saved-content").digest("hex").slice(0, 12);
      expect(logs.some((l) => l.includes("저장 콜백 내려받음") && l.includes(`sha256=${sha}`) && l.includes("요청 일치=예"))).toBe(true);
      expect(logs.some((l) => l.includes("a.xlsx 13바이트"))).toBe(true);
      // 다른 세션 키로 온 콜백은 403과 함께 거부 로그를 남긴다.
      const search = new URL(cfg?.editorConfig.callbackUrl ?? "http://x").search;
      const bad = await fetch(`${base}/onlyoffice/callback${search}`, {
        method: "POST",
        body: JSON.stringify({ status: 6, key: "other-key", url: `${fake.url}/saved.xlsx` }),
      });
      expect(bad.status).toBe(403);
      expect(logs.some((l) => l.includes("저장 콜백 거부"))).toBe(true);
    } finally {
      spy.mockRestore();
      fake.close();
    }
  });

  it("설정 저장은 JSON 객체만 받고, 깨진 본문으로 기존 설정을 지우지 않는다", async () => {
    server = makeApp();
    const port = await listen(server);
    const url = `http://127.0.0.1:${port}/api/settings`;
    const put = (body: string): Promise<Response> =>
      fetch(url, { method: "PUT", headers: { "content-type": "application/json" }, body });
    expect((await put(JSON.stringify({ department: "영업팀" }))).status).toBe(200);
    for (const bad of ['{"department":', "null", "[]", '"x"']) {
      expect((await put(bad)).status).toBe(400);
    }
    expect(((await (await fetch(url)).json()) as { department: string }).department).toBe("영업팀");
    expect((await put("{}")).status).toBe(200);
    expect(((await (await fetch(url)).json()) as { department: string }).department).toBe("");
  });

  it("메모 생성·저장은 JSON 객체 본문만 받고 아니면 400을 돌려준다", async () => {
    server = makeApp();
    const port = await listen(server);
    const post = (body: string): Promise<Response> =>
      fetch(`http://127.0.0.1:${port}/api/memo/new`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body,
      });
    for (const bad of ["null", "[]", '"x"', "{"]) expect((await post(bad)).status).toBe(400);
    expect((await post(JSON.stringify({ name: "회의" }))).status).toBe(200);
    const put = (body: string): Promise<Response> =>
      fetch(`http://127.0.0.1:${port}/api/memo?path=${encodeURIComponent("회의.md")}`, {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body,
      });
    for (const bad of ["null", "[]", "{"]) expect((await put(bad)).status).toBe(400);
    expect((await put(JSON.stringify({ text: "안녕" }))).status).toBe(200);
    expect(readFileSync(path.join(lastWorkspace, "회의.md"), "utf-8")).toBe("안녕");
  });

  it("최근 기록에 실패해도 만든 메모의 경로를 돌려준다", async () => {
    server = makeApp();
    const port = await listen(server);
    // 최근 기록 파일 자리에 폴더를 두어 기록이 실패하게 한다.
    mkdirSync(path.join(path.dirname(lastWorkspace), "recent.json"));
    const spy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    try {
      const res = await fetch(`http://127.0.0.1:${port}/api/memo/new`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ name: "기록" }),
      });
      expect(res.status).toBe(200);
      expect(await res.json()).toEqual({ path: "기록.md", name: "기록.md" });
    } finally {
      spy.mockRestore();
    }
  });

  it("지워진 메모는 저장으로 되살리지 않는다", async () => {
    const dir = mkdtempSync(path.join(tmpdir(), "studio-memo-"));
    const target = path.join(dir, "gone.md");
    expect(await writeExistingMemo(target, Buffer.from("x"))).toBe(false);
    expect(() => readFileSync(target)).toThrow();
    writeFileSync(target, "a");
    expect(await writeExistingMemo(target, Buffer.from("b"))).toBe(true);
    expect(readFileSync(target, "utf-8")).toBe("b");
  });

  it("편집기가 열리지 않은 파일의 저장 요청은 409를 돌려준다", async () => {
    server = makeApp({ onlyofficeUrl: "http://127.0.0.1:1" });
    const port = await listen(server);
    const r = await fetch(`http://127.0.0.1:${port}/api/save?path=never-opened.xlsx`, { method: "POST" });
    expect(r.status).toBe(409);
  });

  it("루프백 주소만 앱 화면과 API를 쓸 수 있다", () => {
    expect(["127.0.0.1", "::1", "::ffff:127.0.0.1"].every(isLoopback)).toBe(true);
    expect(["172.17.0.2", "192.168.0.5", undefined].some(isLoopback)).toBe(false);
  });
});
