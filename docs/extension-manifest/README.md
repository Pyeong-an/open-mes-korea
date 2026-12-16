# 확장 패키지 명세 v1 제안

[이슈 #2](https://github.com/baryonlabs/open-mes-korea/issues/2) · [스키마](v1.schema.json) · [설비 수집 예제](ext_ingest.json)

설비가 제품 100개를 세었다고 해서 양품 100개를 생산했다고 확정할 수는 없다.
예제의 설비 수집 확장은 측정값 적재만 요청한다. 생산실적을 확정하거나 자재 LOT를 소비하려면 어떤 권한과 승인이 더 필요한지 명세에서 검토할 수 있다.

이 문서는 배포 전에 비교할 수 있는 선언 형식을 제안한다. 현행 [확장 등록 방식](../extension-development.md)은 그대로 유지한다.
스키마를 통과해도 권한이 부여되거나 코드가 로드되지 않는다.

## 사이트 예시에서 달라진 점

- [SDK 미리보기](../../site/index.html)는 `equipment_ingest`, [로드맵](../../site/marketplace.json)은 `broadway_ingest`를 쓴다.
  실행 중인 모듈을 식별할 때는 [확장 콜백](../../open_mes/lib/open_mes_ingest/extension.ex)의 `id/0`와 `version/0`을 쓴다.
  예제 값은 `ext_ingest`와 `0.1.0`이다. 별칭으로 자동 변환하지 않는다.
- `schema_version`은 명세의 버전이다. v1에서는 모듈 버전에 SemVer를 쓰고, 코어 호환 범위는
  `~> X.Y.Z` 형식으로 제한한다. 예를 들어 `~> 0.1.0`은 정식 릴리스 기준 0.1.0 이상, 0.2.0 미만이다.
  이 범위는 제안이며 실제 호환 여부는 대상 코어에서 테스트한다.
- `subscribes`는 소비하는 이벤트와 호출하는 API, `provides`는 발행하는 이벤트와 제공하는 API를 구분한다.
  API 이름은 공개 인터페이스 식별자다. 예제의 `ingestion.http`와 `ingestion.health`는 각각
  `POST /ingest/equipment`와 `GET /ingest/health`를 가리킨다. 이 예제는 두 HTTP 경로만 다룬다.
  미리보기의 `telemetry.query`나 공정 이벤트 구독, 설비 정보 조회 권한은 여기에 포함하지 않았다.
  코어 내부 테이블에 직접 의존하지 않는다. 공개 API와 [문서화된 이벤트](../system-architecture.md)만 사용한다.
- `config_schema`는 JSON Schema 2020-12로 공개 설정의 형태를 기술한다. 예제는 활성화 여부만 노출한다.
  장치 토큰 등 비밀값은 배포 환경에서 주입한다. `locales`에 한국어 이름·설명을 넣고 다른 언어는 선택적으로 추가한다.

## 검토 기준

| 요청 권한 | 의미 | 필수 조건 |
|---|---|---|
| `equipment:read`, `production:read` | 설비·생산 조회 | 사용자와 사업장 범위 확인 |
| `telemetry:write` | 측정값 추가 | 장치 인증, 생산실적과 분리 |
| `production:write`, `lot:write` | 생산실적 또는 LOT 변경 요청 | `approval.human_required`와 `audit.required` 모두 참 |

미등록 권한은 거절한다. 위험한 변경은 요청자와 대상, 변경 전후 값, 승인자, 처리 시각과 결과를 감사 기록에 남긴다.
승인 또는 기록에 실패하면 변경을 실행하지 않는다. AI는 변경을 제안할 수 있고 실제 반영은 [승인 절차](../ai-native-architecture.md)를 따른다.

미리보기와 달리 이 예제의 `audit.required`는 `false`다. [데이터별 저장 원칙](../extension-roadmap.md)에 따라
고빈도 측정값마다 도메인 감사 로그를 요구하지 않는다는 뜻이다. [쓰기 API의 요청자 기록](../system-architecture.md#api-원칙)은 여전히 필요하다.

스키마는 미정의 최상위 필드를 거절하고 선언의 형식과 위 두 필수 플래그를 검사한다.
설정의 예시나 기본값에 비밀값이나 코어 내부 테이블 참조가 포함됐는지는 별도로 검토한다.
실제 API의 권한 검사, 감사 기록과 승인 동작, 콜백 일치 여부와 비공개 테이블 접근 여부도 코드에서 확인해야 한다.

## 예제 확인

저장소 루트에서 실행한다. 검증 도구는 Python 3과 `jsonschema` 4.18 이상을 사용한다.

```sh
python -m pip install "jsonschema>=4.18,<5"
python docs/extension-manifest/check_examples.py
```

예제에 `lot:write`를 추가하면 `approval.human_required` 또는 `audit.required` 중 하나만 켜서는 검증을 통과하지 못한다.
테스트는 두 조건의 네 가지 조합을 `lot:write`와 `production:write` 각각에 대해 확인한다.
