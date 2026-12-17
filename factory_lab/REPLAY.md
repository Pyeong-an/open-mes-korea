# 공정 기록 재생과 가상 설비 읽기

공장 설계 화면에서는 CSV를 시간순으로 재생할 수 있습니다. 별도의 선택 도구에서는 고정된 비전 검사 라인의 합성 센서를 MQTT, OPC UA, Modbus TCP로 읽을 수 있습니다. 두 기능은 서로 독립적입니다. 모든 명령은 저장소 루트에서 실행합니다.

## 외부 패키지 없이 기록 재생하기

1. `python factory_lab/server.py`로 실행한 [공장 설계](http://127.0.0.1:8765/studio)에서 공정 기록 재생 창을 엽니다. 합성 예시 40건을 바로 볼 수 있습니다.
2. **재생**으로 시작하고 **이전 건**·**다음 건** 또는 슬라이더로 이동합니다. 지점 앞뒤 이벤트를 확인할 때 **검토 사유 → 다음 찾기**로 해당 기록까지 이동할 수 있습니다. 재생 창을 닫거나 다른 탭으로 전환하면 재생이 멈춥니다.
   같은 시각의 기록은 원본 순서로 묶습니다. 첫 건과 끝 건을 오가거나 필터에서 같은 시각을 찾을 수 있습니다. 3D 화면은 해당 시각에 이미 지나온 행의 지점도 강조합니다. 실제 작업의 선후 관계를 추정하지 않습니다. [원본 6개 양방향 대조 결과](industrial/twin_replay_audit.json)
3. 공개 실습 공장 자료를 시험하려면 다음 명령을 실행하고 **CSV 열기**로 `scenario_03_data_raw.csv` 등 한 파일을 선택합니다.

```sh
python factory_lab/replay.py --download ../dascen-lf
```

이 명령은 [뮌헨공대 공개 연구 자료 6개](https://github.com/iwb/ce-dascen-lf-data/tree/ab8f9fec35f3c210fcc248829944074b046dbe32/scenarios)만 내려받습니다. 고정한 버전의 SHA-256과 일치해야 저장하며 이미 있는 파일도 검증합니다. 브라우저에서 불러온 CSV가 원본과 일치하면 시나리오 번호가 표시됩니다. 변환·편집한 파일은 파일명으로 표시됩니다. 파일 내용은 로컬 서버에서 메모리로 처리되며 별도 DB나 MES에 기록하지 않습니다.

| 시나리오 | 기록 | 파일 순서에서 직전 행보다 시각이 이른 건 |
| --- | ---: | ---: |
| 01 | 477 | 27 |
| 02 | 723 | 59 |
| 03 | 1,235 | 102 |
| 04 | 788 | 64 |
| 05 | 986 | 87 |
| 06 | 563 | 31 |
| 합계 | 4,772 | 370 |

생성 700건, 진입 2,022건, 이탈 2,050건은 이벤트 수입니다. 진입과 이탈 수의 차이를 유실 수량으로 단정하지 마세요. 자료는 장난감 자동차를 분해하는 실습에서 측정했고 연구진은 최종 버퍼 이후의 운반 시간이 신뢰하기 어렵다고 명시했습니다. 실제 출하 시간 예측에 쓰지 마세요.

### 입력과 해석

UTF-8 CSV 한 개, 640 KiB 이하, 최대 6,000행이 지원됩니다. 각 열은 128자 이내입니다. API는 `POST /api/replay`에 `{"action":"sample"}` 또는 `{"action":"parse","csv":"..."}`를 받습니다.

```csv
fauf,materialnummer,menge,arbeitsstation,eventtyp,zustand,zeitstempel,tag_id
PO-01,Part-A,1,WS-01,Entry,예시,2025-01-07 08:00:01.69+09,Tag-1
PO-01,Part-A,1,WS-01,Exit,예시,2025-01-07 08:00:05+09,Tag-1
```

- 먼저 원본 행 번호와 시각 역행 여부를 기록한 뒤 시간대에 맞게 정렬합니다. 동시각에는 원래 순서를 유지합니다. **긴 간격 10초로 줄이기**는 재생 간격에만 적용되며 원본 시각은 유지됩니다.
- 주문, 부품, 태그, 지점이 같은 진입과 이탈을 짝지어 봅니다. 연속 진입, 짝이 없는 진입·이탈, 완전히 같은 행의 반복, 시험 주문 표기와 수량 0을 검토 대상으로 표시합니다. 같은 행을 두 번 짝짓지 않으며 원본은 모두 표시합니다.
- 생성 직후의 이탈과 파일 정렬 순서도 검토 표시의 원인일 수 있습니다. 원본에만 기본 주문 표기 `PO-01`~`PO-10` 바깥인 `PO-41`도 표시합니다. 시험 주문과 이 기록의 삭제·통합은 자동으로 수행하지 않습니다.

자료 출처는 Patrick Jordan 외, Technical University of Munich, iwb의 [DASCEN-LF](https://doi.org/10.5281/zenodo.23282222)와 [관련 논문](https://doi.org/10.1016/j.procir.2025.03.040)입니다. [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)에 따라 내려받은 원본은 유지하고 재생 화면에 정렬 및 검토 표시를 추가합니다. 원본은 배포 파일에 포함하지 않습니다.

## 가상 설비 통신 시험

이 선택 도구는 Python 3.12에서 시험했습니다. 독립 실험용 비전 검사 라인을 먼저 열고 별도 터미널에서 통신 도구를 실행하세요. 예시 포트 8766은 기존 미리보기와 나눠 쓰기 위한 것입니다. PowerShell 기준입니다.

```powershell
python factory_lab/server.py --port 8766
```

```powershell
python -m venv ../lab-devices
../lab-devices/Scripts/python.exe -m pip install -r factory_lab/devices/requirements.txt
../lab-devices/Scripts/python.exe factory_lab/devices/bridge.py --source 8766
```

브리지와 모든 가상 장치는 이 PC의 `127.0.0.1`에서만 실행됩니다. [비전 검사 라인](http://127.0.0.1:8766/)에서 모의 작업과 마모를 실험해 보세요. 기본 1초마다 `GET /api/state?device=1`로 장치에 필요한 최신 값만 조회하므로 브라우저를 닫아도 조회가 이어집니다. 중지할 때는 브리지 터미널에서 Ctrl+C를 누르세요. 원본 서버와 연결이 끊기면 마지막 값을 유지하고 `online=false`를 보냅니다. 배속이 높으면 중간 센서값은 생략될 수 있습니다. 실제 장비로 명령을 보내지 않습니다.

| 방식 | 로컬 연결 | 읽을 값 |
| --- | --- | --- |
| MQTT | `127.0.0.1:18883` | 내장 브로커에 익명으로 연결해 `factory-lab/simulated/line` 구독. JSON, QoS 0 |
| OPC UA | `opc.tcp://127.0.0.1:14840/factory-lab/` | 익명 로컬 시험. 네임스페이스 URI `urn:factory-lab:simulated`, `SimulatedLine` 아래 `snapshot` JSON 또는 `PRESS-02.score` 등 개별 변수 |
| Modbus TCP | `127.0.0.1:15020` | 장치 1, 입력 레지스터 읽기(04), 주소 0부터 24개 |

MQTT와 OPC UA의 `snapshot`에는 `run_id`, `tick`, `produced`, `paused`, `online`, `simulated`, `stations`가 있습니다. 설비 키는 `FEED-01`, `PRESS-02`, `PACK-03`입니다. 한 시점의 값이 필요할 때는 개별 변수보다 `snapshot`을 읽으세요.

Modbus는 부호 없는 16비트 워드를 씁니다. 0은 온라인 여부, 1~2는 모의 초, 3~4는 생산 수량이며 두 워드 값은 상위 워드가 먼저입니다. 5는 일시정지 여부입니다. 각 설비는 차례로 6, 12, 18에서 시작하며 온도(°C ×100), 진동(mm/s ×1,000), 소음(dBA ×100), 전력(kW ×1,000), 이상 점수(×10), 가동 여부 순입니다. 상태는 0과 1로 표시합니다.

`--interval 0.5`로 주기를 바꾸거나 `--mqtt 0`, `--modbus 0`, `--opcua 0`으로 특정 출력을 끌 수 있습니다. 로컬 시험용이며 실제 설비 연동이나 운영망 배포를 검증하지 않았습니다. 선택 도구와 패키지는 단일 실행 파일에 포함되지 않습니다.

### 검증

```powershell
python -B -m unittest discover -s factory_lab -p test_replay.py
../lab-devices/Scripts/python.exe -B factory_lab/devices/test_devices.py -v
```

첫 테스트는 공개 자료 없이 실행됩니다. 두 번째 테스트는 임시 로컬 포트에서 가상 라인을 읽고 Paho MQTT 구독 결과, OPC UA JSON과 Modbus 레지스터를 비교합니다. 온라인·오프라인 상태를 모두 대조하며 테스트가 끝나면 서버를 닫습니다.
