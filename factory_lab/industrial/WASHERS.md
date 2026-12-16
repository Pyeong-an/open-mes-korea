# 실제 와셔의 조명별 판정 비교

**기존 합성 와셔 검사기는 시험용 결함 와셔 18개를 모든 조명에서 통과시켰습니다.** 한 부품을 여러 번 촬영했기 때문에 1,944장의 판정을 독립된 부품 1,944개로 해석할 수 없습니다. 이 결과로 실제 출하를 결정하지 마세요.

| 공식 파일의 폴더 | 부품 폴더 | 사진 파일 | 불합격 사진 | 판정이 달라진 폴더 | 최고 점수 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Test · 주 평가 | 18개 | 1,944장 | 0장 | 0개 | 29 |
| Train · 추가 확인 | 32개 | 3,456장 | 1장 | 1개 | 51 |

훈련 폴더 `062`와 `067`에는 같은 사진 108장이 들어 있어 훈련용 사진 파일 3,456장 중 서로 다른 파일은 3,348장입니다. 시험용 1,944장은 전부 다르고 훈련용과 겹치지 않습니다. 정답 표시가 서로 다른 두 폴더를 모두 뺀 [결함 위치 재평가](MULTILIGHT.md)도 함께 공개합니다.

두 집합 모두 최고점은 조명 `107`에서 나왔습니다. 기준 조명 `501`에서는 전부 통과했습니다. [집계 파일](washers.json)과 [공개 검증 화면](http://127.0.0.1:8765/studio#study)의 **와셔 조명** 탭에서 108개 방향별 최고 점수와 불합격 수를 확인할 수 있습니다.

## 배포 설명과 원본 파일의 차이

[CSEM-MISD v0.2.0](https://zenodo.org/records/7410513)은 와셔 70개를 설명하고 훈련 32개와 시험 38개로 나눈다고 안내합니다. 배포처의 MD5와 일치하는 `washer.tar.gz` 888,099,661바이트 전체를 확인했습니다. `Washer/Test`에는 다음 18개가 들어 있습니다.

```text
001 003 005 007 009 011 015 017 019 021 023 025 027 029 031 033 036 038
```

[이전 버전 v0.1.0](https://zenodo.org/records/5513769)의 공식 MD5 `9097ae81e3ef62b778470b79902552f8`도 확인했습니다. 두 파일의 부품 분할과 번호가 같습니다. 부품별로 PNG 파일의 SHA-256과 중복 횟수를 비교하니 5,400장 모두 일치했습니다. 같은 조명 번호에 대응하는 사진은 두 버전에서 전부 달랐습니다. 따라서 조명별 측정은 v0.2.0으로 통일했고, 이전 버전의 자료를 추가로 세지 않았습니다. 설명과 수량이 다른 원인은 확인하지 못했습니다.

## 실험 방법과 한계

- [가상 검사기](../vision.py)가 쓰는 합성 학습 자료와 50점 판정 기준을 유지했습니다. 512×512 흑백 사진 전체를 면적 보간으로 96×96까지 줄였습니다. 위치나 배율이 달라지거나 축소 과정에서 결함이 작아지면 판정이 달라질 수 있습니다.
- 파일명은 부품과 조명 구분에만 사용했습니다. 정답 마스크는 입력하지 않았습니다. 중간 높이의 첫 방위각 `501`을 평가 전에 기준으로 정했습니다. 양쪽 집합 모두 검사기를 다시 학습하거나 조정하지 않았습니다.
- 모든 부품에 결함이 있어 정상 부품의 오탐률은 알 수 없습니다. 긁힘과 구멍 등 다양한 결함이 포함될 수 있고 방향마다 가시성이 다릅니다. [동일 조건에서 양품과 방사형 균열을 구분하는 현장 검증](LOCAL_WASHERS.md)은 별도로 필요합니다.
- [결함 위치 탐색 실험](MULTILIGHT.md)은 부품별 표면의 어느 위치부터 검토할지 평가합니다. 이 실험에서는 훈련용 32개로 별도 모델을 학습했습니다.

## 재현하기

Python 3.12 환경에서 저장소 루트를 기준으로 실행합니다. 비상업 연구용으로 [공식 배포 페이지](https://zenodo.org/records/7410513)에서 `washer.tar.gz` 파일을 저장소 밖에 둡니다.

```sh
python -m pip install -r factory_lab/industrial/requirements.txt
python -m unittest discover -s factory_lab/industrial -p "test_washer_transfer.py" -v
python factory_lab/industrial/washer_transfer.py ../washer.tar.gz --check factory_lab/industrial/washers.json
```

단위 테스트는 원본 없이 실행됩니다. 마지막 명령은 MD5 `fb7149e17d4a7f723bc34858fef683bc`를 확인하고 디스크에 압축을 풀지 않고 전체 결과를 대조합니다. `--check 파일` 대신 `--output ../washer.json`을 사용하면 집계를 따로 저장합니다. `--download`를 추가한 경우에만 Zenodo에 접속합니다. 다운로드가 중단되면 같은 명령을 다시 실행해 `.part` 파일부터 이어받을 수 있습니다.

두 배포본의 구성을 대조하려면 구버전을 `../washer-v01.tar.gz`로 보관하고 다음 명령을 실행합니다.

```sh
python factory_lab/industrial/compare_washer_versions.py ../washer-v01.tar.gz ../washer.tar.gz
```

## 출처와 이용 조건

David Honzátko, Engin Türetken, Siavash A. Bigdeli, L. Andrea Dunbar, Pascal Fua. [Defect segmentation for multi-illumination quality control systems](https://doi.org/10.1007/s00138-021-01244-z). *Machine Vision and Applications* 32, 118 (2021).

[CSEM-MISD 데이터](https://doi.org/10.5281/zenodo.7410513)에는 [CC BY-NC-ND 4.0](https://creativecommons.org/licenses/by-nc-nd/4.0/)이 적용됩니다. 상업적 이용 및 수정한 자료의 배포는 허용되지 않습니다. 원본, 축소 영상, 마스크, 모델 가중치를 이 저장소에 포함하지 않습니다.
