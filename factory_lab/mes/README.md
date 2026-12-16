# 로컬 Open MES Korea 수집 검증

실제 Phoenix 수집 경로와 PostgreSQL을 별도 Compose 프로젝트에서 실행한다.
공장 장비나 운영 DB에는 연결하지 않는다. `open_mes/`와 두 확장 패키지는 그대로 사용한다.
MES 관리 화면의 정적 파일, 초기 시드, MinIO는 이 검증에 필요하지 않아 빌드하지 않는다.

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
