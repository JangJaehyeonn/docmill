# phase12 샘플

기존 `tests/fixtures/` 파일만으로 돌아가게 썼다 (`sales_q3.xlsx`, `company_intro.pptx`, `meeting_1111.docx`).
휴가 규정 docx·제품 목록 xlsx는 테스트가 최소 OOXML로 직접 만든다.

구현하는 쪽이 새로 만들어야 하는 것:

- `evals/rag/questions.json` (FR-63): 30개 이상. 항목마다 `question`, `source`(파일·위치), `answer`(모범 답).
- `evals/rag/` 아래 가상 회사 문서: 규정(docx)·회의록(docx/hwpx)·실적표(xlsx)·보고서(pptx).
  생성 스크립트로 결정적으로 만들어 커밋한다.
- (선택) 문구가 서로 다른 주간 보고 pptx 3개 `tests/fixtures/weekly_report_{1,2,3}.pptx`.
  지금 FR-59 테스트는 `company_intro.pptx`를 복사해 쓴다.

테스트가 가정한 이름·결과 키(예: `DOCMILL_LLM_FAKE_RESPONSES`, `docmill.llm.complete`, `items`, `results`)는
각 테스트 파일 상단 docstring에 적었다. 구현이 다르면 테스트를 맞춰 고친다.
