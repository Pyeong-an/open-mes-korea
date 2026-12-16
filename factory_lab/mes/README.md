# 로컬 Open MES Korea 작업지시 및 수집 검증

실제 Phoenix 서버와 PostgreSQL을 별도 Compose 프로젝트에서 실행한다.
공장 장비나 운영 DB에는 연결하지 않는다. 저장소의 코어와 확장 패키지 원본은 그대로 유지한다.
실험용 이미지에서만 기존 데모 확장 패키지에 `extension.ex`를 추가한다.
서버가 컴파일될 때 `RouterMount`가 이 확장을 발견하고 `/lab/orders` 경로를 등록한다.
MES 관리 화면의 정적 파일, 예제 시드, MinIO는 이 검증에 필요하지 않아 빌드하지 않는다.

## 시작

Docker Compose v2로 저장소 루트에서 실행한다. 최초 빌드에는 이미지와 의존성 다운로드가 필요하다.

```sh
docker compose -f factory_lab/mes/compose.yaml up -d --build --wait
```

- 설비 데이터는 `http://127.0.0.1:4100/ingest/equipment`로 POST한다.
- 인증 헤더는 `Authorization: Bearer dev-device-token`이다. 로컬 예제 전용 값이다.
  다른 값을 쓰려면 기동 전에 `INGEST_DEVICE_TOKENS`를 지정하고 송신기에도 같은 토큰을 설정한다.
- Compose는 같은 인증 방식으로 `GET /ingest/health`의 수집 활성 상태를 확인한다.
  수집 라우트는 컴파일 시점에 결정되므로 이미지 안에서만 `lab.exs`로 활성화한다.
- DB 포트는 외부에 열지 않는다. PostgreSQL 16에서는 기존 마이그레이션에 따라 일반 테이블을 사용한다.

## 작업지시와 실적

### 공장 설계에서 완료한 실험

공장 설계 실험은 자동 저장하지 않는다. 사용자가 실적 저장을 선택하면 `POST /lab/orders`에 `run_id`, 목표 수량 `target`, 제품명 `product_name`, 불량 수량 `rejected`를 함께 보낸다. 서버는 제품명으로 품목을 구분하고 작업지시 생성부터 실적 확정까지 한 트랜잭션에서 처리한다. 불량 코드는 `SIM_NG`다. 같은 실행 ID에 다른 제품이나 수량을 보내면 HTTP 409를 반환한다. 아래 검증 SQL의 `target`과 `rejected`를 실험 결과에 맞춰 사용한다.

### 비전 검사 라인

실험용 API도 위의 인증 헤더를 사용한다. 요청 본문은 JSON이고 실행 ID는 소문자 16진수 32자리다.

| 요청 | 본문 예시 | 동작 |
| --- | --- | --- |
| `POST /lab/orders` | `{"run_id":"0123456789abcdef0123456789abcdef","target":100}` | 작업지시 생성·발행·시작, 최종 검사 공정 시작 |
| `GET /lab/orders/:run_id` | 없음 | DB에서 작업지시와 공정 실적 조회 |
| `POST /lab/orders/:run_id/complete` | `{"good":100,"rejected":3}` | 실적 1건과 불량 합계 기록, 공정과 작업지시 완료 |

첫 실행에 품목과 검사 공정 기준정보를 생성한다. 세 가상 설비를 거쳐 완성한 제품을 한 번만
집계하기 위해 최종 검사 공정에만 실적을 남긴다. 불량이 있으면 `VISION_NG` 한 건에 수량을 합산한다.
진행 중에는 MES의 확정 실적이 0이고, 양품 수량이 목표와 일치할 때 완료 요청을 받는다.

기록은 `OpenMes.MasterData`와 `OpenMes.Production`을 거쳐 감사 로그에 `factory-lab`으로 남는다.
각 요청은 트랜잭션 단위로 처리한다. 같은 실행 ID와 같은 요청을 재전송하면 기존 결과를 반환한다.
동시 요청도 순서대로 처리하며 목표 수량을 바꾸거나 확정한 실적과 다른 값을 보내면 HTTP 409를 반환한다.
이 규칙은 작업지시 API에 적용된다. 아래의 센서 수집은 별도 경로다.

기본 시나리오 완료 후 저장소 루트에서 `python factory_lab/verify_order.py --run-id RUN_ID`로 확인한다.
`RUN_ID`에는 실제 실행 ID를 넣는다. 다른 수량을 검사하려면 PowerShell에서 아래 숫자도 바꿔 조회한다.

```powershell
Get-Content -Raw -LiteralPath factory_lab/mes/verify_order.sql | docker compose -f factory_lab/mes/compose.yaml exec -T db psql -X -U lab -d lab -v run_id=RUN_ID -v target=100 -v rejected=3
```

`verify_order.sql`은 읽기 전용으로 작업지시와 공정의 완료 상태, 단일 실적, 불량 수량,
감사 로그와 이벤트를 대조한다. 양품 100개와 불량 3개이면 실적 1건, 관련 감사 로그 10건,
이벤트 4건을 확인해야 `PASS`가 표시된다. 최초 기준정보 생성 기록은 이 숫자에 포함하지 않는다.

## 저장 검증

HTTP 202는 메모리 큐에 접수됐다는 뜻이다. 전송 종료 후 마지막 배치가 저장될 때까지
약 2초 기다린다. 아래 `RUN_ID`를 실제 실행 ID로, `60`을 전송한 전체 틱 수로 바꾼다.

```sh
docker compose -f factory_lab/mes/compose.yaml exec -T db psql -X -U lab -d lab -v run_id=RUN_ID -v ticks=60 -f /verify.sql
```

`verify.sql`은 읽기 전용 스냅샷에서 `meta.run_id`별로 다음 조건을 검사한다.

- 1번 틱부터 마지막 틱까지 매 틱마다 세 설비에서 다섯 지표가 각각 한 번씩 저장되어야 한다. 60틱이면 900행이다.
- 설비, 지표, 틱 조합의 중복이나 누락이 없어야 한다. 숫자값이 없는 행과 오류 격리 행도 없어야 한다.

성공하면 `PASS`와 설비별 행 수, 최고 이상 점수, 마지막 측정 시각을 표시한다.
오류 시 명령은 0이 아닌 종료 코드를 반환한다. 수신 직후라면 잠시 기다렸다가 조회만 다시 실행한다.
같은 ID로 측정값을 다시 전송하면 원본 수집기가 중복을 제거하지 않으므로 검증에 실패할 수 있다.

## 종료

```sh
docker compose -f factory_lab/mes/compose.yaml down
```

실행 데이터는 전용 볼륨에 남는다. 다음 실험은 새 실행 ID를 사용한다.
