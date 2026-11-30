import { execFile } from "node:child_process";
import { promises as fs } from "node:fs";
import path from "node:path";
import { linkedFiles, resolveSource } from "./links.js";

/** `docmill trash`·`docmill restore` 결과: 원래 경로와 휴지통 경로 (작업 폴더 기준, / 구분). */
export interface TrashResult {
  path?: string;
  trash?: string;
  error?: string;
}

const PROV_SUFFIX = ".provenance.json";

/** `docmill trash`·`restore` 가 출력한 JSON 을 결과로 바꾼다. */
export function parseTrash(stdout: string): TrashResult {
  try {
    const data = JSON.parse(stdout) as Record<string, unknown>;
    if (typeof data.path === "string" && typeof data.trash === "string") {
      return { path: data.path, trash: data.trash };
    }
  } catch {
    // 아래 오류로 처리한다.
  }
  return { error: "결과를 읽지 못했어요." };
}

/** docmill CLI(`trash` 또는 `restore`)를 불러 파일을 옮긴다. 실패하면 error 문구를 돌려준다. */
export function runTrash(
  command: "trash" | "restore",
  target: string,
  cwd: string,
  timeoutMs = 60_000,
): Promise<TrashResult> {
  return new Promise((resolve) => {
    execFile(
      "docmill",
      [command, target, "--workspace", cwd],
      { cwd, timeout: timeoutMs, encoding: "utf-8", env: { ...process.env, PYTHONIOENCODING: "utf-8" } },
      (err, stdout, stderr) => {
        if (err) {
          const why = String(stderr ?? "").trim().replace(/^실패:\s*/, "");
          resolve({ error: why || (command === "trash" ? "파일을 삭제하지 못했어요." : "되돌리지 못했어요.") });
        } else resolve(parseTrash(stdout));
      },
    );
  });
}

async function provenanceFiles(root: string): Promise<string[]> {
  const found: string[] = [];
  async function walk(dir: string): Promise<void> {
    for (const entry of await fs.readdir(dir, { withFileTypes: true })) {
      if (entry.name.startsWith(".") || entry.name === "node_modules") continue;
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) await walk(full);
      else if (entry.isFile() && entry.name.endsWith(PROV_SUFFIX)) found.push(full);
    }
  }
  await walk(root);
  return found.sort();
}

/** 이 파일(작업 폴더 기준 상대 경로)을 출처로 쓰는 문서(출처 파일이 있는 문서)의 수. */
export async function countLinkedDocs(root: string, rel: string): Promise<number> {
  const target = await fs.realpath(path.join(root, ...rel.split("/")));
  let count = 0;
  for (const prov of await provenanceFiles(root)) {
    const docAbs = prov.slice(0, -PROV_SUFFIX.length);
    try {
      if (!(await fs.lstat(docAbs)).isFile()) continue;
    } catch {
      continue; // 문서가 없거나 휴지통으로 옮겨졌으면 세지 않는다.
    }
    let files: string[];
    try {
      files = linkedFiles(await fs.readFile(prov, "utf-8"));
    } catch {
      continue;
    }
    for (const file of files) {
      const source = await resolveSource(root, docAbs, file);
      if (source === null) continue;
      let real: string;
      try {
        real = await fs.realpath(source);
      } catch {
        continue;
      }
      if (real === target) {
        count += 1;
        break;
      }
    }
  }
  return count;
}
