# Factory Lab | 가상공장으로 납기 지연 원인 찾기

**기계를 지금 멈춰 정비할까요, 주문을 끝낼 때까지 더 돌릴까요?**
Factory Lab에서는 같은 주문을 두 번 실행해 각 선택이 출하 시각과 비용을 얼마나 바꾸는지 확인할 수 있습니다. 실제 설비를 멈추거나 회사 데이터를 올릴 필요가 없습니다.

[실행 코드](https://github.com/Pyeong-an/open-mes-korea/tree/feat/factory-lab) · [예제와 사용법](https://github.com/Pyeong-an/open-mes-korea/blob/feat/factory-lab/factory_lab/README.md) · [3D 화면 따라 하기](https://github.com/Pyeong-an/open-mes-korea/blob/feat/factory-lab/factory_lab/TWIN.md) · [검증에 참여하기](#현장-경험으로-도와주세요)

Pyeong-an이 [Open MES Korea](https://github.com/baryonlabs/open-mes-korea)를 포크해 만든 오픈소스 실험 도구입니다. 가상공장은 **`feat/factory-lab`** 브랜치에 있습니다. 이 페이지 아래에는 원본 MES 소개도 남겨 두었습니다.

## 가상 주문 한 건 따라가기

> **① 주문 입력** → **② 자재 운반과 조립** → **③ 검사와 재작업** → **④ 포장과 출하**
> 같은 주문에서 설비 배치나 정비 시점 하나를 바꾼 뒤, 어느 단계에서 얼마나 기다렸는지 비교합니다.

예를 들어 양품 50개를 215초 안에 보내야 하는 모의 주문이 있습니다. 조립 중 압입기의 진동이 커지면 AI가 정비를 권합니다. 3D 화면에서 해당 기계를 선택해 신호를 보고 정비 시점을 결정합니다.

| 같은 주문에서 선택한 행동 | 마지막 출하 | 납기 결과 |
| --- | ---: | ---: |
| 110초에 권고를 승인하고 정비 | 211초 | 4초 여유 |
| 고장이 난 뒤 수리 | 244초 | 29초 지연 |

이 예제에서는 **33초** 차이가 났습니다. 여기에는 정비를 바로 승인한다는 가정이 있습니다. 실제로 기사가 올 때까지 생산을 계속한다면 결과가 달라집니다. [이 가정에 의견 남기기 → #5](https://github.com/Pyeong-an/open-mes-korea/issues/5)

[![3D 화면에서 압입기를 선택해 진동 신호와 정비 권고를 확인하는 모습](https://raw.githubusercontent.com/Pyeong-an/open-mes-korea/refs/heads/feat/factory-lab/factory_lab/twin.png)](https://github.com/Pyeong-an/open-mes-korea/blob/feat/factory-lab/factory_lab/TWIN.md)

모의 실험 한 건의 결과로 현장 성능을 예측할 수는 없습니다. [가상 주문 300건 비교](https://github.com/Pyeong-an/open-mes-korea/blob/feat/factory-lab/factory_lab/POLICY_AUDIT.md)에서는 AI가 193건, 단순 센서 규칙이 197건의 납기를 지켰습니다.

## 직접 실행하기

Python 3.10 이상과 Git이 있는 컴퓨터에서 아래 명령을 실행하세요. 기본 실험은 Python 표준 라이브러리로 동작합니다.

```sh
git clone --depth 1 --branch feat/factory-lab https://github.com/Pyeong-an/open-mes-korea.git factory-lab-demo
cd factory-lab-demo
python factory_lab/server.py --ephemeral
```

[3D 정비 실험 열기](http://127.0.0.1:8765/maintenance?twin=1) → **다음 권고까지** → **압입 조립** → **정비 판단 보기** 순서로 진행하세요. 위 명령은 서버를 끄면 실험 기록이 사라집니다.

- [공장 설계](https://github.com/Pyeong-an/open-mes-korea/blob/feat/factory-lab/factory_lab/OPS.md)에서 설비 배치, 공용 운반차, 창고 크기를 바꿔 봅니다.
- [검사와 재작업](https://github.com/Pyeong-an/open-mes-korea/blob/feat/factory-lab/factory_lab/README.md#7번-와셔는-어디로-갔을까)에서 불합격한 부품 한 개가 다시 검사받고 출하되는 과정을 따라갑니다.
- 선택한 생산 실적을 [로컬 Open MES Korea](https://github.com/Pyeong-an/open-mes-korea/blob/feat/factory-lab/factory_lab/mes/README.md)에 기록하려면 별도로 Docker와 실험용 확장을 준비합니다.

## 현장 경험으로 도와주세요

아래에서 익숙한 단계 하나를 골라 **실제 업무와 다른 점 한 가지**를 알려 주세요. 설치 없이 일반적인 경험만 남겨도 됩니다. 원본 사진, 센서 로그, 거래처 정보, 도면 등 내부 자료는 공개하지 마세요.

| 단계 | 아직 현장과 대조할 부분 |
| --- | --- |
| 주문과 출하 | [#1 같은 주문인데 예상보다 늦다면 어떤 대기 시간부터 확인하나요?](https://github.com/Pyeong-an/open-mes-korea/issues/1) |
| 운반 | [#7 짐을 실은 시간, 빈 차로 이동한 시간, 통로에서 기다린 시간을 어떻게 나누나요?](https://github.com/Pyeong-an/open-mes-korea/issues/7) |
| 설비와 센서 | [#6 기계가 여러 대일 때 몇 호기의 어느 시점 값인지 어떻게 확인하나요?](https://github.com/Pyeong-an/open-mes-korea/issues/6) |
| 이상 경보 | [#3 정비 이력과 비교해 놓친 고장과 잘못 울린 경보를 어떻게 세나요?](https://github.com/Pyeong-an/open-mes-korea/issues/3) |
| 정비 | [#5 정비 승인 즉시 멈추나요, 기사가 도착할 때까지 가동하나요?](https://github.com/Pyeong-an/open-mes-korea/issues/5) |
| 와셔 검사 | [#2 정상 부품을 불량으로 보거나 균열을 놓치는 경우가 얼마나 되나요?](https://github.com/Pyeong-an/open-mes-korea/issues/2) |
| 재검사와 출하 | [#4 일부 부품이 보류되면 나머지 양품은 언제 먼저 출하할 수 있나요?](https://github.com/Pyeong-an/open-mes-korea/issues/4) |

[공개 데이터 실험](https://github.com/Pyeong-an/open-mes-korea/blob/feat/factory-lab/factory_lab/industrial/README.md) · [3D 검증 22항목](https://github.com/Pyeong-an/open-mes-korea/blob/feat/factory-lab/factory_lab/TWIN_CHECKS.md) · [로그와 3D 모델 대조](https://github.com/Pyeong-an/open-mes-korea/blob/feat/factory-lab/factory_lab/TWIN_REVIEW.md) · [저사양 PC 설정](https://github.com/Pyeong-an/open-mes-korea/blob/feat/factory-lab/factory_lab/PERFORMANCE.md) · [3D 최적화](https://github.com/Pyeong-an/open-mes-korea/blob/feat/factory-lab/factory_lab/TWIN_OPTIMIZATION.md) · [성능 및 복구 검증](https://github.com/Pyeong-an/open-mes-korea/blob/feat/factory-lab/factory_lab/FORK_REVIEW.md)

---

## 원본 프로젝트 소개

<div align="center">

# Open MES Korea

**제조 현장을 위한 작고 단단한 오픈소스 MES**

한국 제조 현장의 실제 업무 흐름에서 출발해
다양한 국가, 언어, 업종으로 확장 가능한 제조 실행 시스템을 만듭니다.

[English](README.en.md) · [日本語](README.ja.md) · [简体中文](README.zh-CN.md)

[공식 웹사이트](https://openmeskorea.org/) ·
[마켓플레이스](https://openmeskorea.org/#marketplace) ·
[도입 가이드](docs/adoption/README.md) ·
[비전](docs/vision.md) · [MVP](docs/mvp-scope.md) ·
[아키텍처](docs/system-architecture.md) · [로드맵](docs/roadmap.md) ·
[기여하기](CONTRIBUTING.md)

</div>

[![Deploy GitHub Pages](https://github.com/baryonlabs/open-mes-korea/actions/workflows/pages.yml/badge.svg)](https://github.com/baryonlabs/open-mes-korea/actions/workflows/pages.yml)
[![GitHub issues](https://img.shields.io/github/issues/baryonlabs/open-mes-korea)](https://github.com/baryonlabs/open-mes-korea/issues)
[![GitHub discussions](https://img.shields.io/github/discussions/baryonlabs/open-mes-korea)](https://github.com/baryonlabs/open-mes-korea/discussions)

> [!IMPORTANT]
> Open MES Korea는 현재 설계 및 초기 구현 단계입니다. 운영 환경에 바로
> 설치할 수 있는 완성 제품이 아니며, 문서와 API는 구현 과정에서 변경될
> 수 있습니다.

![Open MES Korea - 제조 데이터 수집부터 분석까지](site/assets/open-mes-factory-team.jpg)

## 화면 미리보기

### 생산 대시보드 — 순수 SVG 실시간 시각화

작업지시 상태 도넛, 종합 불량률 게이지, 일별 생산량 스택 막대, 공정 흐름 다이어그램을 외부 차트 라이브러리 없이 SVG로 렌더(30초 자동 갱신).

![생산 대시보드](docs/screenshots/dashboard.png)

### 공장 생산라인 모니터 — 10공정 3축 신호등

데이터 처리·장비·품질 3축을 종합한 신호등(정상/주의/이상)으로 생산라인 전체를 한눈에 본다. 라인 구성은 설정 페이지에서 편집할 수 있다.

![공장 생산라인 모니터](docs/screenshots/production-line.png)

### AI 종합 조사 — 시계열·미디어·생산을 Claude가 조사

설비 시계열(TimescaleDB)·영상 미디어(MinIO)·생산 실적·OKF 지식 문서를 단일 컨텍스트로 종합 조사한다(Level 1 읽기 전용, 인용 근거 표시).

![AI 종합 조사](docs/screenshots/ai-investigate.png)

## 왜 Open MES Korea인가

제조 현장의 데이터는 작업지시, 종이 작업일보, 엑셀, 바코드, 설비와
ERP에 흩어져 있습니다. 기존 시스템이 있어도 공정 진행, 불량 원인과
자재·제품 LOT의 연결 관계를 즉시 확인하기 어려운 공장이 많습니다.

Open MES Korea는 ERP 전체를 다시 만드는 대신 다음 영역에 집중합니다.

```text
현장 실행
  + LOT 추적
  + 제조 데이터 수집·분석
  + 통제 가능한 AI
```

한국 제조 현장의 용어, 작업 방식과 도입 조건을 현실적인 출발점으로
삼습니다. 그러나 특정 언어와 국가에 묶이지 않도록 UI, 문서, 업무 용어와
현장별 규칙을 확장 가능한 구조로 설계합니다.

## 데이터 수집의 골든타임

제조 AI의 첫 단계는 모델이나 분석 벤더를 고르는 일이 아니라, 지금
발생하는 현장 데이터를 잃지 않고 수집하는 일입니다.

벤더 비교와 솔루션 선정에 수개월을 보내는 동안 과거의 생산조건, 불량,
설비 상태와 작업 이력은 다시 만들 수 없습니다. Open MES Korea는 완성된
AI 계획이 없어도 작업자 입력, 바코드, CSV와 표준 수집 API로 데이터를
먼저 축적할 수 있게 합니다.

```text
지금 데이터 수집
→ 이력과 품질 확보
→ 병목과 활용 가능성 분석
→ 적합한 AI 모듈·벤더 선택
→ 작은 PoC로 효과 검증
```

특정 분석 제품에 데이터를 가두지 않고 PostgreSQL, CSV와 API를 통해
이식 가능한 형태로 보존합니다. 이를 통해 AI 도입 시점에 데이터 수집부터
다시 시작하지 않고, 실제 데이터로 벤더와 모델을 비교할 수 있습니다.

## 설계 목표

- **작은 코어:** 모든 기능을 내장하지 않고 공통 생산 흐름만 단단하게 유지
- **다국어:** 한국어를 기본으로 여러 언어와 지역별 업무 용어 지원
- **확장 가능:** ERP, 설비, 업종별 규칙과 분석 기능을 독립적으로 연결
- **안정성:** 감사 로그, 중복 방지, 정정 이력과 장애 복구를 기본으로 설계
- **견고성:** 생산 데이터의 무결성과 LOT genealogy를 명시적으로 보존
- **빠른 응답:** 현장 입력과 조회에 불필요한 복잡성을 넣지 않는 구조
- **현장 우선:** 태블릿, 바코드와 짧은 입력 흐름을 우선
- **안전한 AI:** 읽기, 제안, 승인과 실행 권한을 분리

## 설치형 데이터 주권

Open MES Korea는 특정 SaaS 클라우드에 생산 데이터를 의무적으로 보내는
서비스가 아니라, 공장 서버나 사설 클라우드에 직접 설치할 수 있는
오픈소스 소프트웨어를 지향합니다.

- MES와 데이터베이스를 공장 내부망에서 운영 가능
- 생산실적, LOT, 품질과 설비 데이터를 운영자가 선택한 저장소에 보관
- 인터넷이 제한된 환경과 분리된 OT 네트워크를 고려
- 외부 AI, 메일, 분석, ERP 연동은 명시적으로 설정할 때만 활성화
- 외부 연동별 전송 데이터, 권한과 감사 이력을 운영자가 통제
- PLC command write는 기본 비활성화하고 안전 검토 후 제한적으로 허용

따라서 기본 설치만으로 외부 서비스에 생산 데이터를 전송하거나 설비를
제어하지 않습니다. 다만 오픈소스·온프레미스라는 사실만으로 보안이
자동 보장되는 것은 아닙니다. 실제 안전성은 방화벽, 계정 권한, TLS,
비밀정보 관리, 백업, 패치와 설치한 확장 모듈의 설정에 따라 달라집니다.

## 핵심 흐름

```mermaid
flowchart LR
    A[품목 · BOM · 공정] --> B[작업지시]
    B --> C[작업 시작/종료]
    C --> D[생산 · 불량 실적]
    D --> E[자재 LOT 투입]
    E --> F[제품 LOT 생성]
    F --> G[생산 현황 · LOT 추적]
    G --> H[기본 분석 · AI 조회]
```

첫 번째 목표는 이 흐름을 실제 제조 현장에서 사용할 수 있는 수준으로
연결하는 것입니다.

## 핵심과 확장

### Core

| 영역 | 범위 |
|---|---|
| 기준정보 | 품목, BOM, 공정, 라우팅, 작업자, 설비 |
| 생산 실행 | 작업지시, 작업 시작·중지·완료, 생산실적 |
| 품질 | 불량수량, 불량유형, 공정별 품질 이력 |
| 추적성 | 자재 투입, 제품 LOT, LOT genealogy |
| 데이터 | 수동 입력, 바코드, CSV, HTTP ingestion |
| 분석 | 생산량, 불량률, 공정시간, 기간·품목·공정별 조회 |
| 운영 | 사용자, 권한, 감사 로그, event outbox |
| 연동 경계 | REST API, webhook와 표준 제조 이벤트 |

### Extensions

- ERP, WMS, QMS와 외부 시스템 연동
- MQTT, OPC UA, Modbus, Serial과 PLC connector
- Phoenix Broadway 기반 고처리량 이벤트 수집
- TimescaleDB 또는 ClickHouse 기반 대량 telemetry 분석
- OEE, 고급 계획, 예측 분석과 업종별 대시보드
- 바코드·라벨 템플릿과 현장별 업무 규칙
- AI 조회, 제안과 승인 기반 액션
- DureClaw 분산 오케스트레이션 연동 허브(로컬·원격 에이전트 협업)

특정 공장만 필요한 기능은 코어에 계속 추가하지 않고 명시적인 확장
지점으로 연결합니다.

### 확장 결합 모델 — 별도 repo가 코어 수정 0으로 붙는다

확장은 코어 소스를 건드리지 않고 **deps 한 줄**로 결합합니다. 외부
개발자는 자신의 git repo로 확장을 만들어, 호스트의 `mix.exs`에 의존성
한 줄만 추가하면 됩니다. 코어의 `router.ex`, 카탈로그, 설정 어느 것도
수정하지 않습니다.

이를 위해 코어를 잡고 있던 네 곳의 강결합을 해소했습니다.

| 결합 지점 | 해소 방식 |
|---|---|
| 라우터 | 확장별 하드코딩 분기 → 단일 컴파일타임 마운트 매크로. 확장이 `route_spec/0`으로 자기 라우트를 **데이터로** 선언 |
| 카테고리 | 닫힌 목록 → 개방형 atom. 카탈로그가 미지 카테고리도 렌더 |
| 검증 | 소스 경로 추정 → 컴파일 메타데이터 기반(외부 의존성 자동 대응) |
| 등록 | 명시 목록 → 자동 발견(`:auto`) + override·exclude·manual 안전장치 |

확장은 코어(`:open_mes`)에 의존하지 않고 **얇은 계약 패키지
`open_mes_extension_api`(Phoenix 미의존)** 에만 의존합니다. 데이터는
코어가 노출하는 공개 API로만 접근합니다. 코어 도메인은 확장 시스템을
역참조하지 않습니다(단방향 의존 유지).

```elixir
# 확장 repo: 계약 패키지에만 의존 — 코어(:open_mes) 무의존
defmodule MyMesOeePro.Extension do
  use OpenMes.Extension.Definition

  def id, do: :oee_pro
  def category, do: :analytics
  def home_path, do: "/extensions/oee-pro"
  # 라우트를 데이터로 선언 — 코어 router.ex를 건드리지 않는다
  def route_spec, do: %{scope: "/extensions",
    mount: {MyMesOeeProWeb.OeeProLive, :index, "/oee-pro"}}
end
```

```elixir
# 호스트 open_mes/mix.exs — 유일한 편집은 이 한 줄
{:my_mes_oee_pro, git: "..."}
```

발견된 확장은 `mix ext.list`로 한눈에 보고, `mix ext.verify`로 계약
준수(메타데이터·라우트 형태·소스 무결성)를 검증합니다. DureClaw 연동
허브를 비롯한 기존 확장도 모두 이 방식으로 결합되어 있습니다.

## 제조 AI 확장 모듈

예지보전뿐 아니라 제조 공정 전체에 다음 AI 모듈을 단계적으로 연결할 수
있도록 설계합니다.

| 공정 영역 | 확장 모듈 | 주요 기능 |
|---|---|---|
| 품질 | 비전 검사 | 외관 불량, 치수·조립, X-ray/CT 결함 후보 탐지 |
| 계측·설계 | 가상 계측·시운전 | 센서 기반 품질 예측, 디지털 트윈과 라인 검증 |
| 생산 | 공정 최적화 | 공정 변수, 수율, 에너지 사용 최적 조건 제안 |
| 물류 | 자율 물류 | AMR/AGV 경로 최적화, 비전 기반 부품 피킹 연동 |
| 운영 | 예측·스케줄링 | 수요·재고 예측, APS 작업 우선순위 재계산 |
| 설비 | 예지보전 | 이상 징후, 고장 가능성, 점검 시점 후보 제안 |
| 안전 | 작업자 안전 | 보호구, 위험구역과 위험 행동 감지 후보 |
| 지식 | 제조 LLM | 매뉴얼·작업표준 검색, 오류 대응과 작업 보조 |

이 기능들은 기본 MES 코어에 모두 내장하지 않습니다. 데이터 품질, 현장
위험도와 ROI를 검증한 뒤 독립 모듈로 도입합니다. 특히 설비 제어, 품질
판정과 작업자 안전 경보는 AI가 단독으로 확정하지 않으며 승인 정책,
fail-safe, 현장 안전 검증과 감사 로그를 요구합니다.

## 데이터 수집과 분석

별도 분석 플랫폼을 먼저 도입하지 않아도 공장이 자체 데이터를 축적하고
기본 분석을 시작할 수 있는 도구를 제공합니다.

```text
작업자 / 바코드 / CSV / Edge Connector
                    │
                    ▼
          수집 · 검증 · 중복 방지
                    │
          ┌─────────┴─────────┐
          ▼                   ▼
   MES 업무 데이터       설비 Telemetry
   PostgreSQL             확장 저장소
          │                   │
          └─────────┬─────────┘
                    ▼
       조회 · 집계 · 분석 · AI Context
```

기본 범위:

- 작업자 입력, 바코드, CSV와 인증된 HTTP API
- 수집 오류, 중복, 누락과 시간 역전 검증
- 작업지시, 공정, 불량과 LOT 데이터 구조화
- 생산량, 불량률과 공정 소요시간 집계
- CSV export와 외부 분석용 API

고빈도 설비 데이터에는 Broadway를 수집 처리 계층으로 사용할 수 있습니다.
Broadway 자체를 분석 엔진으로 사용하지 않고, 검증·배압·배치·재시도와
실패 격리를 담당하게 합니다.

## 아키텍처

```text
Browser / Tablet
       │
       ▼
   Web / API
       │
       ├── MES Core
       ├── Background Jobs
       ├── Audit Log
       └── Event Outbox
              │
              ▼
          PostgreSQL

PLC / Sensor / Equipment
       │
       ▼
 Edge Connector ── HTTP / MQTT ── Ingestion
                                      │
                         Broadway Extension (optional)
                                      │
                         Telemetry Store (optional)
```

설비 데이터는 생산실적으로 바로 확정하지 않습니다. 먼저 후보 이벤트로
저장하고 작업지시, 공정, 작업자와 LOT의 관계를 검증한 뒤 반영합니다.

자세한 내용:

- [시스템 아키텍처](docs/system-architecture.md)
- [도메인 모델](docs/domain-model.md)
- [IoT 연결 전략](docs/iot-connectivity-open-source-strategy.md)
- [AI Native Architecture](docs/ai-native-architecture.md)

## AI 원칙

AI는 생산 데이터를 임의로 변경하는 운영자가 아닙니다.

| 단계 | 허용 범위 |
|---|---|
| Read | 권한이 적용된 생산 현황과 LOT 이력 조회 |
| Suggest | 이상 징후, 불량 패턴과 확인 항목 제안 |
| Approve | 권한 있는 사용자가 제안을 검토하고 승인 |
| Execute | 승인된 명시적 액션만 실행하고 감사 로그 기록 |

AI는 데이터베이스를 직접 조회하지 않고 AI Context API를 사용합니다.
생산실적, LOT 소비와 불량 기록은 AI가 직접 삭제할 수 없습니다.

## API로 만드는 나만의 에이전트 · 단일 진실 공급원(SSOT)

Open MES Korea는 **REST API로 열려 있습니다.** 각자 자기 규칙의 에이전트를 만들어
작업지시를 조회하고, 직접 수정·변경·조정할 수 있습니다. BOM·작업지시 생성 같은 반복 과정을
에이전트에게 맡기되, 진실은 한 곳에 모읍니다. 핵심 규칙은 하나입니다.

> **모든 쓰기에는 `X-Actor-Id`가 필수이며, 그 값이 그대로 AuditLog에 남습니다.**

사람이 UI로 바꾸든 에이전트가 API로 바꾸든, "누가·언제·무엇을·어떻게(before→after)" 바꿨는지가
**AuditLog + Event Outbox + PostgreSQL** 한 곳에 축적됩니다. 이것이 **단일 진실 공급원(SSOT)** 입니다.

| 기능 | 무엇을 보장하나 |
|---|---|
| **감사(AuditLog)** | 모든 쓰기를 actor·action·before·after로 같은 트랜잭션에 기록 — 역추적 가능 |
| **이벤트 로그(Event Outbox)** | 상태 변경을 표준 이벤트로 발행 — 외부 연동·재처리의 기준 |
| **이력성** | 생산실적·LOT·불량은 수정 대신 정정 이력 — 과거가 지워지지 않음 |
| **백업·이식성** | 진실이 PostgreSQL 한 곳 → 표준 pg 백업/스냅샷 + CSV·API로 반출, 특정 제품 비종속 |

에이전트를 아무리 많이 붙여도 진실은 흩어지지 않습니다. 상태 머신과 actor 강제가
위험한 변경(임의 전이·무단 삭제)을 막습니다.

**바로 실행되는 예시:** [`examples/agents/work_order_agent.py`](examples/agents/) — 외부 의존성 없이
작업지시를 조회하고 `X-Actor-Id`로 상태를 전이한 뒤, 그 변경이 감사 로그에 남는 것까지 보여줍니다.

```bash
BASE_URL=https://openmes-demo.fly.dev ACTOR=agent-release-bot python3 examples/agents/work_order_agent.py
```

라이브 데모: **https://openmes-demo.fly.dev** (공개 · 매일 초기화)

## 프로젝트 상태

| 영역 | 상태 |
|---|---|
| 비전과 MVP 범위 | 문서화 완료 |
| 도메인 모델 | 초안 완료 |
| 시스템 및 AI 아키텍처 | 초안 완료 |
| 제조사 도입 가이드 | 초안 완료 |
| 애플리케이션 스캐폴딩 | 진행 중 |
| MES Core | 초기 구현 |
| 확장 결합 모델(코어 수정 0) | 구현·검증 |
| LOT 추적 | 계획 |
| 데이터 수집·분석 | 계획 |
| 다국어 UI | 계획 |
| 운영 릴리스 | 미출시 |

현재 상태는 [로드맵](docs/roadmap.md)에서 관리합니다.

## 시작하기

현재는 실행 가능한 공식 릴리스가 없습니다. 프로젝트를 검토하려면 다음
문서를 순서대로 읽어 주세요.

1. [프로젝트 비전](docs/vision.md)
2. [MVP 범위](docs/mvp-scope.md)
3. [도메인 모델](docs/domain-model.md)
4. [시스템 아키텍처](docs/system-architecture.md)
5. [기여 가이드](CONTRIBUTING.md)

설치 명령과 Docker Compose는 첫 실행 가능한 스캐폴딩이 검증된 뒤 이
섹션에 추가합니다.

## 도입 검토

제조사는 기능 목록보다 현장 준비 상태를 먼저 확인해야 합니다.

- [도입 적합성 체크리스트](docs/adoption/fit-checklist.md)
- [현장 업무 조사표](docs/adoption/factory-discovery-questionnaire.md)
- [데이터 준비 체크리스트](docs/adoption/data-readiness-checklist.md)
- [IoT/설비 연결 점검표](docs/adoption/iot-connectivity-checklist.md)
- [도입 의사결정 기준](docs/adoption/adoption-decision-guide.md)
- [도입 리스크와 대응](docs/adoption/risks-and-mitigations.md)

한 제품군, 한 생산라인과 대표 LOT 흐름으로 시작하는 PoC를 권장합니다.

LLM과 함께 도입 준비도를 점검하려면 공개 사이트의
[기술도입 검증 프롬프트](https://openmeskorea.org/#adoption-prompt)를
사용할 수 있습니다. 프로젝트를 LLM이 이해할 수 있도록
[`llms.txt`](https://openmeskorea.org/llms.txt)도 제공합니다.

## 로드맵

- [x] Phase 0: 비전, 범위와 아키텍처
- [ ] Phase 1: MES Core
- [ ] Phase 2: LOT Traceability
- [ ] Phase 3: Shop Floor UX
- [ ] Phase 4: Data Collection & Basic Analytics
- [ ] Phase 5: AI Read-only & Decision Support
- [ ] Phase 6: Integrations & Extensions

범위와 순서는 실제 구현 및 현장 검증 결과에 따라 조정됩니다.

## 기여하기

현재 가장 필요한 참여:

- 제조 현장의 용어와 예외 흐름 검토
- Elixir/Phoenix, PostgreSQL 기반 핵심 기능 구현
- 작업자용 태블릿 UX
- LOT, 품질과 설비 연동 경험 공유
- 영어, 일본어, 중국어 및 기타 언어 번역
- 테스트, 보안, 성능과 장애 복구 검증

기여 전 [CONTRIBUTING.md](CONTRIBUTING.md)를 확인해 주세요. 큰 기능은
코드를 작성하기 전에 코어에 포함할지 확장으로 분리할지 먼저 논의합니다.

## 비목표

초기 단계에서는 다음을 목표로 하지 않습니다.

- ERP의 회계, 인사, 구매와 영업 전체 기능 대체
- 모든 업종과 PLC 드라이버를 코어에 내장
- 첫 버전부터 고급 APS와 완전 자동화 제공
- AI가 승인 없이 생산 데이터를 변경
- 검증되지 않은 기능을 운영 가능하다고 홍보

## 문서

| 문서 | 설명 |
|---|---|
| [Vision](docs/vision.md) | 프로젝트 원칙과 비목표 |
| [MVP Scope](docs/mvp-scope.md) | 첫 제품 범위 |
| [Domain Model](docs/domain-model.md) | 핵심 엔티티와 상태 |
| [System Architecture](docs/system-architecture.md) | 애플리케이션 구조 |
| [AI Architecture](docs/ai-native-architecture.md) | AI 권한과 승인 경계 |
| [Market Research](docs/market-research.md) | 시장과 오픈소스 분석 |
| [IoT Strategy](docs/iot-connectivity-open-source-strategy.md) | 설비 연결 전략 |
| [Adoption Guide](docs/adoption/README.md) | 제조사 도입 검토 |
| [Search & Discovery](docs/search-discovery-guide.md) | 검색엔진 등록과 저장소 발견성 운영 |
| [Domain Strategy](docs/domain-strategy.md) | 공식 도메인 선택과 연결 기준 |

## 라이선스

이 프로젝트는 [MIT 라이선스](LICENSE)로 배포됩니다.

Copyright (c) 2026 Baryon Labs

---

<div align="center">

**Start small. Trace everything. Extend deliberately.**

</div>
