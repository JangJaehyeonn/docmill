# 0038. 쿠버네티스 배포 (Helm 차트)

- 상태: 채택
- 날짜: 2026-12-09
- 관련: FR-64, #199, ADR 0037(Compose·오프라인 번들)

## 배경
사내 설치형은 Compose(ADR 0037)로 한 대에 띄울 수 있지만, 쿠버네티스를 쓰는 회사는 같은 구성을 클러스터 방식으로 설치하길 원한다.
docmill은 작업 폴더·실행 기록(SQLite)·색인(PostgreSQL+pgvector)·모델(Ollama)이 모두 상태를 가진다.

## 결정
`deploy/k8s/docmill` Helm 차트 하나로 docmill·PostgreSQL+pgvector·Ollama를 함께 설치한다.

- **docmill: Deployment(replicas 1, `Recreate`)**. 작업 폴더와 `/data`(SQLite)를 ReadWriteOnce PVC로 붙이므로 두 파드가 동시에 같은 볼륨을 쓰지 않게 롤링 대신 교체한다.
- **작업 폴더·데이터 PVC 분리**. 작업 폴더는 사용자 문서라 크기·보관 정책이 실행 기록과 다르다.
- **PostgreSQL·Ollama: StatefulSet + volumeClaimTemplates**. 파드가 다시 떠도 같은 볼륨·이름을 쓴다. 둘 다 `enabled=false`와 바깥 주소(`externalUrl`)로 회사의 기존 DB·Ollama를 쓸 수 있다.
- **모델 준비 Job**. 내부 Ollama를 쓸 때 `models`의 `ollama:` 모델을 받아 둔다. 이미 있으면 건너뛰어 번들로 넣은 모델을 재사용하고, Job 템플릿은 바꿀 수 없으므로 리비전마다 새 이름으로 만든다. 오프라인이면 `ollama.pullModels=false`.
- **비밀값은 Secret**. 토큰·DB 비밀번호는 Secret(또는 `existingSecret`)으로 넣고, DB 비밀번호는 주소에 넣지 않고 libpq 표준 변수 `PGPASSWORD`로 넘겨 특수문자 인코딩 문제를 없앤다.
- **이름 길이 제한**. 공통 이름을 40자로 잘라 접미사(`-postgres-init` 등)와 StatefulSet 이름 제한(52자)을 넘지 않게 한다. 라벨의 릴리스 이름은 문자열로 인용한다.

## 검토한 대안
| 대안 | 장점 | 단점 | 버린 이유 |
| --- | --- | --- | --- |
| Bitnami PostgreSQL 등 하위 차트 의존 | 검증된 운영 기능 | 의존 차트 버전 관리, 오프라인 설치 시 차트 저장소 필요, pgvector 확장 별도 | 사내망 설치를 단순하게 유지 |
| Kustomize | 템플릿 언어 없음 | 값 하나 바꾸기가 번거롭고 조건부 리소스(외부 DB·Ollama)가 어렵다 | 켜고 끄는 구성이 많음 |
| docmill 여러 복제본(RollingUpdate) | 무중단 배포 | SQLite 실행 기록·RWO 작업 폴더를 여러 파드가 공유할 수 없다 | 현재 저장 구조와 맞지 않음 |
| 모델을 initContainer로 받기 | 별도 리소스 없음 | Ollama 서버가 떠 있어야 받을 수 있고, 모델이 클수록 docmill 시작이 막힌다 | 독립 Job이 더 단순 |

## 결과
- `helm install` 하나로 클러스터에 설치되고, kind 인수 테스트(FR-64)로 설치·`/healthz`를 확인한다.
- docmill은 한 파드라 배포 중 잠깐 멈춘다. 여러 복제본이 필요해지면 실행 기록을 PostgreSQL로 옮기고 작업 폴더를 RWX 저장소로 바꾼 뒤 다시 본다.
- 모델 받기는 Job이 비동기로 하므로 설치 직후 첫 질문은 모델 준비가 끝날 때까지 실패할 수 있다.
