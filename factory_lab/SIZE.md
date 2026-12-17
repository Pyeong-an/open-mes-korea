# Factory Lab 배포 크기와 실행 성능

[3D와 경량판의 최신 측정 및 빌드 방법](FORK_REVIEW.md)과 [앞선 3D 최적화](TWIN_OPTIMIZATION.md)를 확인하세요. 이 페이지의 표는 예지보전을 추가하기 전의 최적화 기록입니다. [정책 비교 최적화](MAINTENANCE_COST.md) 후 기본 단일 파일은 171,998바이트, 고압축 단일 파일은 159,943바이트입니다. 빌드별 크기와 SHA-256은 [측정 파일](benchmarks/maintenance_optimization.json)에 있습니다.

[기준 버전 9397623](https://github.com/Pyeong-an/open-mes-korea/commit/9397623)과 [경량 빌드 36e23d6](https://github.com/Pyeong-an/open-mes-korea/commit/36e23d6)를 비교했다. [측정값과 결과 해시](benchmarks/size.json)를 함께 제공한다.

| 산출물 | 이전 | 변경 후 | 감소율 |
| --- | ---: | ---: | ---: |
| 기본 단일 파일 | 158,630 B | 142,626 B | 10.1% |
| 고압축 단일 파일 | 158,630 B | 131,631 B | 17.0% |
| 선택형 MES 이미지, Docker `.Size` | 72,823,168 B | 27,962,454 B | 61.6% |

실행 파일은 기존처럼 Python 3.10 이상에서 동작한다. 두 빌드에 같은 36개 항목이 들어간다. 공장 설계와 생산계획, 센서·검사, CSV와 재생, 공개 실험의 요약 자료, MES 연동과 라이선스를 유지했다. Python 자체와 브라우저, 원본 연구 사진, DB, 도커 빌드 도구의 크기는 위 표에서 제외했다.

## 만들기

저장소 루트에서 표준 라이브러리만으로 빌드할 수 있다. `--source`를 추가하면 축소 전의 소스와 설명을 LF 줄바꿈으로 보관한다. 빌더는 모든 항목을 다시 읽고 원래 준비한 내용과 일치하는지 확인한 뒤 출력 파일을 교체한다.

```sh
python -B factory_lab/build_lite.py --output ../Factory-Lab.pyz
python ../Factory-Lab.pyz --port 8766
```

고압축 버전을 만들 때만 Zopfli와 esbuild를 사용한다. 아래는 Windows x64에서 npm과 uv를 쓰는 예다. 첫 명령은 플랫폼용 바이너리를 빌드 폴더에 설치한다. 다른 운영체제라면 그 환경의 esbuild 0.25.12 실행 파일 경로를 지정한다. 빌더는 설치 명령을 실행하지 않으며 인자로 받은 실행 파일만 호출한다. 신뢰하는 바이너리와 소스만 사용한다.

```powershell
npm install --prefix ../factory-build --no-save --no-package-lock --ignore-scripts "@esbuild/win32-x64@0.25.12"
$esbuild = "../factory-build/node_modules/@esbuild/win32-x64/esbuild.exe"
uv run --no-project --python 3.12 --with zopfli==0.2.3.post1 python -B factory_lab/build_lite.py --esbuild $esbuild --zopfli --output ../Factory-Lab.pyz
```

- `--pack-web`을 추가하면 종류별로 인접한 CSS, HTML, JS를 묶어 압축한다. 묶음 크기 목표는 80KiB이며 개별 파일을 쪼개지 않는다. 브라우저 요청 주소는 같다. 서버가 처음 파일을 꺼낼 때 해당 묶음을 잠시 메모리에 푼다. `--twin`, `--esbuild`, `--zopfli`와 함께 쓸 수 있다. 개별 소스 파일이 필요한 `--source`와는 함께 쓸 수 없다.
- Python 소스는 문자열과 줄 번호를 보존하고, 공백과 주석 및 실행에 사용하지 않는 설명 문자열을 줄인다. 구문 트리와 행 번호 검사를 통과한 후보만 사용한다. 축소본의 열 번호와 설명 문자열은 달라질 수 있다.
- 기본 빌드는 외부 도구 없이 화면 코드의 일부 공백과 주석을 줄인다. 고압축 빌드는 자바스크립트 축소와 CSS 공백 정리에 esbuild를 사용한다. Zopfli는 빌드 시간을 더 들여 표준 DEFLATE로 압축한다. 실행 시 임시 파일로 풀어 둘 필요가 없다.
- 측정에 사용한 고압축 파일의 SHA-256은 `0bbda5534a56ed4a59a6efafbc12dc65b1beb0f34b2030321986a4a1594434db`다. Windows와 CPython 3.12.10에서 커밋한 입력 파일 38개로 다시 빌드해 일치했다. 도구 버전과 환경에 따라 크기와 해시는 달라질 수 있다.

## 실행 파일 성능

Windows에서 기존 파일과 고압축 파일을 각각 7번 새로 기동했다. 실행 순서를 번갈아 바꿨고, 루프백 HTTP로 공장 설계와 정적 자료를 읽고 와셔 1만 개를 생산했다. 출하 이력과 합성 CSV 재생 응답을 대조했다. `--ephemeral`로 실행한 Python 서버의 중앙값이며 브라우저와 외부 MES는 포함되지 않는다.

| 시점 | 작업 집합(MiB) | 기동 이후 최대 작업 집합(MiB) | 전용 커밋 메모리(MiB) |
| --- | ---: | ---: | ---: |
| 서버 기동 직후 | 27.54 → 27.64 | 27.54 → 27.64 | 16.41 → 16.51 |
| 공장 설계 및 정적 파일 12개 조회 | 28.00 → 28.04 | 28.02 → 28.06 | 16.71 → 16.63 |
| 와셔 1만 개 생산과 출하 완료 | 28.17 → 28.18 | 28.22 → 28.20 | 16.86 → 16.93 |
| 출하 1만 건 이력 조회 | 28.33 → 28.19 | 28.93 → 28.84 | 17.38 → 17.37 |
| 공정 기록 6천 행 재생 | 31.05 → 30.90 | 32.98 → 31.96 | 20.19 → 19.91 |

공정 재생 중 HTTP 처리기가 소유한 CSV 원문의 참조를 UTF-8 변환 직후 해제한다. 같은 6천 행 요청의 Python 추가 할당 최고치는 4,206,837B에서 3,492,659B로 줄었다. 버전마다 11회씩 시간도 측정하고 시작 순서를 바꿔 두 번 비교했다. 재생 요청의 경과 시간 중앙값 평균은 46.50ms에서 48.93ms로 늘었다. 메모리는 시간과 별도로 `tracemalloc`을 사용해 측정했으며 두 차례 최고치의 평균을 바이트 단위로 반올림했다. 일반 Python 호출에서는 입력을 수정하지 않는다. SQLite의 기록 형식, WAL, 동기화 설정과 이력 보존 범위를 유지했다.

계산 10종은 버전별로 각각 64회 실행했다. 합산 프로세스 CPU 시간은 **49.08초에서 47.33초**로 3.6% 줄었다. 10종의 대표 경과 시간을 더한 값은 795.06ms에서 770.05ms로 바뀌었다. 모든 결과 해시가 같았다.

| 계산 입력 | 이전(ms) | 고압축(ms) |
| --- | ---: | ---: |
| 와셔 1만 개 | 22.239 | 22.466 |
| 프레스 150초 주기, 1천 개 | 2.309 | 2.268 |
| 공용 운반차로 800개 | 19.058 | 19.148 |
| 병렬 설비로 1,200개 | 4.578 | 4.402 |
| 합성 카메라 양품 100개 | 155.034 | 151.287 |
| 재고 소진 후 1년 대기 | 0.100 | 0.097 |
| 주문 6건의 일정 비교 | 25.703 | 25.626 |
| 두 배치 각 1천 회 | 55.120 | 55.586 |
| 센서 1,200초 | 73.227 | 73.454 |
| 이미지와 판정을 포함해 103개 검사 | 437.693 | 415.714 |

두 버전을 별도 Python 프로세스에서 준비하고 작업마다 A, B, B, A 순서로 한 번씩 실행했다. 32회씩 측정한 뒤 프로세스 시작 순서까지 뒤집어 한 번 더 실행했다. 경과 시간은 두 차례 중앙값의 평균이며, 대기와 해시 계산은 제외했다. 반복별 부하와 Windows CPU 타이머 정밀도에 따라 개별 수치는 변동한다.

검사 영상은 그림자가 닿을 수 있는 테두리 근처에서만 추가 거리 검사를 한다. 표면 반사 계산은 제곱을 재사용한다. 기존 버전과 1,231개 입력의 전체 영상·검사 영역·판정 및 데모 주문 103장의 PNG를 대조했다. 모두 일치했다. 합성 검사 외의 실사진 판정 모델은 바꾸지 않았다.

## 선택형 MES 이미지

[실험용 이미지](mes/Dockerfile)는 빌드 단계에서 네이티브 실행 파일의 디버그 구역을 덜어낸다. 같은 Debian 13 환경의 시작 명령과 연결 라이브러리, UTF-8 로캘, DNS, 시간대, 인증서 및 라이선스 안내를 별도 파일시스템으로 복사한다. Elixir 1.18.4, OTP 28, 스케줄러 2개, `nobody` 계정을 유지했다. 최종 이미지에는 패키지 관리자가 없다.

Docker Desktop에서 `docker image inspect`의 `.Size`를 비교했다. 이 환경의 `docker image ls`가 보고한 디스크 사용량은 약 279MB에서 110MB로 줄었다. 실제 추가 디스크 비용은 공유 레이어와 빌드 캐시에 따라 다르다. PostgreSQL 16 이미지와 데이터 볼륨은 그대로다.

네트워크와 DB 연결을 끈 독립 컨테이너를 버전마다 4개씩 차례로 띄워 워밍업 후 각 5회 측정했다. 아래 메모리는 각 작업 직후 Erlang VM의 전체 할당량 중앙값이다. 센서 검증과 LOT 해시 두 작업 모두 결과가 일치했다.

| 작업 | 시간 중앙값 | Erlang 메모리 중앙값 |
| --- | ---: | ---: |
| 센서 9천 행 검증과 JSON 처리 | 376.34 → 364.44ms | 53,661,324 → 53,853,220 B |
| 저장된 LOT 이력 해시 재확인 200회 | 3.821 → 3.964ms | 52,989,260 → 53,162,780 B |

별도의 임시 PostgreSQL에서 마이그레이션, 상태 검사, LOT와 출하 연결, 중복 전송, 검사 중단 후 재시작까지 확인했다. 고압축 실행 파일과 경량 MES 조합에서 양품 100개와 불량 3개를 실적 1건으로 기록했고 410틱의 센서값 6,150개를 중복 없이 복구했다.

## 비교 재현

`../before.pyz`에 기준 버전의 실행 파일을 준비한다. 두 파일 모두 실행되므로 출처를 확인한다. 마지막 명령은 Windows 전용이다. 처음 두 명령은 `--baseline`과 `--candidate`에 지정한 파일을 서로 바꿔 한 번 더 실행한다.

```sh
python -B factory_lab/benchmark_cpu.py --baseline ../before.pyz --candidate ../Factory-Lab.pyz --runs 32 --alternate
python -B factory_lab/benchmark_memory.py --baseline ../before.pyz --candidate ../Factory-Lab.pyz --runs 11
python -B factory_lab/benchmark_windows.py --baseline ../before.pyz --candidate ../Factory-Lab.pyz --runs 7
```

기존 버전의 저장소 루트가 `../before`인 경우 다음 명령으로 MES 이미지 두 개를 별도 태그로 만들 수 있다. 서비스 시작이나 운영 DB 접근은 필요 없다.

```sh
docker build -f ../before/factory_lab/mes/Dockerfile -t factory-lab:before ../before
docker build -f factory_lab/mes/Dockerfile -t factory-lab:compact .
python -B factory_lab/mes/benchmark.py factory-lab:before factory-lab:compact --rounds 4 --repeats 5
```
