# FlipFact 데이터 번들: 출처와 라이선스

이 번들은 FlipFact 앱이 실행할 때 읽는 데이터만 담고 있습니다.
This bundle contains only the data the FlipFact app reads at run time.

**코드는 MIT 라이선스([저장소의 LICENSE](https://github.com/leejann-n/Flipfact/blob/main/LICENSE))이지만, 이 번들의 데이터는 MIT가 아닙니다. 데이터는 각 출처의 이용허락·라이선스를 따릅니다.**
The code is MIT-licensed. **The data in this bundle is not: each part follows the license of its source, listed below.**

- 데이터 기준일: 20261215 (식품의약품안전처 API 수집일)
- 고시: 식품의약품안전처고시 제2026-19호 (시행 2026-03-18)
- 회수·판매중지 수집일: 20261229

## 들어 있는 것과 출처

| 파일 | 내용 | 출처 |
|---|---|---|
| `flipfact.sqlite` | 성분 마스터(표준명·영문명·CAS·이명), 규제정보, 별표 1·2에서 파싱한 규칙, 빌드 정보 | 아래 1·2·3 |
| `embeddings/*.npy` | 성분 이름을 `multilingual-e5-small`로 계산한 임베딩 행렬 | 원천은 1·2·3, 모델은 4 |
| `recalls.sqlite` | 화장품 회수·판매중지 이력(업체명, 품목명, 회수사유, 명령일, 공개마감일, 제조번호, 비고). 주소·사업자번호는 없다 | 아래 5 |
| `chroma/` | 성분 지식 문서의 벡터 색인 | 직접 작성한 지식 문서(문서마다 출처 URL이 있다). 내용의 출처는 1·3 |

1. **식품의약품안전처 화장품 원료성분정보** (공공데이터포털 15111774, https://www.data.go.kr)
   - 이용허락범위: 제한 없음 (2026-12-15 확인). 출처: 식품의약품안전처, 공공데이터포털.
2. **식품의약품안전처 화장품 규제정보** (공공데이터포털 15111773, https://www.data.go.kr)
   - 이용허락범위: 제한 없음 (2026-12-15 확인). 출처: 식품의약품안전처, 공공데이터포털.
3. **「화장품 안전기준 등에 관한 규정」 별표 1·2** (식품의약품안전처고시 제2026-19호, 시행 2026-03-18, 국가법령정보센터 https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=2100000276068)
   - 고시는 저작권법 제7조(보호받지 못하는 저작물)에 해당한다는 프로젝트 소유자의 판단에 따라 규칙을 담았습니다. **법률 자문이 아닙니다.** 국가법령정보센터가 제공하는 파일·화면의 편집 형태에 별도 조건이 있는지는 확인하지 못했습니다. **상업적으로 쓰기 전에 다시 확인하세요.**
4. **`intfloat/multilingual-e5-small`** (https://huggingface.co/intfloat/multilingual-e5-small)
   - 모델 라이선스: MIT. 모델 가중치는 이 번들에 들어 있지 않고, 앱이 실행할 때 Hugging Face에서 내려받습니다.
   - 인용: Wang et al., *Multilingual E5 Text Embeddings: A Technical Report*, arXiv:2402.05672.

5. **식품의약품안전처 화장품 회수·판매중지 정보** (공공데이터포털 15106958, https://www.data.go.kr)
   - 이용허락범위: 제한 없음 (2026-12-29 확인). 출처: 식품의약품안전처, 공공데이터포털.
   - 수집 시점의 자료이며 실시간이 아닙니다. 공개 기간 안의 이력만 담겨 있고, **이력이 없다는 것은 안전하다는 뜻이 아닙니다.** 공개 마감일이 지난 이력은 앱의 조회에서 빠집니다.

## 들어 있지 않은 것

브랜드 제품의 전성분 원문, Open Beauty Facts의 데이터와 사진, 평가셋, 사용자 입력과 호출 기록은 이 번들에 없습니다.

## 알아 둘 것

- 이 데이터로 만든 분석은 의학적 진단이 아니며, 데이터의 정확성을 보증하지 않습니다.
- 권리자가 요청하면 해당 데이터를 삭제합니다.
- 출처별 조건의 전체 정리: 저장소의 `docs/DATA_SOURCES.md`.
