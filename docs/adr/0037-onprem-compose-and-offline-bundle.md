# 0037. 사내 설치는 compose 하나와 오프라인 번들로 한다

- 상태: 채택
- 날짜: 2026-12-09
- 관련: FR-62, #197

## 배경
사내 서버에서는 docmill MCP 서버, PostgreSQL+pgvector(FR-58), 로컬 LLM(FR-60)을 함께 띄워야 하고,
인터넷이 막힌 서버도 있다.

## 결정
- `deploy/onprem/compose.yaml`에 `docmill`·`postgres`(pgvector)·`ollama`·`ollama-pull`(모델 최초 다운로드)을 둔다.
  `internal: true` 네트워크에 모두 붙이고, 호스트 포트와 모델 다운로드용으로만 `public`을 함께 쓴다.
  `DOCMILL_HTTP_TOKEN`은 `:?`로 필수다. 모델 다운로드는 `DOCMILL_EMBEDDER`·`DOCMILL_LLM`이 `ollama:`일 때만 한다.
- 이미지는 `docmill bundle export`가 `docker save`로, 모델은 Ollama 레지스트리의 매니페스트·블롭을 직접 받아 Ollama 저장소 구조로 묶는다.
  다이제스트는 레지스트리 API에서 구하고 `bundle.json`에 파일별 sha256과 함께 적는다. `import`는 해시를 확인한 뒤 `docker load`와 복사를 한다.
- docmill 이미지는 `psycopg`가 필요해 `uv sync --extra postgres`로 빌드하고 `PATH`에 venv를 넣는다.

## 검토한 대안
| 대안 | 장점 | 단점 | 버린 이유 |
| --- | --- | --- | --- |
| 다이제스트를 코드에 고정 | 오프라인 dry-run | 태그 갱신 때마다 손으로 고쳐야 하고 틀리면 검증이 무의미 | 레지스트리에서 구하는 쪽이 항상 실제 값이다 |
| 모델을 `ollama pull`로 받아 볼륨째 묶기 | 구현이 짧음 | 호스트에 Ollama 필요, 다이제스트 검증 불가 | 레지스트리 API로 받으면 의존 없이 해시를 확인할 수 있다 |
