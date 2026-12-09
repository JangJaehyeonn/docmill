# docmill 사내 설치 (온프레미스)

`compose.yaml` 하나로 docmill 원격 MCP 서버, PostgreSQL(pgvector), Ollama를 함께 띄웁니다.

## 구성

| 서비스 | 역할 |
| --- | --- |
| `docmill` | 원격 MCP 서버 (호스트 포트 `DOCMILL_HTTP_PORT`, 기본 8000). 토큰 없이는 401 |
| `postgres` | 색인 저장소 (PostgreSQL 16 + pgvector). 처음 만들 때 `vector` 확장을 켠다 |
| `ollama` | 임베딩·답변 모델 서버 |
| `ollama-pull` | 처음 실행 때 모델을 받고 끝나는 한 번짜리 작업 |

네트워크는 `internal`(인터넷 차단)과 `public`입니다. 모든 서비스가 `internal`에 붙고,
`docmill`은 호스트 포트를 열기 위해, `ollama`는 모델을 받기 위해 `public`에도 붙습니다.

## 설치

```bash
export DOCMILL_HTTP_TOKEN="$(openssl rand -hex 24)"   # 필수. 없으면 compose가 시작되지 않는다
export DOCMILL_WORKSPACE=/srv/docs                    # 문서 작업 폴더 (볼륨으로 붙는다)
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"    # 기본값(docmill)은 바꾸는 것을 권장
docker compose -f deploy/onprem/compose.yaml up -d --wait
```

docmill은 `postgresql://사용자:비밀번호@postgres/...` 주소로 DB에 붙습니다. 비밀번호에 `%`·`@`·`:`·`/`·`#`·`?` 같은
문자가 있으면 주소용으로 인코딩한 값을 함께 넣어 주세요 (위처럼 hex 비밀번호면 필요 없습니다).

```bash
export POSTGRES_PASSWORD_URLENCODED="$(python3 -c 'import os, urllib.parse; print(urllib.parse.quote(os.environ["POSTGRES_PASSWORD"], safe=""))')"
```

처음 실행하면 `bge-m3`(임베딩)와 `qwen2.5:7b`(답변) 모델을 받습니다. 모델은 `DOCMILL_EMBEDDER`·`DOCMILL_LLM`
(`ollama:<모델>`)으로 바꿀 수 있습니다. 모델은 `deploy/onprem/ollama-models/`(`DOCMILL_OLLAMA_MODELS`)에 저장됩니다.

MCP 클라이언트에는 `http://<서버>:8000/mcp`와 `Authorization: Bearer <토큰>` 헤더를 설정합니다.

## 인터넷이 막힌 서버

인터넷이 되는 PC에서:

```bash
docker build -t docmill-onprem:local .          # 저장소 루트에서
docmill bundle export --dry-run                  # 넣을 이미지·모델과 다이제스트 확인
docmill bundle export --out docmill-bundle       # 이미지·모델을 폴더 하나로 묶기
```

서버에서 기본(`bge-m3`·`qwen2.5:7b`)이 아닌 모델을 쓰려면(`DOCMILL_LLM=ollama:llama3` 등) 서버가 쓸 모델을
**모두** `--model`로 지정합니다. `--model`을 하나라도 주면 기본 목록을 대체하므로 임베딩 모델도 함께 적어야 합니다.

```bash
docmill bundle export --out docmill-bundle --model bge-m3:latest --model llama3:latest
```

폴더를 서버로 옮긴 뒤:

```bash
docmill bundle import docmill-bundle             # 해시 확인 → docker load → 모델 복사 (저장소 루트에서 실행)
docker compose -f deploy/onprem/compose.yaml up -d --wait --no-build   # 불러온 이미지를 쓰고 빌드하지 않는다
```

import는 기본으로 `deploy/onprem/ollama-models/`(저장소 루트 기준)에 모델을 복사하고, compose도 같은 폴더를 붙입니다.
`DOCMILL_OLLAMA_MODELS`로 다른 폴더를 쓰려면 **절대 경로**로 지정하세요. 상대 경로는 import는 실행한 폴더 기준,
compose는 `deploy/onprem/` 기준으로 풀려서 서로 다른 폴더를 보게 됩니다. `--models-dir`을 쓸 때도 compose가 붙이는 폴더의 절대 경로를 줍니다.

```bash
export DOCMILL_OLLAMA_MODELS=/srv/docmill/ollama-models
docmill bundle import docmill-bundle --models-dir "$DOCMILL_OLLAMA_MODELS"
```

`bundle.json`에 이미지·모델 다이제스트와 모든 파일의 sha256이 있고, import가 먼저 이를 확인합니다.
모델이 이미 있으면 `ollama-pull`은 바로 끝나므로 서버는 인터넷 없이 시작됩니다.
모델을 받은 뒤에는 compose의 `ollama`·`ollama-pull`에서 `public` 네트워크를 빼서 외부 연결을 완전히 막을 수 있습니다.

## 점검

```bash
curl http://localhost:8000/healthz                                   # 200이면 정상 (토큰 불필요)
curl -i http://localhost:8000/mcp                                    # 토큰 없이 401
docker compose -f deploy/onprem/compose.yaml ps
docker compose -f deploy/onprem/compose.yaml exec postgres \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT extname FROM pg_extension"'   # vector가 보여야 한다
docker compose -f deploy/onprem/compose.yaml logs docmill
```

## 백업과 복구

백업할 것은 PostgreSQL(색인), `docmill-data` 볼륨(레시피·실행 기록), 작업 폴더입니다.
두 백업이 같은 시점을 담도록 docmill을 멈춘 상태에서 DB와 볼륨을 함께 받습니다. 아래를 `backup.sh`로 저장해 저장소 루트에서 실행하세요.
어느 단계든 실패하면 멈추고, 새 파일이 완성된 뒤에만 기존 백업을 바꾸며, 끝나면(실패해도) docmill을 다시 켭니다.

```bash
#!/usr/bin/env bash
set -euo pipefail
COMPOSE="docker compose -f deploy/onprem/compose.yaml"
# 컨테이너가 떠 있을 때 볼륨 이름과 postgres 이미지를 먼저 구한다 (compose 프로젝트 이름에 따라 달라진다)
DATA_VOLUME="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$($COMPOSE ps -q docmill)")"
test -n "$DATA_VOLUME" || { echo "docmill-data 볼륨을 찾지 못했습니다" >&2; exit 1; }
PG_IMAGE="$(docker inspect -f '{{.Image}}' "$($COMPOSE ps -q postgres)")"   # 번들에 든 이미지라 인터넷이 필요 없다

$COMPOSE stop docmill                       # 진행 중인 호출이 끝나고 색인·실행 기록 쓰기가 멈춘다
trap '$COMPOSE start docmill' EXIT          # 성공하든 실패하든 다시 켠다
$COMPOSE exec -T postgres sh -c 'pg_dump --clean --if-exists -U "$POSTGRES_USER" "$POSTGRES_DB"' > docmill-db.sql.tmp
docker run --rm --entrypoint tar -v "$DATA_VOLUME":/data -v "$PWD":/backup "$PG_IMAGE" \
  czf /backup/docmill-data.tgz.tmp -C /data .
mv docmill-db.sql.tmp docmill-db.sql        # 둘 다 성공한 뒤에만 이전 백업을 바꾼다
mv docmill-data.tgz.tmp docmill-data.tgz
echo "백업 완료: docmill-db.sql, docmill-data.tgz"
```

복구는 새로 띄운 서버에서 아래를 `restore.sh`로 실행합니다. 백업 파일을 먼저 확인하고, docmill을 멈춘 뒤 DB와 볼륨을 되돌립니다.
postgres 포트는 밖으로 열려 있지 않으므로 DB 복구는 postgres 컨테이너 안에서 하고, 한 트랜잭션으로 적용해 중간에 실패하면 원래대로 둡니다.

```bash
#!/usr/bin/env bash
set -euo pipefail
COMPOSE="docker compose -f deploy/onprem/compose.yaml"
DATA_VOLUME="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$($COMPOSE ps -q docmill)")"
test -n "$DATA_VOLUME" || { echo "docmill-data 볼륨을 찾지 못했습니다" >&2; exit 1; }
PG_IMAGE="$(docker inspect -f '{{.Image}}' "$($COMPOSE ps -q postgres)")"

test -s docmill-db.sql || { echo "docmill-db.sql이 없거나 비어 있습니다" >&2; exit 1; }
tar tzf docmill-data.tgz > /dev/null        # 압축 파일이 온전한지 먼저 확인한다 (손상되면 여기서 멈춘다)

$COMPOSE stop docmill                       # 복구 중에 색인이 새로 쓰이지 않게 한다
trap '$COMPOSE start docmill' EXIT
$COMPOSE exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < docmill-db.sql
docker run --rm --entrypoint sh -v "$DATA_VOLUME":/data -v "$PWD":/backup:ro "$PG_IMAGE" -c \
  'set -e; tar tzf /backup/docmill-data.tgz > /dev/null; find /data -mindepth 1 -delete; tar xzf /backup/docmill-data.tgz -C /data'
echo "복구 완료"
```

색인은 `index_workspace`로 다시 만들 수 있으므로 DB 백업을 못 했다면 재색인으로 복구해도 됩니다.

## 업데이트

- 소스로 설치한 서버: 저장소를 갱신하고 `docker compose -f deploy/onprem/compose.yaml up -d --wait`를 다시 실행합니다 (docmill 이미지를 다시 빌드합니다).
- 번들로 설치한 서버: 새 번들을 `docmill bundle import`로 불러온 뒤
  `docker compose -f deploy/onprem/compose.yaml up -d --wait --no-build`를 실행합니다. `--no-build`가 없으면 소스 빌드를 시도해 실패합니다.
