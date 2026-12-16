# 로컬 Open MES Korea 작업지시와 저장 검증

가상공장에서 만든 작업지시, 검사 실적, 자재·출하 LOT, 센서 측정값과 [정비 판단 이력](#가상-정비-이력)을 로컬 Phoenix 서버와 PostgreSQL 16에 기록한다. **실험 전용**이다. 가상 데이터만 사용하며 운영 DB나 실제 장비에 연결하지 않는다. MES 관리 화면, 예제 시드, MinIO는 이 구성에 포함하지 않는다.

## 시작

Python 3.10 이상과 Docker Compose v2를 준비한다. 저장소 루트에서 한 번에 실행하려면 아래 명령을 사용한다. 최초 빌드에는 이미지와 의존성 다운로드가 필요하다.

```sh
python factory_lab/server.py --start-mes
```

[공장 설계](http://127.0.0.1:8765/studio)와 [비전 검사 라인](http://127.0.0.1:8765/)을 열 수 있다. 이미 빌드한 MES를 다시 사용할 때는 `python factory_lab/server.py --mes`로 연결한다. 서비스와 가상공장을 따로 시작하려면 다음 두 명령을 차례로 실행한다.

```sh
docker compose -f factory_lab/mes/compose.yaml up -d --build --wait
python factory_lab/server.py --mes
```

| `server.py` 실행 옵션 | 상태 복구 | 비전 검사 라인 측정값 |
| --- | --- | --- |
| 옵션 없음 | 로컬 SQLite | MES 전송 없음 |
| `--mes` 또는 `--start-mes` | SQLite에 상태와 전송 대기열 저장 | `POST /lab/measurements`로 전송하고 DB 저장 영수증 확인 |
| `--mes --ephemeral` | 메모리에서만 진행 | 기존 EXT-1 `POST /ingest/equipment`로 전송하고 HTTP 접수 확인 |
| `--ephemeral` | 메모리에서만 진행 | MES 전송 없음 |

`--start-mes`는 전체 소스에서만 쓸 수 있고 `--mes`와 동시에 지정할 수 없다. `--ephemeral`은 Python 쪽 복구를 끈다. 이때도 MES에 연결하면 작업지시와 실적은 실험용 DB에 남는다.

### 연결과 DB 마이그레이션

- Compose는 MES를 `http://127.0.0.1:4100`에만 공개하고 DB 포트를 호스트에 열지 않는다. 기본 인증 헤더는 `Authorization: Bearer dev-device-token`이다. 이 예제 토큰은 로컬 실험에서만 사용한다. 바꾸려면 Compose와 Python 실행 전에 같은 `INGEST_DEVICE_TOKENS`를 설정한다. 송신기와 `GET /ingest/health` 상태 검사는 쉼표로 구분된 첫 토큰을 쓴다.
- [Dockerfile](Dockerfile)은 이미지 안에만 [실험용 확장](extension.ex)과 수집 설정을 추가한다. `RouterMount`가 컴파일할 때 `/lab`과 `/ingest` 경로를 등록한다. 이전 이미지에서 업데이트할 때는 위 `--build` 명령으로 다시 빌드한다.
- 최종 이미지는 Debian 13에서 준비한 실행 파일과 연결 라이브러리, 인증서, 시간대, UTF-8 로캘과 라이선스 안내를 담는다. 실행 계정은 `nobody`다. 패키지 관리자와 네이티브 디버그 정보는 제외되므로 추가 진단이 필요하면 빌드 단계의 도구를 사용한다. 릴리스나 시작 명령을 변경할 때는 `Dockerfile`에 필요한 명령과 동적으로 불러오는 라이브러리가 모두 있는지 확인한다. [크기와 성능 검증](../SIZE.md)에는 별도 DB와 메모리 측정 조건이 정리돼 있다.
- 컨테이너는 Phoenix 시작 전에 `OpenMes.Release.migrate()`를 실행한다. [전용 마이그레이션](20261216000000_create_lab_records.exs)은 `factory_lab_frames`에 실행 ID·틱별 영수증 해시를, `factory_lab_traces`에 실행별 LOT 보고서·해시·포장 공정 ID를 저장할 테이블을 추가한다. 기존 EXT-1 측정값의 영수증을 소급 생성하지 않는다. 이 마이그레이션은 실험용 DB에만 적용한다.

## 중단 후 이어하기

같은 옵션과 포트로 다시 실행한다. 기본 저장 위치는 `LOCALAPPDATA`, `XDG_STATE_HOME`, `~/.local/state` 순서로 선택한 폴더 아래 `FactoryLab`이다. 기본 MES 연결 파일은 `factory-8765-mes-4100.sqlite3`이고 오프라인 파일은 `factory-8765-offline.sqlite3`이다. `--state 경로`로 파일을 직접 지정할 수도 있다. `--ephemeral`과 함께 지정할 수 없다. 한 파일은 한 프로세스에서만 열고 같은 MES 포트와 실험 DB를 유지한다.

- 공장 설계는 마지막 실험의 명령을 재생하고 복원한 상태의 해시를 확인한다. 이미 확인한 저장 영수증도 복원한다.
- 비전 검사 라인은 최근 저장한 틱에서 **일시정지**된다. 실행 ID, 설비·난수 상태, 검사 결과와 최근 600틱의 측정 이력을 복원한다. 정상 진행 중이었다면 일시정지를 해제한다.
- 작업지시 시작이나 완료 응답을 받기 전에 끊겼다면 연결을 확인한 뒤 **같은 작업 재시도**를 누른다. 설계 실적은 같은 완료 화면에서 **MES에 실적 저장**을 다시 누른다. 센서 전송 대기열은 서버가 재시작할 때 자동으로 처리를 재개한다.

## 측정값과 영수증

비전 검사 라인은 작업지시 없이도 센서를 가동한다. 한 틱은 세 설비(`FEED-01`, `PRESS-02`, `PACK-03`)의 온도·진동·소음·전력·이상 점수 각 1건씩 총 15건이다. [송신기](../telemetry.py)는 모의 경과 시간과 별개로 실제 UTC 측정 시각을 기록한다.

### 기본 MES 연결

1. [로컬 기록](../journal.py)에 현재 상태와 전송할 프레임을 한 트랜잭션으로 저장한다. 작업지시 실행 중에는 각 행에 같은 `work_order_id`를 붙인다.
2. `POST /lab/measurements`의 `batch` 필드에 15개 행을 직렬화한 JSON 문자열을 넣는다. 최대 24,000바이트다. [수신기](measurement_controller.ex)는 `meta.simulated=true`, 공통 실행 ID·틱, 숫자값, 설비와 지표의 조합, 측정 시각과 작업지시 ID의 일치 여부를 확인한다.
3. PostgreSQL에서 측정값 15건과 영수증을 함께 커밋한다. 같은 `(run_id, tick)`과 같은 `batch` 바이트를 다시 보내면 기존 저장을 인정한다. 이미 저장한 틱의 바이트가 다르면 HTTP 409, 형식 오류는 422다.
4. 송신기는 HTTP 200과 영수증의 `run_id`, `tick`, `stored=15`, `sha256`이 모두 일치할 때만 해당 프레임을 대기열에서 지운다. 응답 유실이나 불일치 시 가장 오래된 프레임부터 0.25초에서 최대 10초 간격으로 재시도한다.

**하루가 지난 프레임**은 지연 수신으로 구분한다. 코어의 시각 허용 범위(±86,400초)를 넘긴 과거 측정값은 이 실험용 경로에서만 원래 시각을 `meta.original_measured_at`에 보존하고 `measured_at`을 수신 시각으로 바꿔 `quality=uncertain`으로 다시 검증한다. 허용 범위를 넘긴 미래 시각은 거부한다.

상단 MES 메뉴에서 현재 실행의 **DB 저장 확인**, **전송 대기**, **미확인** 수량과 이전 실행까지 포함한 전체 보관 건수를 볼 수 있다. 작업 완료와 센서 저장 완료는 따로 확인한다. 앞선 프레임의 오류가 계속되면 뒤의 전송도 대기한다. 대기열이 10,000프레임(150,000건)에 도달하면 다음 저장 시 라인을 멈춘다. 연결·토큰·이미지 버전·저장 공간을 확인하고, 409가 계속되면 해당 실행의 DB와 로컬 기록이 같은 실험의 것인지 확인한다.

### 임시 실행과 EXT-1

`--mes --ephemeral`에서는 HTTP 202가 메모리 큐 접수를 뜻한다. HTTP 429에서는 일부 행만 접수될 수 있다. 이 경로에는 프레임별 중복 제거가 없어 자동으로 다시 보내지 않는다. 로컬 대기열은 12프레임이며 포화·초기화·프로세스 종료 시 미전송 데이터가 유실될 수 있다.

## 가상 정비 이력

실험의 정비 권고, 작업자 결정과 가상 수리 결과를 별도로 기록한다. [정비 확장](maintenance_controller.ex)은 이력 추가와 조회만 지원한다. 실제 장치를 제어하거나 MES에 정비 작업지시를 발행하지 않는다. **이전 MES 이미지**를 쓴다면 위의 `--build` 명령으로 [별도 마이그레이션](20261216000001_create_lab_maintenance.exs)을 적용한다. 기존 측정값 15건과 그 영수증은 그대로 유지된다.

1. [로컬 저장소](../maintenance_store.py)는 진행 상태와 새 이력을 같은 SQLite 트랜잭션에서 커밋한다. 동시에 두 화면에서 결정해도 동일 버전에 대해 한 요청만 성공한다. 그 시점의 모델 버전과 근거는 이전 이력에서 계속 조회할 수 있다.
2. MES에 연결하면 각 변경의 JSON 문자열을 `POST /lab/maintenance`의 `event` 필드에 넣는다. 한 건의 UTF-8 길이는 최대 24,000바이트다. 실행 ID `run_id`, 설비 `equipment_id`, 1부터 센 호기 `lane`, 사건 ID `event_id`, 1부터 증가하는 변경 순번 `revision`이 저장 키다. 두 ID는 소문자 16진수 32자리다. `tick`은 모의 경과 초, `status`는 아래 상태, `model`은 모델 식별자, `evidence`는 당시 근거 객체다.
3. 같은 키·같은 바이트를 다시 전송하면 기존 영수증을 돌려준다. 키가 같고 내용이 다르거나 순번·시각·상태 전이가 맞지 않으면 HTTP 409, 형식 오류는 422다. HTTP 200에서 키 다섯 개와 SHA-256이 전부 일치해야 로컬 이력을 전송 완료로 바꾼다.
4. 미확인 건은 오래된 순으로 0.25~10초 간격으로 재시도한다. 같은 파일과 MES로 재시작하면 전송을 재개한다. 첫 건의 충돌이 계속되면 뒤의 **정비 이력**도 대기하므로 동일한 실험 DB인지 확인한다. 센서 전송과는 독립적이다. `--ephemeral`로 시작하면 미전송 이력은 종료 시 사라진다. 오프라인 실험의 로컬 이력은 별도 파일에 남으며 자동으로 외부에 보내지 않는다.

| 현재 상태 | 허용하는 다음 상태와 조건 |
| --- | --- |
| 권고 `open` | 작업자 확인 `acknowledged` |
| 확인 `acknowledged` | 승인 `approved`, 재검토 시점 `revisit`과 함께 보류 `deferred`, 사유 `reason`와 함께 기각 `rejected` |
| 보류 `deferred` | 재검토할 때 `open` |
| 승인 `approved` | 대기 `queued` → 정비 `repairing` → 복구 `recovered` → 종료 `closed` |
| 기각·종료 외 모든 상태 | 관측 종료 등 사유를 남겨 조기 종료할 수 있다. `closed`만으로 정상 복구를 뜻하지 않는다. |

이력 조회도 같은 기기 인증 헤더를 사용한다. `GET /lab/maintenance/<run_id>?after=0&limit=100`은 저장 순서대로 `events`를 최대 100건 돌려준다. `more`가 참이면 응답의 `next` 값을 다음 요청의 `after`에 넣는다. 여러 사건에서 같은 초에 발생한 변경도 각각 조회할 수 있다.

## 작업지시와 실적

요청은 JSON이며 `run_id`는 소문자 16진수 32자리다. [작업지시 확장](orders.ex)은 `LAB-<run_id>`로 작업을 식별하고 DB 잠금으로 작업지시 요청을 순차 처리한다. 기존 MES 도메인 API가 감사 로그에 기록 주체를 `factory-lab`으로 남긴다. 각 요청을 트랜잭션으로 처리하며, 확정한 제품·수량·이력과 충돌하면 HTTP 409를 반환한다.

| 요청 | 입력 | 동작 |
| --- | --- | --- |
| `POST /lab/orders` | `run_id`, `target` | 비전 검사 작업지시 생성·발행·시작, 최종 검사 공정 시작 |
| `POST /lab/orders/:run_id/complete` | `good`, `rejected` | 목표와 양품 수가 일치하면 검사 실적 1건 확정과 작업 완료 |
| `POST /lab/orders` | `run_id`, `target`, `product_name`, `rejected`, 선택 항목 `trace` | 완료한 설계 실험을 작업지시부터 실적·이력까지 한 번에 저장 |
| `GET /lab/orders/:run_id` | 없음 | 작업지시·최종 실적·LOT 요약 조회 |

비전 검사 라인에서 **MES 작업지시 시작**을 누르면 양품 100개를 목표로 생산한다. 불량은 `VISION_NG` 한 건으로 합산한다. 공장 설계는 생산을 마친 뒤 **MES에 실적 저장**을 눌러야 전송한다. 제품명으로 품목을 구분하고 최종 폐기량을 `SIM_NG`로 집계한다. 두 경우 모두 [Python 클라이언트](../orders.py)가 저장 후 작업지시 확장과 코어 `GET /api/work_orders/:id`를 다시 조회해 번호·상태·수량을 대조한다.

### LOT 추적 범위와 한도

생산 전에 [현장 운영 → 운영 설정 적용](../OPS.md)을 선택하면 설계 실적에 `trace`가 함께 전송된다. Python에서 선입선출로 자재를 배분하며 [MES 확장](trace.ex)은 자재 LOT별 입고·잔량과 품목별 사용량, 출하별 투입량, 총 출하량, 폐기 건수를 대조한다. 자재별 총 사용량은 `제품당 소요량 × (목표 양품 수 + 폐기 수)`다.

- 각 출하에 `LAB-PACK` 공정 한 건을 생성하고 투입 원자재 LOT와 완제품 LOT를 연결한다. 폐기품의 자재는 최종 검사 공정에 귀속한다. 생산 실적은 최종 검사 공정에만 한 번 기록한다.
- MES는 공정별 집계와 재작업 순번을 보고서에 보관한다. 설계에서 합성 카메라를 켰다면 검사별 판정과 지원 설비의 작업 완료 시점 표본도 이 보고서에 포함된다. 사진 원본은 보내지 않는다. MES는 개별 제품의 통과 시각이나 선입선출 순서를 독립적으로 재현하지 않는다. Python은 영수증의 SHA-256과 자재 LOT·출하·설비 건수를 보낸 보고서와 대조한다.
- `trace`는 직렬화한 JSON 문자열로 최대 1,000,000바이트다. 자재 LOT와 출하는 각각 1–512건, 출하별 투입 항목은 1–512건, 자재는 최대 8종, 설비는 1–12대다. 설계 실험은 목표 양품 1–10,000개, 폐기 0–100,000개를 지원한다. 한도를 넘기면 실적 저장이 거부된다. **현장 운영 → LOT 추적 → 이력 JSON 저장**으로 로컬에 보관할 수 있다.

## 저장 검증

Compose가 실행 중인 상태에서 저장소 루트의 별도 터미널을 사용한다. 각 명령은 별도 실행 ID로 실험 DB에 기록한다.

```sh
python factory_lab/verify_recovery.py
python factory_lab/verify_maintenance.py
python factory_lab/verify_maintenance_server.py
python factory_lab/verify_trace.py
python factory_lab/verify_order.py
python factory_lab/verify_mes.py
```

| 검사 | 확인할 결과 |
| --- | --- |
| `verify_maintenance_server.py` | 두 탭의 동시 승인 요청을 하나만 반영한다. 고정 라인과 설계 호기에서 8건을 전송 대기 중인 임시 서버를 강제 종료하고, 재시작 후 총 14건을 MES와 대조한다. |
| `verify_maintenance.py` | 임시 송신 프로세스를 MES 저장 직후 로컬 확인 전에 강제 종료한다. 복구와 동시 재전송 뒤 두 호기의 정비 이력 13건, 내용·순서 충돌 409, 형식 오류 422, 페이지 조회와 기존 15건 영수증을 대조한다. |
| `verify_recovery.py` | 임시 Python 서버를 작업 도중 강제 종료하고 복구한다. 공장 설계 상태와 비전 검사 작업을 복원하고 작업지시 1건에 연결된 410틱의 영수증과 6,150개 측정값을 대조한다. |
| `verify_trace.py` | 측정값 15건과 LOT 실적을 두 번 보내고 영수증 일치와 측정값 변경 시 409를 확인한다. 양품 20개·폐기 1개의 단일 실적, 원자재 LOT 3건과 출하 LOT 2건 사이의 연결 5건을 양방향으로 검증하고 폐기 자재 소비 2건과 잔량을 대조한다. |
| `verify_order.py` | 103개 검사 후 양품 100개·불량 3개, 재전송 시 같은 실적 ID, 수량 충돌 시 409, 관련 감사 로그 10건과 이벤트 4건을 확인한다. |
| `verify_mes.py` | EXT-1로 60틱 900건을 전송한 뒤 최대 10회 DB를 조회해 저장 여부를 확인한다. |

### 기존 실행만 조회하기

`RUN_ID`를 실제 실행 ID로 바꾼다. 기본 비전 검사 작업 완료 후에는 `python factory_lab/verify_order.py --run-id RUN_ID`로 조회한다. 수량이 다른 경우 아래 PowerShell 예시에서 `target`과 `rejected`를 바꾼다. [verify_order.sql](verify_order.sql)은 공정이 하나인 작업 전용이다.

`python factory_lab/verify_trace.py --run-id RUN_ID`는 위 `verify_trace.py`로 생성한 고정 시나리오만 다시 조회한다. 직접 설계한 임의의 주문에는 이 검사의 기준 수량과 배분이 적용되지 않는다.

```powershell
Get-Content -Raw -LiteralPath factory_lab/mes/verify_order.sql | docker compose -f factory_lab/mes/compose.yaml exec -T db psql -X -U lab -d lab -v run_id=RUN_ID -v target=100 -v rejected=3
```

센서 저장을 확인하려면 라인을 일시정지하고 전송이 끝난 뒤 `ticks=60`을 실제 마지막 틱으로 바꾼다. EXT-1은 접수 후 저장까지 약 2초 더 걸릴 수 있다.

```sh
docker compose -f factory_lab/mes/compose.yaml exec -T db psql -X -U lab -d lab -v run_id=RUN_ID -v ticks=60 -f /verify.sql
```

[verify.sql](verify.sql)은 읽기 전용 스냅샷에서 실행 ID별로 1번부터 마지막 틱까지 설비·지표 조합의 누락과 중복, 숫자값이 없는 행과 오류 격리 행을 검사한다. 통과하면 `PASS`와 설비별 행 수·최고 이상 점수·마지막 측정 시각을 출력한다. 실패하면 종료 코드가 0이 아니다. EXT-1 수신 직후에는 잠시 기다렸다가 조회만 다시 실행한다.

## 종료

Python 서버를 `Ctrl+C`로 멈춘 뒤 Compose를 종료한다.

```sh
docker compose -f factory_lab/mes/compose.yaml down
```

실험 DB는 전용 볼륨에 남고 로컬 SQLite 파일도 유지된다. DB 볼륨을 삭제하면 이미 받은 영수증에 해당하는 기록이 사라진다. 다른 DB로 실험할 때는 새 `--state` 파일을 사용한다.
