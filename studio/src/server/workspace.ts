import { promises as fs } from "node:fs";
import path from "node:path";

/** 그림판 탭으로 여는 그림 파일 확장자 (FR-67). */
export const DRAWING_EXTENSIONS = [".png"];

/** 열 수 있는 문서 확장자. */
export const DOC_EXTENSIONS = [".xlsx", ".pptx", ".docx", ".hwp", ".hwpx", ".md", ".txt", ...DRAWING_EXTENSIONS];

/** 메모 탭으로 여는 글자 파일 확장자. */
export const MEMO_EXTENSIONS = [".md", ".txt"];

export class WorkspaceError extends Error {}

function isInside(root: string, target: string): boolean {
  const rel = path.relative(root, target);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

/**
 * 요청 경로를 작업 폴더 기준 상대 경로(/ 구분)로 바꾼다.
 * 작업 폴더 밖이거나 열 수 없는 파일이면 한국어 사유와 함께 WorkspaceError 를 던진다.
 */
export async function resolveInWorkspace(workspace: string, requested: string): Promise<string> {
  const root = await fs.realpath(workspace);
  const candidate = path.resolve(root, requested);
  if (!isInside(root, candidate)) {
    throw new WorkspaceError("작업 폴더 밖의 경로는 열 수 없습니다.");
  }
  let real: string;
  try {
    real = await fs.realpath(candidate);
  } catch {
    throw new WorkspaceError("작업 폴더에 그런 파일이 없습니다.");
  }
  if (!isInside(root, real)) {
    throw new WorkspaceError("작업 폴더 밖의 경로는 열 수 없습니다.");
  }
  if (!(await fs.stat(real)).isFile()) {
    throw new WorkspaceError("파일이 아니라 폴더입니다. 작업 폴더 안의 문서 파일을 고르세요.");
  }
  if (!DOC_EXTENSIONS.includes(path.extname(real).toLowerCase())) {
    throw new WorkspaceError("지원하지 않는 파일 형식입니다 (xlsx, pptx, docx, hwp, hwpx, md, txt, png).");
  }
  return path.relative(root, real).split(path.sep).join("/");
}

/** 내려가기 직전에 다시 확인한다: 심볼릭 링크가 아니고 실제 경로가 작업 폴더 안인 디렉터리만 true. */
async function isSafeDir(root: string, dir: string): Promise<boolean> {
  try {
    const info = await fs.lstat(dir);
    if (info.isSymbolicLink() || !info.isDirectory()) return false;
    return isInside(root, await fs.realpath(dir));
  } catch {
    return false;
  }
}

/** 작업 폴더 안의 문서 파일을 이름순(코드 포인트 순)으로 나열한다. */
export async function listFiles(workspace: string): Promise<string[]> {
  const root = await fs.realpath(workspace);
  const found: string[] = [];
  async function walk(dir: string): Promise<void> {
    for (const entry of await fs.readdir(dir, { withFileTypes: true })) {
      if (entry.name.startsWith(".") || entry.name === "node_modules") continue;
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        if (await isSafeDir(root, full)) await walk(full);
      }
      else if (entry.isFile() && DOC_EXTENSIONS.includes(path.extname(entry.name).toLowerCase())) {
        found.push(path.relative(root, full).split(path.sep).join("/"));
      }
    }
  }
  await walk(root);
  return found.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
}

/**
 * 새 메모 이름으로 작업 폴더 안에 빈 `<이름>.md` 파일을 만든다. 만든 상대 경로를 돌려준다.
 * 이름에 경로 구분자가 있거나 이미 있는 파일이면 한국어 사유와 함께 WorkspaceError 를 던진다.
 */
export async function createMemo(workspace: string, rawName: string): Promise<string> {
  const name = checkNewName(rawName, "메모");
  const file = /\.(md|txt)$/i.test(name) ? name : `${name}.md`;
  return createNewFile(workspace, file, "", "메모");
}

/** 새로 만들 파일 이름을 확인한다: 비어 있거나 경로 구분자·숨김 이름이면 WorkspaceError. */
export function checkNewName(rawName: string, what: string): string {
  const name = rawName.trim();
  if (name === "") throw new WorkspaceError(`${what} 이름을 입력하세요.`);
  if (/[\\/\0]/.test(name) || name === "." || name === ".." || name.startsWith(".")) {
    throw new WorkspaceError("작업 폴더 밖이거나 쓸 수 없는 이름입니다. 폴더 구분 없이 이름만 적어 주세요.");
  }
  return name;
}

/** 작업 폴더 맨 위에 새 파일을 만든다 (이미 있으면 덮지 않고 WorkspaceError). 상대 경로를 돌려준다. */
export async function createNewFile(
  workspace: string,
  file: string,
  data: string | Buffer,
  what: string,
): Promise<string> {
  const root = await fs.realpath(workspace);
  const target = path.join(root, file);
  if (!isInside(root, target)) throw new WorkspaceError("작업 폴더 밖의 경로는 열 수 없습니다.");
  try {
    await fs.writeFile(target, data, { flag: "wx" });
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code === "EEXIST") {
      throw new WorkspaceError("같은 이름의 파일이 이미 있습니다.");
    }
    throw new WorkspaceError(`${what} 파일을 만들지 못했습니다. 이름을 바꿔 보세요.`);
  }
  return file;
}

/** 요청 경로가 메모(.md·.txt)인지 확인하고 실제 절대 경로를 돌려준다. */
export async function resolveMemo(workspace: string, requested: string): Promise<string> {
  const rel = await resolveInWorkspace(workspace, requested);
  if (!MEMO_EXTENSIONS.includes(path.extname(rel).toLowerCase())) {
    throw new WorkspaceError("메모 파일(.md, .txt)이 아닙니다.");
  }
  return path.join(await fs.realpath(workspace), ...rel.split("/"));
}
