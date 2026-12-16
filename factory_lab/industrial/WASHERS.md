# 실제 와셔의 조명별 판정 비교

**실제 데이터 평가 결과는 아직 없습니다.** 원본을 끝까지 내려받지 못해 전체 파일의 체크섬과 시험용 사진을 검증하지 못했습니다. 생성한 입력으로 압축 파일 읽기와 집계 동작을 시험했습니다.

[CSEM-MISD v0.2.0](https://zenodo.org/records/7410513)은 같은 금속 부품을 여러 방향에서 비춰 촬영한 공개 연구 자료입니다. 와셔 70개에는 모두 결함이 있습니다. 흠집과 구멍 등 여러 종류의 결함이 포함될 수 있고, 조명에 따라 결함이 잘 보이지 않을 수 있습니다. 따라서 이 자료로는 정상 부품의 오탐률이나 방사형 균열의 재현율을 구할 수 없습니다.

## 실험 방법

- 공식 시험 세트의 와셔 38개를 부품별로 묶습니다. 부품 하나당 조명 108개를 사용하므로 전체 사진 4,104장은 서로 독립된 부품 4,104개를 뜻하지 않습니다.
- 512×512 흑백 사진 전체를 면적 보간으로 96×96까지 줄여 [가상 와셔 검사기](../vision.py)에 입력합니다. 파일명은 부품과 조명 구분에만 사용하고 정답 마스크는 읽지 않습니다. 기존 합성 학습과 판정 기준을 유지합니다. 위치와 배율이 달라져도 결과에 영향을 줄 수 있습니다.
- 기준 조명은 결과를 보기 전에 중간 높이의 첫 방위각인 `501`로 정했습니다. `rejected_at_501`은 그 조명에서 불량으로 판정한 부품 수입니다. `rejected_parts_per_light`는 조명별로 같은 수치를 기록합니다.
- `always_rejected`, `never_rejected`, `decision_changes`는 각각 모든 조명에서 불량, 모든 조명에서 통과, 조명에 따라 판정이 바뀐 부품 수입니다. 세 수의 합은 38입니다. 이 실험은 판정이 조명에 얼마나 민감한지 살피며 결함 위치의 일치 여부는 평가하지 않습니다.

## 실행 방법

비상업 연구용으로 [공식 배포 페이지](https://zenodo.org/records/7410513)에서 `washer.tar.gz` 파일 하나만 저장소 밖에 보관합니다. 약 888 MB입니다. Python 3.12 환경에서 저장소 루트를 기준으로 다음 명령을 실행합니다.

```sh
python -m pip install -r factory_lab/industrial/requirements.txt
python -m unittest discover -s factory_lab/industrial -p "test_washer_transfer.py" -v
python factory_lab/industrial/washer_transfer.py "../washer.tar.gz" --output "../washer.json"
```

테스트는 원본 없이 실행할 수 있습니다. 마지막 명령은 Zenodo에 게시된 MD5 `fb7149e17d4a7f723bc34858fef683bc`와 로컬 파일이 일치해야 실행됩니다. 평가기는 네트워크에 접속하지 않고 압축을 디스크에 풀지 않습니다. 결과 파일에는 출처와 집계만 기록합니다.

## 출처와 이용 조건

David Honzátko, Engin Türetken, Siavash A. Bigdeli, L. Andrea Dunbar, Pascal Fua. [Defect segmentation for multi-illumination quality control systems](https://doi.org/10.1007/s00138-021-01244-z). *Machine Vision and Applications* 32, 118 (2021).

[CSEM-MISD 데이터](https://doi.org/10.5281/zenodo.7410513)에는 [CC BY-NC-ND 4.0](https://creativecommons.org/licenses/by-nc-nd/4.0/)이 적용됩니다. 상업적 이용 및 수정한 자료의 배포는 허용되지 않습니다. 원본, 축소 영상, 마스크, 모델 가중치를 이 저장소에 포함하지 않습니다.
