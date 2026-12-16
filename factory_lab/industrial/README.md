# 산업 사진으로 검사 모델 검증하기

가상 와셔 검사기를 다른 부품에 그대로 적용하면 어떻게 될까요? [KolektorSDD](https://www.vicos.si/resources/kolektorsdd/)의 정류자 표면 사진 399장에서 기존 검사기는 결함이 보이는 사진 52장 중 3장만 골라냈습니다. 정류자용으로 별도 학습한 모델은 46장을 찾아냈고, 결함이 안 보이는 사진 14장을 불량으로 판정했습니다.

## 결과 해석

| 검사기 | 결함 검출 | 결함 누락 | 오탐 | 정상 판정 | 재현율 | 정밀도 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 가상 와셔용 | 3 | 49 | 0 | 347 | 5.77% | 100.00% |
| 정류자 표면용 | 46 | 6 | 14 | 333 | 88.46% | 76.67% |

검사 단위는 **사진 한 장**입니다. Kolektor Group이 촬영하고 표시한 사진에는 플라스틱 부분에 균열이 있는 전기 정류자 50개가 담겨 있습니다. 부품마다 촬영한 여러 면 중 결함이 보이는 사진은 52장입니다. 나머지 347장은 결함이 보이지 않는 면입니다. 따라서 이 자료로는 정상 부품 전체를 잘못 폐기할 확률을 계산할 수 없습니다. [원 논문의 데이터 설명](https://data.vicos.si/publications/tabernik2020segmentation-based.pdf#page=5)

- **와셔용 검사기**는 사진 전체를 96×96으로 줄여 [기존 분류기](../vision.py)에 넣습니다. 학습과 점수 기준은 그대로 유지했습니다. 이 방식은 원형 와셔의 방사형 균열을 가정하고, 축소 과정에서 작은 결함을 놓칠 수 있습니다.
- **정류자 표면용 검사기**는 가로와 세로를 절반으로 줄이고 가느다란 선 양쪽의 밝기 차이를 여러 폭에서 계산합니다. 이 특징으로 클래스별 가중치를 조정한 로지스틱 회귀를 학습합니다. 파일명과 정답 마스크는 입력 특징에서 제외합니다.
- **부품별 5회 교차 검증**에서는 부품 번호 순으로 10개씩 묶고 한 번에 40개로 표준화와 학습을 수행해 나머지 10개를 평가했습니다. 한 부품의 모든 사진은 같은 묶음에 속합니다. 각 사진은 평가에 한 번씩만 포함됩니다. 논문과는 입력 해상도와 데이터 분할, 평가 방식이 다릅니다.
- **특징 설계의 영향**을 살피기 위해 설계할 때 일부 픽셀과 정답 위치를 살펴본 첫 10개 부품을 집계에서 뺐습니다. 나머지 40개 부품 319장의 교차 검증 예측에서 정류자용 모델은 결함 사진 42장 중 36장을 검출했고 6장을 놓쳤습니다. 정상 사진 277장 중 8장이 오탐이었습니다. [전체 집계와 별도 집계](results.json)의 `unseen_at_design` 항목에서 확인할 수 있습니다.

이 검증은 오프라인 실험입니다. 시뮬레이터는 계속 합성 와셔 영상을 사용합니다. 실제 와셔 생산라인이나 새로운 조명·카메라에서의 성능은 아직 확인하지 않았습니다.

## 결과 재현

[공식 배포 페이지](https://www.vicos.si/resources/kolektorsdd/)의 [세밀한 주석이 포함된 ZIP](https://go.vicos.si/kolektorsdd)을 저장소 밖에 저장합니다. 압축은 풀지 않습니다. 평가기는 파일의 SHA-256을 [기록값](results.json)과 대조한 뒤 읽습니다. 다른 버전 또는 사각형 주석판은 거부합니다.

검증 환경은 Windows의 Python 3.12.10입니다. 별도 Python 3.12 가상환경에서 저장소 루트를 기준으로 실행합니다. 의존성 설치 후에는 네트워크 없이 재현할 수 있습니다.

```sh
python -m pip install -r factory_lab/industrial/requirements.txt
python -m unittest discover -s factory_lab/industrial -v
python factory_lab/industrial/evaluate.py "../KolektorSDD.zip" --output "../recheck.json"
```

마지막 명령의 경로를 실제 다운로드 위치와 원하는 출력 위치에 맞춥니다. 테스트 5개는 원본 사진 없이도 동작합니다. 기본 가상공장 실행에는 이 평가 패키지가 필요하지 않습니다.

## 출처 및 사용 조건

사진과 주석은 Kolektor Group d.o.o.가 제공했으며 류블랴나대학교 ViCoS 연구실이 [KolektorSDD](https://www.vicos.si/resources/kolektorsdd/)를 배포합니다. 데이터의 이용 조건은 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)입니다. 연구실은 상업적 사용 시 Danijel Skočaj에게 문의하도록 안내합니다. 이 폴더에는 평가 코드와 집계치만 공개하며 사진·마스크·학습 가중치는 포함하지 않습니다.

Domen Tabernik, Samo Šela, Jure Skvarč, Danijel Skočaj. [Segmentation-based deep-learning approach for surface-defect detection](https://doi.org/10.1007/s10845-019-01476-x). *Journal of Intelligent Manufacturing* 31, 759–776 (2020).
