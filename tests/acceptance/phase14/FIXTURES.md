# phase14 샘플

필요한 별도 샘플 파일은 없다. 작업 폴더의 png, 획 파일(`<그림 이름>.strokes.json`), 가짜 에이전트는 테스트가 직접 만든다.

구현이 맞춰야 할 가정 (각 테스트 파일 상단 docstring 참고):

- FR-68: FR-67의 `새 그림`·`<canvas>`·`되돌리기`·`저장` 버튼, 미리보기 카드 `data-role="preview-card"`(제목 `그림 미리보기`, 버튼 `적용`·`취소`).
  검사 실패 문구는 `role="alert"` 요소에 보인다. 쓰기 권한은 에이전트 실행 인자(`--allowedTools`·`--settings` 등)로 전달된다.
- 이 초안은 `tests/acceptance/conftest.py`의 픽스처를 import해서 쓴다. `tests/acceptance/phase14/`로 옮기면 import 줄을 지운다.
