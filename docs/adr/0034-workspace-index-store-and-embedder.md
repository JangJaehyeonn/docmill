# 0034. 작업 폴더 색인 저장소(sqlite-vec·pgvector)와 임베더 선택

- 상태: 채택
- 날짜: 2026-12-08
- 관련: FR-58, #193

## 배경
`index_workspace`는 작업 폴더의 xlsx·pptx·docx·hwp·hwpx 본문을 청크로 나눠 임베딩과 함께 저장해야 한다.
사내 설치형(FR-62)에서도 같은 도구가 돌아야 하므로 문서 글이 밖으로 나가면 안 되고,
개인 PC(studio)에서는 별도 서버 없이 동작해야 한다. 테스트는 네트워크·모델 없이 같은 결과를 내야 한다(재현성).

## 결정
- 저장소: 기본은 `DOCMILL_HOME/index.db` SQLite에 벡터를 sqlite-vec 형식(float32 리틀 엔디언 BLOB)으로 저장하고
  sqlite-vec 확장(`sqlite-vec` 패키지)을 불러 둔다. `DOCMILL_DATABASE_URL`이 `postgres://`·`postgresql://`이면
  같은 표 구조를 PostgreSQL+pgvector(`vector` 열)로 쓴다. psycopg는 선택 의존성(`docmill[postgres]`)이다.
- 임베더: `DOCMILL_EMBEDDER`로 고른다. 기본 `ollama:bge-m3`(로컬 Ollama `/api/embed`, 주소 `DOCMILL_OLLAMA_URL`,
  표준 라이브러리 urllib로 호출)와 테스트용 `hash`(단어·글자 두 개 묶음을 sha256으로 256차원에 더해 정규화).
- 다시 색인 판단: 파일마다 (파일 sha256, 임베더 이름)을 남기고 둘 다 같으면 건너뛴다. 임베더를 바꾸면 다시 색인한다.
- 청크 ID는 (작업 폴더 기준 경로, 위치, 본문)의 sha256이라 어느 환경에서나 같다. 결과에는 벡터 대신 `vector_hash`만 싣는다.
- 위치 형식은 FR-47 문장 출처(`sheet`·`range`·`paragraph`·`hwp`)에 슬라이드 번호(`slide`)와 문단 끝(`paragraph_end`)을 더한다.

## 검토한 대안
| 대안 | 장점 | 단점 | 버린 이유 |
| --- | --- | --- | --- |
| sqlite-vec `vec0` 가상 표 | ANN 검색이 빠름 | 차원을 표 만들 때 정해야 해 임베더 교체가 번거로움, 메타데이터 열 제약 | 작업 폴더 규모에서는 BLOB 열 + `vec_distance_cosine`으로 충분 |
| Chroma·FAISS 등 별도 벡터 DB | 기능 많음 | 의존성 큼, 사내 PostgreSQL과 이중 운영 | 설치·백업 부담 |
| PostgreSQL만 사용 | 저장소 하나 | 개인 PC에서 서버 필요 | studio 단독 실행 불가 |
| 외부 임베딩 API | 품질 | 문서가 외부로 나감, API 키 필요 | 사내 설치형 요구와 충돌 |
| sentence-transformers 내장 | Ollama 불필요 | torch 등 큰 의존성 | 설치 크기·CI 시간 |

## 결과
- 개인 PC는 추가 서버 없이, 사내 서버는 PostgreSQL+pgvector로 같은 도구를 쓴다.
- `hash` 임베더로 테스트가 네트워크 없이 결정적으로 돈다. 의미 검색 품질은 Ollama 모델에 달려 있다.
- 지금은 전수 거리 계산(BLOB)이다. 청크가 수십만 개를 넘으면 `vec0`·HNSW 색인을 다시 검토한다.
- 파이썬이 SQLite 확장 불러오기를 지원하지 않으면 경고만 남기고 색인은 계속한다(검색 쪽에서 다시 판단).
