# phase13 샘플

필요한 별도 샘플 파일은 없다. 메모(`.md`·`.txt`), 작업 폴더의 png, 가짜 에이전트는 테스트가 직접 만든다.

구현이 맞춰야 할 가정 (각 테스트 파일 상단 docstring 참고):

- FR-65: `새 메모` 버튼 → 레이블 `이름` 입력 + Enter, 메모 탭 `<textarea>` 레이블 `메모`, 버튼 `저장`.
- FR-66: 도구 `memo_to_ppt`(`memo`, `outline`, `out_dir`)·`memo_to_xlsx`(`memo`, `table`, `out_dir`).
- FR-67: `새 그림` 버튼, `<canvas>`, 버튼 `되돌리기`·`전체 지우기`·`저장`, 확인 카드 `data-role="preview-card"`.
