# phase10 샘플

새로 필요한 샘플 없음.
- FR-51: 기존 `meeting_1111.docx`, `sales_q3.xlsx`, `company_intro.pptx`를 테스트가 tmp 작업 폴더로 복사한다.
  출처 연결은 `report.pptx.provenance.json`(FR-21 형식, `numbers[].source.file`)을 테스트가 만든다.
- FR-52: 영어 docx는 테스트가 zipfile로 만든다. 영어 pptx는 `company_intro.pptx`의 글자(`a:t`)를 영어 문장으로 바꿔 만든다.
  한글은 기존 `official_style.hwp`를 쓴다 (위치 기록·정리본 생성 확인용, 번역문 내용은 테스트가 준다).
