# Factory Lab 포크 전체 최적화와 장애 검증

2026-12-17에 Windows x64, Python 3.12.10에서 [기준판 8273c66](https://github.com/Pyeong-an/open-mes-korea/commit/8273c66)과 [수정판 371f535](https://github.com/Pyeong-an/open-mes-korea/commit/371f535)를 비교했습니다. 대상은 개인 포크에서 추가한 `factory_lab`과 루트 안내문입니다. [측정값과 실행 파일 SHA-256](benchmarks/fork_review.json)을 함께 제공합니다.

**10개 작업의 합산 CPU 시간은 22.94초에서 16.02초로 30.2% 줄었습니다.** 가장 큰 기여는 사진을 열지 않는 주문의 비전 검사였습니다. 사람이 사진을 모두 보는 경우 검사 시간은 거의 같았습니다. 모든 작업과 모든 컴퓨터에서 같은 비율을 기대할 수는 없습니다.

## 어떤 작업이 달라졌나

| 작업 | 이전 | 이후 | 변화 |
| --- | ---: | ---: | ---: |
| 비전 검사 103개, 주문 완료까지 사진 미열람 | 392.11ms | 173.00ms | −55.9% |
| 비전 검사 103개, 모든 PNG 생성 | 325.10ms | 325.77ms | +0.2% |
| 재작업이 있는 계획 200회 비교 | 66.00ms | 8.09ms | −87.7% |
| 보류가 있는 계획 200회 비교 | 3.00ms | 2.15ms | −28.4% |
| 병렬 설비 16대와 50회 저장 | 7.81ms | 6.76ms | −13.4% |
| 센서 2만 행, 별도 고장 기록으로 경보 평가 | 54.29ms | 28.18ms | −48.1% |
| 센서 2만 행, 내장 고장 표시로 경보 평가 | 67.97ms | 35.19ms | −48.2% |
| 600초 시점의 장치 조회 한 번 | 471.80µs | 19.49µs | −95.9% |
| 센서 대기 1만 건의 상태 조회 | 544.70µs | 6.66µs | −98.8% |
| 정비 이력 1만 건의 전송 상태 조회 | 323.26µs | 2.97µs | −99.1% |
| 주문 중간 저장 한 번 | 201.00µs | 89.33µs | −55.6% |
| CSV 6천 행 임의 탐색 한 번 | 74.33µs | 32.67µs | −56.0% |

세부 시험의 범위가 서로 다릅니다. 미열람 시험은 생산·검사·주문 완료가 포함됩니다. 모든 PNG 생성 시험은 첫 요청의 재생성 비용까지 포함한 카메라 계산만 측정합니다. 각 행에서 같은 입력의 이전·이후만 비교하세요. 사진을 안 보는 동안에는 판정에 쓰는 픽셀만 계산하고 불량 사진은 바로 생성합니다. 최근 사진을 요청하면 다음 세 제품까지 미리 준비합니다. 103개 제품의 판정과 PNG를 풀어 얻은 픽셀은 모두 같았습니다.

계획 비교에서는 같은 불량과 재검사 결과를 갖는 경우 계산을 공유합니다. 장치는 그래프 이력을 제외한 최신 값만 받아 응답 본문이 12,379B에서 409B로 줄었습니다. 장치 조회에는 네트워크 전송이 빠지고, 브라우저의 임의 탐색에는 CSV 해석과 화면 출력 시간이 빠집니다. 6천 행을 불러온 뒤 임의 위치 300개씩 7번 이동했습니다.

## 메모리와 파일 크기

| 측정 대상 | 이전 | 이후 |
| --- | ---: | ---: |
| 장치 응답 생성 중 Python 할당 최고치 | 147,849B | 4,093B |
| 주문 중간 저장 최고치 | 172,364B | 70,636B |
| 314개 카메라 표본을 포함한 저장 검증 최고치 | 189,788B | 50,138B |
| 외부 고장 기록을 쓰는 경보 평가 최고치 | 347,341B | 58,270B |
| 모든 PNG 생성 시험 최고치 | 357,875B | 116,146B |
| 6천 행 CSV 해석 최고치 | 3,490,962B | 3,261,450B |
| 재작업 계획 비교 최고치 | 54,476B | 57,030B |
| 병렬 설비 16대와 저장 시험 최고치 | 76,281B | 78,101B |
| Windows 서버 프로세스 최대 작업 집합 | 34,062,336B | 34,111,488B |
| 3D 포함 고압축 실행 파일 | 188,968B | 191,205B |
| Lite 고압축 실행 파일 | 150,452B | 152,689B |

일부 작업의 임시 할당량이 줄어도 서버 전체의 최대 상주 메모리는 거의 그대로였습니다. Windows 행은 새 서버에서 생산, 1만 개 추적과 CSV 6천 행 재생까지 실행한 5회 중앙값입니다. 브라우저·DB·GPU는 제외됩니다. 다른 메모리 행은 `tracemalloc`으로 본 작업별 Python 할당입니다. 오류 처리와 재시도, 화면 갱신 로직 등을 포함한 고압축판은 두 종류 모두 2,237B 늘었습니다. 표준 압축판은 3D 214,148B, Lite 167,542B입니다.

## 측정 편차와 해석

- 3D 포함 실행 파일 두 개를 교대 실행하고, 두 번째에는 시작 순서를 뒤집었습니다. CPU 시간은 작업당 16회씩 두 차례의 프로세스 CPU 합계입니다. 출력은 10개 전부 두 차례 모두 동일한 SHA-256이었습니다. 해시 계산은 측정에서 뺐습니다.
- 10개 중 검사 외 9개 작업의 경과 시간 변화는 와셔 1만 개 +4.8%, 센서 1,200초 +2.8%, 병렬 1,200개 +2.4%, 주문 6건 일정 +1.7%, 설계 1천 회 +0.9%, 프레스 1천 개 −0.4%, 카메라 100개 −0.6%, 1년 입고 지연 −2.8%, 공용 운반차 800개 −3.1%였습니다. 와셔 시험은 실행 순서에 따라 증감 방향도 바뀌었습니다.
- 표의 경과 시간은 각 시험의 중앙값입니다. 두 차례가 있는 항목은 각 중앙값의 평균입니다. 별도 계획과 저장 시험은 이전·이후·이후·이전 순서로 실행했습니다. 사진을 모두 만드는 경우 첫 시험은 3.3% 느려졌고 두 번째는 2.9% 빨라졌습니다.

## 확인한 오류와 재발 방지

- 정비 권고를 낸 뒤 같은 시각의 센서값이 없어지거나 교체돼도 이전 판정이 유효할 수 있었습니다. 현재 측정값·시각·단위와 모델이 본 표본을 대조합니다. 불일치하면 승인을 차단하고 화면에도 판단 보류 사유를 표시합니다.
- 탭을 바꾸거나 파일을 교체한 뒤 늦게 도착한 응답이 현재 화면과 섞이는 경우를 막았습니다. 정비 정보 재조회가 실패하면 다시 시도할 수 있습니다. 설계 창을 닫아도 입력한 수량은 보존합니다.
- 잘린 MES 확인 응답, 참·거짓과 수량의 혼동, 중복 JSON 키, 유한하지 않은 수치를 검사합니다. 장애 후 재전송하더라도 유효한 응답을 확인해야 완료 처리합니다.
- 대기 건수를 매번 다시 세던 부분을 SQLite 임시 집계로 바꿨습니다. 첫 조회가 포함된 트랜잭션이 취소되면 집계도 사라지는 문제를 재현하고 고쳤습니다. 저장 취소·재시도·재시작을 섞은 1,200회에서 직접 조회한 건수와 일치했습니다.
- 검사 좌표를 복사해 화면에서 원본을 바꿀 수 없도록 했습니다. 좌표가 없는 합성 기록도 제품 번호로 사진과 표시를 복구합니다. 이번 지연 생성 방식은 고정 시드로 재현할 수 있는 합성 카메라 전용입니다.

## 장애를 넣어 확인한 범위

| 영역 | 실행 결과 |
| --- | --- |
| 정적 검사와 자동 시험 | Ruff 통과. 기본 249개, 산업 자료 81개, 장치 3개 통과 |
| 입력과 경합 | 로컬 읽기 요청 3,680개 변형에서 예외와 상태 변경 없음. 동시 주문 시작 12건 중 1건만 처리 |
| 계획과 경보 | 공장 설계 680개에서 계산 재사용 유무에 따른 결과 일치. 경보 평가 160개에서 이전 버전과 일치 |
| MES와 DB | 응답 유실 후 중단·복구. 410초, 센서값 6,150개, 양품 100개, 불량 3개, 주문 결과 1건. 별도 150초 중단 시험도 통과 |
| 정비와 추적 | 동시 승인과 강제 종료 후 14개 정비 변경 이력 일치. 별도 원료 3개 LOT와 분할 출하 2건의 양방향 추적 통과 |
| 3D 동기화 | 설계 7개 × 끔·켬·중간 전환. 총 15,831초의 상태를 1초씩 출하까지 대조. 동일 시각 수정, 응답 순서 역전, 재연결 및 WebGL 손실·복구 통과 |
| 공정 기록 및 내보내기 | [DASCEN-LF 검증](TWIN_REVIEW.md) 6개 CSV의 4,772개 이벤트를 양방향으로 9,544회 탐색. 지점 상태 121,210개 일치. GLB 4개를 Three.js에서 읽고 Khronos 검사에서 오류·경고 0건 |
| 브라우저 자원 | Edge에서 90초 연속 실행 후 50회 3D 전환. WebGL 자원 24개와 리스너 98개 유지. GC 이후 제거한 캔버스 0개 잔존. 3D 및 Lite에서 화면 지연·재시도 검사 통과 |

시험에는 로컬 Windows PC와 Docker 시험용 MES, 가상 장치의 MQTT·OPC UA·Modbus TCP를 사용했습니다. 실제 공장 설비, 장기간 연속 운전과 운영망은 검증 범위 밖입니다. 공개 로그 비교로 실제 공장의 물리 동작이나 예지보전 정확도를 보증할 수 없습니다. 모의 장치 시험 중 amqtt 0.12.2의 `acl` 사용 중단 예고와 OPC UA 세션 시간 조정 경고가 있었습니다.

## 재현 방법

저장소 루트에서 [고압축 도구](SIZE.md)와 [브라우저·MES 검증 환경](TWIN_CHECKS.md)을 준비합니다. 비교용 소스는 신뢰할 수 있는 `8273c66` 트리를 `../baseline`에 두고 각 빌드 출력은 새 경로로 지정합니다. 브라우저의 이전 재생 스크립트를 불러오려면 해당 커밋의 Git 이력도 필요합니다.

```powershell
$old = "../before-3D.pyz"
$new = "../after-3D.pyz"
$esbuild = "../factory-build/node_modules/@esbuild/win32-x64/esbuild.exe"
uv run --no-project --python 3.12 --with zopfli==0.2.3.post1 python -B ../baseline/factory_lab/build_lite.py --esbuild $esbuild --zopfli --pack-web --twin --output $old
uv run --no-project --python 3.12 --with zopfli==0.2.3.post1 python -B factory_lab/build_lite.py --esbuild $esbuild --zopfli --pack-web --twin --output $new
python -B -X utf8 factory_lab/benchmark_cpu.py --baseline $old --candidate $new --runs 16 --alternate
python -B -X utf8 factory_lab/benchmark_cpu.py --baseline $new --candidate $old --runs 16 --alternate
python -B -X utf8 factory_lab/benchmark_memory.py --baseline $old --candidate $new --runs 5
python -B -X utf8 factory_lab/benchmark_windows.py --baseline $old --candidate $new --runs 5
foreach ($file in @($old,$new,$new,$old)) {
    python -B -I -X utf8 factory_lab/benchmark_delivery.py --lab $file --rounds 9
    python -B -I -X utf8 factory_lab/benchmark_planning.py --lab $file --runs 7
}
python -B -X utf8 factory_lab/benchmark_signals.py --baseline ../baseline/factory_lab
python -B -X utf8 factory_lab/verify_ui_stress.py --entry $new --baseline
python -B -X utf8 -m unittest discover -s factory_lab
python -B -X utf8 -m unittest discover -s factory_lab/industrial
uv run --no-project --python 3.12 --with-requirements factory_lab/devices/requirements.txt python -B -X utf8 factory_lab/devices/test_devices.py
python -B -X utf8 factory_lab/verify_twin_studio.py --entry $new --through-ship
python -B -X utf8 factory_lab/verify_twin_browser.py --entry $new --seconds 90 --cycles 50
```

`--twin`을 빼면 Lite를 빌드합니다. 신호 시험은 두 번 실행했습니다. [전체 3D 검사 명령](TWIN_CHECKS.md)과 [공개 로그 및 GLB 검증](TWIN_REVIEW.md)을 함께 참고하세요. 아래 명령은 전용 로컬 MES에 새 시험 주문과 이력을 남깁니다.

```powershell
python -B -X utf8 factory_lab/verify_twin_mes.py --entry $new --port 4100
python -B -X utf8 factory_lab/verify_maintenance_server.py --port 4100
foreach ($name in @("mes","order","maintenance","recovery","trace")) {
    python -B -X utf8 "factory_lab/verify_$name.py"
}
```
