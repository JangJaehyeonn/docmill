import { createHash, randomUUID } from "node:crypto";
import { promises as fs } from "node:fs";
import { createHmac, timingSafeEqual } from "node:crypto";
import path from "node:path";

export interface OnlyofficeOptions {
  /** 문서 서버 주소 (없으면 연결 안내만 보여준다). */
  url: string;
  /** 문서 서버가 studio 서버에 접근할 때 쓰는 호스트. */
  publicHost: string;
}

const DOC_TYPES: Record<string, "cell" | "slide" | "word"> = {
  xlsx: "cell",
  pptx: "slide",
  docx: "word",
};

/** ONLYOFFICE 편집기로 여는 확장자인지. */
export function isOnlyofficeFile(rel: string): boolean {
  return path.extname(rel).slice(1).toLowerCase() in DOC_TYPES;
}

/** 주소 끝의 슬래시를 없앤다. 빈 값이면 null. */
export function normalizeUrl(raw: string | undefined): string | null {
  const value = (raw ?? "").trim().replace(/\/+$/, "");
  return value === "" ? null : value;
}

/** 파일 상태에서 문서 키를 만든다 (파일이 바뀌면 키도 바뀐다). 영숫자만 쓴다. */
export function documentKey(rel: string, mtimeMs: number, size: number): string {
  return createHash("sha1").update(`${rel}\n${mtimeMs}\n${size}`).digest("hex");
}

export interface EditorConfig {
  documentType: "cell" | "slide" | "word";
  document: { fileType: string; key: string; title: string; url: string };
  editorConfig: {
    callbackUrl: string;
    lang: string;
    mode: "edit";
    user: { id: string; name: string };
    customization: { forcesave: boolean };
  };
}

/**
 * 문서 서버 전용 주소(/onlyoffice/*)에 붙이는 서명. 서버 프로세스마다 새로 만든 비밀값으로
 * 파일 경로에 서명하므로, 편집기 설정을 받은 쪽(루프백의 앱 화면)만 올바른 주소를 안다.
 */
export function signPath(secret: string, rel: string): string {
  return createHmac("sha256", secret).update(rel).digest("hex");
}

/** 서명이 맞는지 고정 시간 비교로 확인한다. */
export function verifyPathSig(secret: string, rel: string, sig: string | null): boolean {
  if (!sig) return false;
  const expected = Buffer.from(signPath(secret, rel), "hex");
  const given = Buffer.from(sig, "hex");
  return given.length === expected.length && timingSafeEqual(given, expected);
}

/** 편집기에 넘길 설정을 만든다. `origin` 은 문서 서버가 접근할 studio 서버 주소. */
export function buildEditorConfig(
  rel: string,
  key: string,
  origin: string,
  sig = "",
): EditorConfig {
  const ext = path.extname(rel).slice(1).toLowerCase();
  const documentType = DOC_TYPES[ext];
  if (!documentType) throw new Error("ONLYOFFICE 로 열 수 없는 형식입니다.");
  const q = `path=${encodeURIComponent(rel)}${sig ? `&sig=${sig}` : ""}`;
  return {
    documentType,
    document: {
      fileType: ext,
      key,
      title: path.posix.basename(rel),
      url: `${origin}/onlyoffice/file?${q}`,
    },
    editorConfig: {
      callbackUrl: `${origin}/onlyoffice/callback?${q}`,
      lang: "ko",
      mode: "edit",
      // 혼자 쓰는 로컬 앱이라 고정 사용자로 연다 (없으면 문서 서버가 열 때마다 이름을 묻는다).
      user: { id: "docmill-local", name: "나" },
      // 편집기 안의 저장(Ctrl+S)도 강제 저장 콜백으로 원본에 반영한다.
      customization: { forcesave: true },
    },
  };
}

/** 저장 콜백 상태 중 파일을 받아야 하는 것: 2 = 저장 준비, 6 = 강제 저장. */
export function shouldSave(status: unknown): boolean {
  return status === 2 || status === 6;
}

/**
 * 문서 서버가 알려준 내려받기 주소를 설정된 문서 서버 주소 기준으로 바꾼다.
 * (문서 서버가 내부 호스트 이름을 돌려주는 경우를 대비한다.)
 */
export function rebaseDownloadUrl(downloadUrl: string, serverUrl: string): string {
  const src = new URL(downloadUrl);
  const base = new URL(serverUrl);
  if (src.host === base.host) return downloadUrl;
  return `${base.origin}${src.pathname}${src.search}`;
}

/** 내려받은 내용을 임시 파일에 쓴 뒤 이름을 바꿔 원본을 갱신한다. */
export async function replaceFile(target: string, data: Buffer): Promise<void> {
  const mode = await fs.stat(target).then(
    (s) => s.mode & 0o777,
    () => undefined,
  );
  const tmp = path.join(
    path.dirname(target),
    `.${path.basename(target)}.${randomUUID()}.docmill-tmp`,
  );
  try {
    // 기존 파일이 있으면 0600 으로 만든 뒤 원래 권한을 입히고, 새 파일이면 umask 기본 권한을 쓴다.
    await fs.writeFile(tmp, data, mode === undefined ? {} : { mode: 0o600 });
    if (mode !== undefined) await fs.chmod(tmp, mode);
    await fs.rename(tmp, target);
  } catch (err) {
    await fs.rm(tmp, { force: true });
    throw err;
  }
}
