# 3D 디지털 트윈 후속 검증

2026-12-17 · [실행 안내](TWIN.md) · [최초 22개 항목](TWIN_CHECKS.md) · [실행 코드 af4baa7](https://github.com/Pyeong-an/open-mes-korea/commit/af4baa7) · [측정 원자료와 SHA-256](benchmarks/twin_review.json)

검증 대상은 가상 생산 엔진과 연결된 3D 화면입니다. 공개 로그에서는 사건의 재생 정확도를, 가상 주문에서는 설비 상태와 생산 수량의 일관성을 확인했습니다. 실제 공장의 설비 치수, 이동 시간, 센서 매핑은 현장 대조가 필요합니다.

## 무엇이 달라졌나요?

| 발견한 문제 | 변경한 동작과 검증 근거 |
| --- | --- |
| 동시에 일어난 것으로 기록된 사건이 여럿이면 마지막 지점만 보임 | 원본 순서로 한 건씩 탐색하고 같은 시각의 첫 건·끝 건을 찾습니다. 해당 시각의 현재 행까지 나온 모든 지점을 강조합니다. [공개 로그 대조 결과](industrial/twin_replay_audit.json) |
| 가상 시계와 실제 표본 시각을 구별하기 어려움 | 109초에 106초 표본이 들어오는 경우를 포함해 누락·고정·범위·단위·중복·공백·역전 7종의 판정 보류를 확인했습니다. [시각과 동기화 시험](verify_twin_sync.py) |
| 다른 탭에서 같은 초에 내린 결정과 이전 기록이 섞일 수 있음 | 탭에는 변경 사실만 알립니다. 서버 응답의 실행·버전·시각 순서를 다시 확인합니다. 정비 결정, 설계 초안 보존, 지연된 응답과 재시도를 시험했습니다. [회귀 시험](verify_twin_sync.py) |
| 병렬 설비와 선반에 선택한 호기가 가려지거나 라벨이 겹침 | 선택과 고장 경고를 우선 표시합니다. 설비와 선반을 감싸는 상자로 가림을 근사합니다. 48대 모두 따라간 뒤 중앙 클릭으로 같은 호기를 선택했고 휠과 터치 확대 기준점도 확인했습니다. [그래픽 시험](verify_twin_graphics.py) |
| 품목이 바뀌는 순간, 이전 부품을 새 부품과 이어서 그릴 수 있음 | 동일 부품·작업 주기 안에서만 자세를 보간합니다. 운반차의 적재·공차 단계가 바뀔 때는 해당 표본 위치를 적용합니다. [모델과 카메라](static/twin-gl.js) |
| 직선 주행이 다른 공정 칸을 통과하거나 교차해도 원인을 알기 어려움 | 구간별 편도 초와 교차·겹침 상대를 표시합니다. 257개 배치, 1,910개 구간을 Python 엔진 및 별도 기하 계산과 대조했습니다. [구간 검사](verify_twin_export.py) |
| 다른 도구에서 한 시점의 호기와 상태를 확인하기 어려움 | 브라우저에서 전체 장면을 GLB로 저장합니다. 4개 파일 모두 Khronos 검사 오류·경고 0건입니다. Three.js로 다시 열어 회전·배율, 81초 표본, 48대의 개별 위치, CSV 행을 확인했습니다. [외부 리더 시험](verify_twin_glb.cjs) |

## 공개 근거와 한계

- [Lugaresi 등, 제조 디지털 트윈의 온라인 검증](https://re.public.polimi.it/handle/11311/1262499)에서 다룬 사건 시퀀스 대조를 참고했습니다. [TUM의 DASCEN-LF](https://github.com/iwb/ce-dascen-lf-data#data-quality-considerations) 원본 6개, 4,772건 중 2,364건이 같은 시각 1,041묶음에 속하며 1,039묶음은 지점이 둘 이상입니다. [독립 판독기](industrial/twin_replay_audit.py)로 앞뒤 9,544번 탐색하고 121,210개 지점 상태를 대조했습니다. 화면과 WebGL 입력에서 불일치 0건입니다. 원자료에 중복·시각 보정 가능성이 있어 원본 행 순서가 실제 작업 순서를 증명하지는 않습니다.
- [OPC UA DataValue](https://reference.opcfoundation.org/specs/OPC-10000-4/7.11)의 표본 시각·서버 시각·품질 구분과 [Eclipse Ditto 변경 알림](https://eclipse.dev/ditto/basic-changenotifications.html)을 참고했습니다. 이 구현의 서버 확인은 브라우저 수신 시각입니다. 탭 알림은 같은 브라우저와 출처 범위에서 동작합니다.
- [Three.js의 라벨 가림 예제](https://threejs.org/manual/pages/align-html-elements-to-3d.html)와 [커뮤니티의 가림·깜빡임 논의](https://discourse.threejs.org/t/dreis-html-elements-flicker/63215)를 참고해 시점·라벨·클릭 일치를 점검했습니다. 화면 밖 동적 모델을 제외하고 상세도가 유지되는 확대에서는 고정 그림자를 재사용합니다. 48대 시험의 추적 장면에서는 6대가 표시 범위에 있었고, 같은 상세도로 4회 확대할 때 그림자 재생성은 0회였습니다.
- [realvirtual-WEB](https://github.com/game4automation/realvirtual-WEB)의 로컬 GLB 불러오기 사례를 검토했습니다. [glTF 2.0](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html)의 단위와 좌표계를 따르고 설비 상태는 응용 프로그램용 부가 속성에 둡니다. 내보낸 예시 형상은 시각화에 사용하세요. 한 거리로 맞춘 전체 배율은 실측 CAD나 차량 충돌 검증에 쓸 수 없습니다.
- [무인운반차 경로 검증 연구](https://www.mdpi.com/2076-3417/12/7/3397), [KIT 물류 배치 72건](https://publikationen.bibliothek.kit.edu/en/1000161985), [AGV 도입 전후 비교 표 3](https://www.astesj.com/v05/i02/p31/)을 확인했습니다. 교대 평균으로 개별 운행의 대기 시간을 복원할 수 없습니다. [현장용 요약 도구](industrial/TWIN_TRAVEL.md)는 운행별 예상과 실측을 현장 안에서 대조합니다. 기존 [호기·시각 확인 #6](https://github.com/Pyeong-an/open-mes-korea/issues/6)에 이어 이번에는 [적재·공차 운반과 대기 #7](https://github.com/Pyeong-an/open-mes-korea/issues/7)만 추가했습니다.

## 결과와 비용

아래는 3D 성능 개선 전의 결과입니다. [같은 주문을 사용한 최적화 전후 비교](TWIN_OPTIMIZATION.md)에 새 실행 파일의 크기와 측정값을 정리했습니다.

| 환경 | 내부 해상도 | 평균 fps | 프레임 시간 p95 |
| --- | --- | ---: | ---: |
| Intel Arc 130V, 3대 | 1920×1080 | 60.00 | 16.8ms |
| Intel Arc 130V, 절전 48대 | 989×556 | 60.00 | 16.8ms |
| SwiftShader, 3대 | 894×503 | 42.05 | 33.4ms |
| SwiftShader, 절전 48대 | 822×462 | 21.44 | 50.1ms |

Windows 11, Core Ultra 5 228V, Edge 159에서 표시 영역을 1920×1080으로 고정하고 [렌더러](verify_twin_fps.py)를 1.5초 예열 후 장면별로 6초 측정했습니다. 소프트웨어 렌더링과 절전 모드는 내부 해상도를 낮춥니다. 이 수치는 이 PC의 한 차례 측정값입니다.

- [화면 전환 시험](verify_twin_browser.py)에서 90초 연속 가동 후 50번 왕복했습니다. 렌더러 자원 22개, 이벤트 리스너 99개를 유지했습니다. 해제 대상 캔버스가 남지 않았고 명령 전송은 0회였습니다. JS 힙은 처음 2.42MB, 90초에 2.89MB, 전환 후 3.78MB였습니다. 장기 메모리 상한까지 확인한 결과는 아닙니다. 최초 버전의 장시간 측정은 [이전 기록](TWIN_CHECKS.md)에 있습니다.
- [7개 주문](verify_twin_studio.py)을 경량·3D·중간 전환으로 출하까지 실행했습니다. 매초 별도 Plant 계산과 대조한 15,831개 시점이 일치했습니다. [로컬 Docker MES 시험](verify_twin_mes.py)은 수신 확인을 한 번 누락하고 재시작한 뒤 주문 한 건, 양품 100개, 불량 17·52·88번, 410초의 측정값 6,150개가 일치했습니다.
- 기본 225개, 산업 자료 81개, 장치 2개로 총 308개 시험과 Ruff 검사를 통과했습니다. 브라우저 및 Docker 검사는 별도입니다.
- [기록 조회](verify_twin_size.py) 전후 임시 DB의 크기와 변경 횟수는 같았습니다. Python 추가 할당 최고값은 410장면 검사 1.47MB, 211장면 정비 0.90MB, 175장면 설계 4.87MB입니다.
- [최초 버전](TWIN_CHECKS.md) 대비 최종 고압축 파일은 3D판 7,508B, 경량판 719B 커졌습니다. 파일을 여는 데 필요한 의존성은 늘지 않았습니다. 3D 모듈 7개는 경량판에서 제외합니다.

| 빌드 | 표준 | 고압축 |
| --- | ---: | ---: |
| 경량 | 175,164B | 162,556B |
| 3D 포함 | 221,755B | 203,009B |

측정 원자료는 전체 시험에 사용한 `af4baa7` 기준입니다. 마지막에 저장 창의 체크박스 크기와 구간 번호의 CSS를 조정해 고압축 3D 파일이 35B 커졌습니다. 최종 파일의 해시와 재검증 결과는 같은 JSON의 `final` 항목에 구분했습니다.

## 재현하기

[기본 시험 및 빌드 방법](TWIN_CHECKS.md)을 따라 고압축판을 준비합니다. 저장소 루트에서 아래 명령을 실행하세요. 공개 로그는 [재생 안내](REPLAY.md)에서 지정한 원본 6개입니다. GLB 검사는 검증 전용 별도 디렉터리에 Node.js 패키지를 설치합니다. 검증 파일을 덮어쓰지 않도록 새 출력 디렉터리를 사용하세요.

```powershell
$full = "../Factory-Lab-3D.pyz"
python -B -X utf8 factory_lab/verify_twin_graphics.py --entry $full
python -B -X utf8 factory_lab/verify_twin_sync.py --entry $full
python -B -X utf8 factory_lab/verify_twin_studio.py --entry $full --through-ship
python -B -X utf8 factory_lab/industrial/twin_replay_audit.py ../dascen-lf --entry $full
python -B -X utf8 factory_lab/verify_twin_browser.py --entry $full --seconds 90 --cycles 50
npm install --prefix ../glb-check --no-save --ignore-scripts gltf-validator@2.0.0-dev.3.10 three@0.180.0
python -B -X utf8 factory_lab/verify_twin_export.py --entry $full --output ../glb-check/scenes
node factory_lab/verify_twin_glb.cjs ../glb-check/scenes
```

[Khronos glTF Validator](https://github.com/KhronosGroup/glTF-Validator)로 형식을 검사하고 [Three.js GLTFLoader](https://github.com/mrdoob/three.js/blob/r180/examples/jsm/loaders/GLTFLoader.js)로 파일을 다시 읽습니다. 파일은 외부 서비스로 전송되지 않습니다.
