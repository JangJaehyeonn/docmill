/** 메모(.md·.txt) 파일인지 확인한다. */
export function isMemoPath(path: string): boolean {
  return /\.(md|txt)$/i.test(path);
}

/** 입력이 멈춘 뒤 자동 저장까지 기다리는 시간(밀리초). */
export const MEMO_AUTOSAVE_MS = 1000;
