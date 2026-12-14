# Changelog

## [0.2.0](https://github.com/JangJaehyeonn/docmill/compare/v0.1.0...v0.2.0) (2026-12-14)


### Features

* **FR-29:** 채팅 도구 카드를 한 줄 작업 표시로 줄이기 ([#216](https://github.com/JangJaehyeonn/docmill/issues/216)) ([15323c9](https://github.com/JangJaehyeonn/docmill/commit/15323c98fcc256024da07d0e0fde345599d4ce2a))
* **FR-51:** 작업 폴더 파일 삭제(휴지통·되돌리기) ([#175](https://github.com/JangJaehyeonn/docmill/issues/175)) ([579edbc](https://github.com/JangJaehyeonn/docmill/commit/579edbc4dc59c9db1cf55c26b3b91529aef646b6))
* **FR-52:** 영어 문서 번역·정리 (extract_segments·apply_translation·make_translation_notes) ([#184](https://github.com/JangJaehyeonn/docmill/issues/184)) ([8f6b4ca](https://github.com/JangJaehyeonn/docmill/commit/8f6b4cad9884a215921d831f364cfecf7deaa208))
* **FR-53:** consolidate_workbooks 부서 파일 취합 ([#182](https://github.com/JangJaehyeonn/docmill/issues/182)) ([1b764bc](https://github.com/JangJaehyeonn/docmill/commit/1b764bcee8c2044362a3ab2b5bbbee0a461c2699))
* **FR-54:** compare_periods 기간 비교 분석 ([#187](https://github.com/JangJaehyeonn/docmill/issues/187)) ([e4e9180](https://github.com/JangJaehyeonn/docmill/commit/e4e9180033556666ae7e61157448f882a8413797))
* **FR-55:** make_hwpx_report 한글 보고서 생성 ([#188](https://github.com/JangJaehyeonn/docmill/issues/188)) ([7e87796](https://github.com/JangJaehyeonn/docmill/commit/7e87796a1c2838102f85e4594d28a4fb58f65c8a))
* **FR-56:** 원본 하나로 보고서·발표자료 함께 갱신 ([#189](https://github.com/JangJaehyeonn/docmill/issues/189)) ([46ff6cf](https://github.com/JangJaehyeonn/docmill/commit/46ff6cf98de48790f7b7647d03e5586c44ba3173))
* **FR-57:** 월간 실적 보고 레시피 ([#190](https://github.com/JangJaehyeonn/docmill/issues/190)) ([3af63d2](https://github.com/JangJaehyeonn/docmill/commit/3af63d2f78ff9b01e101009171053581e5058084))
* **FR-58:** 작업 폴더 문서 색인 index_workspace 구현 ([#202](https://github.com/JangJaehyeonn/docmill/issues/202)) ([0cd0008](https://github.com/JangJaehyeonn/docmill/commit/0cd00085404c1b8586ce2e669a79d514dcd243a9))
* **FR-59:** 근거 검색 search_docs 구현 ([#203](https://github.com/JangJaehyeonn/docmill/issues/203)) ([90acd7c](https://github.com/JangJaehyeonn/docmill/commit/90acd7ca03f0fc7692dceea792963085a866c2ab))
* **FR-60:** 로컬 LLM 공통 클라이언트 구현 ([#204](https://github.com/JangJaehyeonn/docmill/issues/204)) ([e161f54](https://github.com/JangJaehyeonn/docmill/commit/e161f546575c87dd7c8168a1554e0661cc67e94c))
* **FR-61:** 근거 답변 에이전트 docmill agent (LangGraph) 구현 ([#209](https://github.com/JangJaehyeonn/docmill/issues/209)) ([828f409](https://github.com/JangJaehyeonn/docmill/commit/828f4094ebf945504a0db906f883599f91951eba))
* **FR-62:** 사내 설치 번들 (온프레미스 compose, bundle export/import) ([#210](https://github.com/JangJaehyeonn/docmill/issues/210)) ([b2391ef](https://github.com/JangJaehyeonn/docmill/commit/b2391ef9fe43a84ca3b61e05a2aff4db2b9ff9bb))
* **FR-63:** 검색·답변 품질 평가 세트 (docmill eval rag) ([#212](https://github.com/JangJaehyeonn/docmill/issues/212)) ([5ce8055](https://github.com/JangJaehyeonn/docmill/commit/5ce805557c28973a476c0e0e18042d3897f7e237))
* **FR-64:** 쿠버네티스 배포 Helm 차트 ([#213](https://github.com/JangJaehyeonn/docmill/issues/213)) ([af8112d](https://github.com/JangJaehyeonn/docmill/commit/af8112d538e3b80e39d86bb24d44915adda18b93))
* **FR-65:** 메모장 탭 ([#222](https://github.com/JangJaehyeonn/docmill/issues/222)) ([2bd6ee9](https://github.com/JangJaehyeonn/docmill/commit/2bd6ee983e4d4278c005aa63353406eca7197ba8))
* **FR-66:** memo_to_ppt·memo_to_xlsx 메모로 PPT·엑셀 만들기 ([#224](https://github.com/JangJaehyeonn/docmill/issues/224)) ([dc574b9](https://github.com/JangJaehyeonn/docmill/commit/dc574b9e2fe1d1668d4115bf0127c1c71b23df4d))
* **FR-67:** 그림판으로 끄적이고 PPT·엑셀로 옮기기 ([#226](https://github.com/JangJaehyeonn/docmill/issues/226)) ([9ef3ad6](https://github.com/JangJaehyeonn/docmill/commit/9ef3ad67a3c3fdceeaf3ea04997128e0e4eb81a4))
* **FR-68:** 채팅으로 그림판에 그리기 (획 파일·그림 미리보기 카드) ([#231](https://github.com/JangJaehyeonn/docmill/issues/231)) ([33ae19f](https://github.com/JangJaehyeonn/docmill/commit/33ae19f827d80b8d38e7d9c579f5b7f2a2a0c69a))
* studio 화면 디자인 정리 ([#170](https://github.com/JangJaehyeonn/docmill/issues/170)) ([2fddb54](https://github.com/JangJaehyeonn/docmill/commit/2fddb5472c60ac8423255fe13faa355b0bda8ec0)), closes [#169](https://github.com/JangJaehyeonn/docmill/issues/169)


### Bug Fixes

* **FR-29:** 채팅으로 만든 결과 파일을 작업 폴더에 저장 ([#215](https://github.com/JangJaehyeonn/docmill/issues/215)) ([a484221](https://github.com/JangJaehyeonn/docmill/commit/a4842213c7546c838e0866c8e81777759127ff47))
* **FR-43:** 장 수를 직접 적은 결재 코멘트도 길이 규칙으로 인식 ([#214](https://github.com/JangJaehyeonn/docmill/issues/214)) ([34dfbed](https://github.com/JangJaehyeonn/docmill/commit/34dfbed98f74fd0f48e1cdb65cb5d67c32747caa))
* **FR-46:** 편집 없는 저장의 30초 대기 줄이기·편집기 이름 창 없애기 ([#167](https://github.com/JangJaehyeonn/docmill/issues/167)) ([79b0b39](https://github.com/JangJaehyeonn/docmill/commit/79b0b394d672f61e3105e98f28c3059f3f7eb23d))


### Documentation

* Phase 10 요구사항(파일 삭제·영어 문서 번역)과 인수 테스트 추가 ([#174](https://github.com/JangJaehyeonn/docmill/issues/174)) ([98c8d0f](https://github.com/JangJaehyeonn/docmill/commit/98c8d0fcb93560b32df00b67a4edefc27fec8b2e)), closes [#171](https://github.com/JangJaehyeonn/docmill/issues/171) [#172](https://github.com/JangJaehyeonn/docmill/issues/172)
* Phase 11 요구사항(월간 실적 보고 한 번에)과 인수 테스트 추가 ([#181](https://github.com/JangJaehyeonn/docmill/issues/181)) ([770b2e8](https://github.com/JangJaehyeonn/docmill/commit/770b2e847fe53e45fe580154db833b5d7737bfcf)), closes [#176](https://github.com/JangJaehyeonn/docmill/issues/176) [#177](https://github.com/JangJaehyeonn/docmill/issues/177) [#178](https://github.com/JangJaehyeonn/docmill/issues/178) [#179](https://github.com/JangJaehyeonn/docmill/issues/179) [#180](https://github.com/JangJaehyeonn/docmill/issues/180)
* Phase 12 요구사항 추가 (사내 설치형 근거 검색·로컬 에이전트) ([#192](https://github.com/JangJaehyeonn/docmill/issues/192)) ([5287276](https://github.com/JangJaehyeonn/docmill/commit/5287276a4b4d814f024a45600f94aa8a278712ac))
* Phase 13 요구사항 추가 (메모장·그림판으로 끄적인 메모를 PPT·엑셀로) ([#217](https://github.com/JangJaehyeonn/docmill/issues/217)) ([7873e41](https://github.com/JangJaehyeonn/docmill/commit/7873e41e59945c9ebb3acb6bc8884cefd2924197))
* Phase 14 요구사항 추가 (FR-68 채팅으로 그림판에 그리기) ([#228](https://github.com/JangJaehyeonn/docmill/issues/228)) ([91a436b](https://github.com/JangJaehyeonn/docmill/commit/91a436b0a05b9b971544c584a1c26327c6ae72ad))

## 0.1.0 (2026-11-30)


### Features

* docmill mcp --http 원격 MCP 모드 ([#79](https://github.com/JangJaehyeonn/docmill/issues/79)) ([874b69c](https://github.com/JangJaehyeonn/docmill/commit/874b69cb8924be3ab87ff4f6906ea1e4799993db)), closes [#75](https://github.com/JangJaehyeonn/docmill/issues/75)
* docmill mcp 서버 도구 등록 구조와 연결 문서 (FR-01) ([#17](https://github.com/JangJaehyeonn/docmill/issues/17)) ([bc0e08c](https://github.com/JangJaehyeonn/docmill/commit/bc0e08c2c8edf2385fe75e971dd81e3c1f4908ed)), closes [#11](https://github.com/JangJaehyeonn/docmill/issues/11)
* docmill run 명령 구현 (결과 경로 출력, 실패 시 종료 코드 1) ([#66](https://github.com/JangJaehyeonn/docmill/issues/66)) ([5a1b7ea](https://github.com/JangJaehyeonn/docmill/commit/5a1b7ead5595b907d04c127eba891ad7d563fe9c)), closes [#54](https://github.com/JangJaehyeonn/docmill/issues/54)
* **FR-02:** 문서 엔진 내부 MCP 클라이언트 연동 ([#18](https://github.com/JangJaehyeonn/docmill/issues/18)) ([d9789eb](https://github.com/JangJaehyeonn/docmill/commit/d9789eb8657b457e1998965769f423c92a89a637))
* **FR-04:** docmill setup 엔진 설치 명령 ([#78](https://github.com/JangJaehyeonn/docmill/issues/78)) ([7a795b5](https://github.com/JangJaehyeonn/docmill/commit/7a795b52491b8bbb8e907ea222c4152d4c062429))
* **FR-05:** excel_to_report_ppt 구현 ([#40](https://github.com/JangJaehyeonn/docmill/issues/40)) ([937b835](https://github.com/JangJaehyeonn/docmill/commit/937b83508b2ed32ec8cea9b6540df4f4913aabc6))
* **FR-06:** doc_to_task_table 구현 ([#42](https://github.com/JangJaehyeonn/docmill/issues/42)) ([71f3838](https://github.com/JangJaehyeonn/docmill/commit/71f383820ae3a0beae6f772922bde858031dd684))
* **FR-07, FR-18:** apply_template와 양식 등록 구현 ([#48](https://github.com/JangJaehyeonn/docmill/issues/48)) ([ba1f323](https://github.com/JangJaehyeonn/docmill/commit/ba1f323d6ca1ef4e5684b54680fb2cc1b5e0a0b4))
* **FR-08:** verify_numbers 구현 ([#45](https://github.com/JangJaehyeonn/docmill/issues/45)) ([c92b9c7](https://github.com/JangJaehyeonn/docmill/commit/c92b9c70967595d01550a318568c3d102224d3a9))
* **FR-09:** save_recipe 레시피 저장 구현 ([#61](https://github.com/JangJaehyeonn/docmill/issues/61)) ([f074890](https://github.com/JangJaehyeonn/docmill/commit/f07489043a56a1d459889757c64361d83b7f24ce)), closes [#49](https://github.com/JangJaehyeonn/docmill/issues/49)
* **FR-10:** run_recipe 레시피 실행 구현 ([#62](https://github.com/JangJaehyeonn/docmill/issues/62)) ([0b2bf67](https://github.com/JangJaehyeonn/docmill/commit/0b2bf674522744e6f7580ccc8de67bef7860852a))
* **FR-11:** 레시피 실행 전 점검 구현 ([#63](https://github.com/JangJaehyeonn/docmill/issues/63)) ([0a8f690](https://github.com/JangJaehyeonn/docmill/commit/0a8f6900a42d197bd67f7bf82c64ec67dfd8ac1c))
* **FR-12:** 레시피 실행 자동 숫자 검증 ([#70](https://github.com/JangJaehyeonn/docmill/issues/70)) ([79f0f12](https://github.com/JangJaehyeonn/docmill/commit/79f0f12d9e370f6a407f0627c18bf743f2f8f937))
* **FR-13:** 레시피 목록·이름 변경·삭제 명령 ([#65](https://github.com/JangJaehyeonn/docmill/issues/65)) ([e0e9398](https://github.com/JangJaehyeonn/docmill/commit/e0e939828516bed442d50fa76bddaf04e460ff8e))
* **FR-15:** 실행 결과 요약 웹훅 전달 ([#67](https://github.com/JangJaehyeonn/docmill/issues/67)) ([3888dc6](https://github.com/JangJaehyeonn/docmill/commit/3888dc60d5820a9b16602055518f3f0bdad091d3)), closes [#55](https://github.com/JangJaehyeonn/docmill/issues/55)
* **FR-16:** 도구 호출 실행 로그 ([#27](https://github.com/JangJaehyeonn/docmill/issues/27)) ([1c93e1a](https://github.com/JangJaehyeonn/docmill/commit/1c93e1a54c45b0df5b8fabce2788f8c75056987e))
* **FR-17:** docmill history 실행 기록 조회 ([#68](https://github.com/JangJaehyeonn/docmill/issues/68)) ([84ad34f](https://github.com/JangJaehyeonn/docmill/commit/84ad34f5f2361da1b60797852f886bd389af2f7c))
* **FR-20:** excel_to_report_ppt 결과 미리보기 PNG ([#80](https://github.com/JangJaehyeonn/docmill/issues/80)) ([372745b](https://github.com/JangJaehyeonn/docmill/commit/372745b3e44c0df3ce4fe31e44d8b3a602d59483))
* **FR-21:** 보고서 숫자 출처 추적 (provenance.json) ([#87](https://github.com/JangJaehyeonn/docmill/issues/87)) ([cd9c960](https://github.com/JangJaehyeonn/docmill/commit/cd9c960a1749c9792cd2e1a0770884fb0f0055de))
* **FR-22:** 레시피 입력 변화 감지와 --map 열 매핑 ([#88](https://github.com/JangJaehyeonn/docmill/issues/88)) ([805084f](https://github.com/JangJaehyeonn/docmill/commit/805084fb1a65caf64ae79de83c2b41fb53d77cc4))
* **FR-23:** 도구 선택 평가 세트와 docmill eval 구현 ([#89](https://github.com/JangJaehyeonn/docmill/issues/89)) ([23c28ed](https://github.com/JangJaehyeonn/docmill/commit/23c28ed1b5e561f76704e76016414151c5aa6415))
* **FR-24:** 원격 모드 배포 자동화 (토큰 인증·헬스 체크·엔진 포함 이미지·배포 스크립트) ([#90](https://github.com/JangJaehyeonn/docmill/issues/90)) ([71e56d5](https://github.com/JangJaehyeonn/docmill/commit/71e56d56b1c09a1ee9885cd7b83e2f7c91cf4f74))
* **FR-25:** 워드 양식 적용 ([#71](https://github.com/JangJaehyeonn/docmill/issues/71)) ([4b0f3c5](https://github.com/JangJaehyeonn/docmill/commit/4b0f3c5da916be24b487f16236d92d3600122ccd))
* **FR-26:** studio 앱 골격과 파일 열기 구현 ([#105](https://github.com/JangJaehyeonn/docmill/issues/105)) ([629fd69](https://github.com/JangJaehyeonn/docmill/commit/629fd69acad78f71ce45550746958fb7d4c96e50))
* **FR-27:** xlsx·pptx·docx ONLYOFFICE 편집 화면 구현 ([#107](https://github.com/JangJaehyeonn/docmill/issues/107)) ([4208fbc](https://github.com/JangJaehyeonn/docmill/commit/4208fbc22cf4d13758867371e729970748c709d9))
* **FR-28:** 한글(hwp·hwpx) rhwp 편집 화면 구현 ([#110](https://github.com/JangJaehyeonn/docmill/issues/110)) ([7b7502b](https://github.com/JangJaehyeonn/docmill/commit/7b7502b5f21cbb5e71e2147779fe1ff932c3785e))
* **FR-29:** 채팅 패널과 에이전트 연결 구현 ([#111](https://github.com/JangJaehyeonn/docmill/issues/111)) ([05db0bc](https://github.com/JangJaehyeonn/docmill/commit/05db0bcca366d3865362e785095706fceec712be))
* **FR-30:** suggest_actions 열면 먼저 제안 구현 ([#114](https://github.com/JangJaehyeonn/docmill/issues/114)) ([e82b7fa](https://github.com/JangJaehyeonn/docmill/commit/e82b7fa5397a6d1e12a87e0728e43c58e2658429))
* **FR-31:** guarded_edit 편집 범위 지키기 구현 ([#113](https://github.com/JangJaehyeonn/docmill/issues/113)) ([948a5c9](https://github.com/JangJaehyeonn/docmill/commit/948a5c99637f1853ab709e40710526b7198823b9))
* **FR-32:** 미리 보고 적용 구현 ([#115](https://github.com/JangJaehyeonn/docmill/issues/115)) ([3028b67](https://github.com/JangJaehyeonn/docmill/commit/3028b67df345c493025edd0d03aa22384b73646c))
* **FR-33:** review_map 검토할 곳만 짚어 주기 구현 ([#117](https://github.com/JangJaehyeonn/docmill/issues/117)) ([f1f13c7](https://github.com/JangJaehyeonn/docmill/commit/f1f13c7b050901f02fd1da2a7eb8bc0571ba2380))
* **FR-34:** preflight 보내기 전 안전 점검 구현 ([#118](https://github.com/JangJaehyeonn/docmill/issues/118)) ([f20ffef](https://github.com/JangJaehyeonn/docmill/commit/f20ffef0c8fc0eb491c7be91375d8febfd49bcf6))
* **FR-35:** 한글 파일도 업무 도구에서 쓰기 ([#120](https://github.com/JangJaehyeonn/docmill/issues/120)) ([e4b22ec](https://github.com/JangJaehyeonn/docmill/commit/e4b22ec12d2e908b56fb1863cbe9f2b6c82d7b2d))
* **FR-36:** 에이전트 입력에 열린 탭의 이름과 경로를 함께 담기 ([#123](https://github.com/JangJaehyeonn/docmill/issues/123)) ([b529e1b](https://github.com/JangJaehyeonn/docmill/commit/b529e1b565b1c2fc13c33404f50703f812a20199)), closes [#103](https://github.com/JangJaehyeonn/docmill/issues/103)
* **FR-37:** refresh_links 살아 있는 문서 구현 ([#132](https://github.com/JangJaehyeonn/docmill/issues/132)) ([2fc4a77](https://github.com/JangJaehyeonn/docmill/commit/2fc4a77e212a4d00e9afa9f59ca377974d0b5f34))
* **FR-38:** check_official_style 공문서 작성 규칙 검사·교정 ([#134](https://github.com/JangJaehyeonn/docmill/issues/134)) ([f57a543](https://github.com/JangJaehyeonn/docmill/commit/f57a543e53b43cf5a7720d598224603c1544509d))
* **FR-39:** 개인정보 자동 가림 mask_text/unmask_text ([#136](https://github.com/JangJaehyeonn/docmill/issues/136)) ([8744f97](https://github.com/JangJaehyeonn/docmill/commit/8744f974c310c16f6f51cec3346f17742fd389bd))
* **FR-40:** find_contradictions 문서 안 숫자 모순 찾기 ([#137](https://github.com/JangJaehyeonn/docmill/issues/137)) ([8cd53e8](https://github.com/JangJaehyeonn/docmill/commit/8cd53e82f6396c4f724ed897ebef1d9d4c5bdb18))
* **FR-41:** compare_versions 버전 비교 요약 ([#138](https://github.com/JangJaehyeonn/docmill/issues/138)) ([93f9d5e](https://github.com/JangJaehyeonn/docmill/commit/93f9d5ea88788fed1f191f8fe4924d64e03f434d))
* **FR-42:** insert_image 이미지 생성·삽입 ([#139](https://github.com/JangJaehyeonn/docmill/issues/139)) ([3416fa6](https://github.com/JangJaehyeonn/docmill/commit/3416fa6b8315039a66fc7868084d739d88c27907))
* **FR-43:** 결재 전 리허설 register_reviewer·rehearse_review ([#140](https://github.com/JangJaehyeonn/docmill/issues/140)) ([fd1547e](https://github.com/JangJaehyeonn/docmill/commit/fd1547e622104c55c2babb4a5bf6cd653f0b5780))
* **FR-44:** 끌어다 놓기로 문서에 넣기 (엑셀 범위 → pptx 표) ([#147](https://github.com/JangJaehyeonn/docmill/issues/147)) ([8a1a74e](https://github.com/JangJaehyeonn/docmill/commit/8a1a74e167e73c2ed591ea416c98fc5237fdf12e))
* **FR-45:** 나를 기억 (부서·결재 라인·양식) ([#149](https://github.com/JangJaehyeonn/docmill/issues/149)) ([13a123b](https://github.com/JangJaehyeonn/docmill/commit/13a123b9a308ef24bfa917e7c9143fc5586c140b))
* **FR-46:** 끝까지 보내기 (PDF·폴더·메일 초안) ([#150](https://github.com/JangJaehyeonn/docmill/issues/150)) ([4e0ac41](https://github.com/JangJaehyeonn/docmill/commit/4e0ac419b033536a02844068e5367b55cab84940))
* **FR-47:** 근거 있는 문서 (문장 출처) ([#154](https://github.com/JangJaehyeonn/docmill/issues/154)) ([c8f1e28](https://github.com/JangJaehyeonn/docmill/commit/c8f1e28bd76f558b14e43dbbea4aa79f3635d6bd))
* **FR-48:** 비슷한 문서 찾기 ([#153](https://github.com/JangJaehyeonn/docmill/issues/153)) ([d1a8665](https://github.com/JangJaehyeonn/docmill/commit/d1a8665d693b0c1e0c2feb4dab281eaadf33c341))
* **FR-49:** 보고 배우는 자동화 (반복 작업 레시피 제안) ([#160](https://github.com/JangJaehyeonn/docmill/issues/160)) ([886c33d](https://github.com/JangJaehyeonn/docmill/commit/886c33dffa19456ddab1d35ba60b475de7804645))
* **FR-50:** 폴더 감시 자동 실행 ([#161](https://github.com/JangJaehyeonn/docmill/issues/161)) ([91b932c](https://github.com/JangJaehyeonn/docmill/commit/91b932c75ca36c4da3b593bd6b55b88a011c221c))
* studio(앱) 요구사항과 파이프라인 확장 ([#92](https://github.com/JangJaehyeonn/docmill/issues/92)) ([d24b1cc](https://github.com/JangJaehyeonn/docmill/commit/d24b1cc37e080bb3ba227b53576a46db7ed03ab5))
* 복잡한 구현과 막힌 수정은 Opus, 나머지는 Sonnet으로 ([#72](https://github.com/JangJaehyeonn/docmill/issues/72)) ([93b16b9](https://github.com/JangJaehyeonn/docmill/commit/93b16b9bde72214557ae8a88b0add9081ce8e9b5))
* 진행 현황판 이슈 자동 갱신 ([#35](https://github.com/JangJaehyeonn/docmill/issues/35)) ([5151be8](https://github.com/JangJaehyeonn/docmill/commit/5151be8d22216606934d3a59c3d51fef70004001))
* 진행 현황판을 노션 페이지에도 자동 반영 ([#36](https://github.com/JangJaehyeonn/docmill/issues/36)) ([158cd2e](https://github.com/JangJaehyeonn/docmill/commit/158cd2ecc8d35695e822672de6e51d1486fc251c))
* 확장자별 엔진 어댑터 선택 함수와 임시 작업 폴더 정리 추가 ([#24](https://github.com/JangJaehyeonn/docmill/issues/24)) ([80d76dc](https://github.com/JangJaehyeonn/docmill/commit/80d76dc242fe4986c9cae0c2ecb271d95dee4df4)), closes [#13](https://github.com/JangJaehyeonn/docmill/issues/13)


### Bug Fixes

* [@claude](https://github.com/claude) 요청에서 Claude 앱 PR 검사 명령 허용 ([#22](https://github.com/JangJaehyeonn/docmill/issues/22)) ([fc41d57](https://github.com/JangJaehyeonn/docmill/commit/fc41d577aa1e0e0f022f46108d22ecce39de3b94))
* **ci:** 자동 수정 잡의 post 단계 실패 방지 ([#106](https://github.com/JangJaehyeonn/docmill/issues/106)) ([bdbc578](https://github.com/JangJaehyeonn/docmill/commit/bdbc57867a1c220c9177d0d69831949cc77c5df4))
* CodeRabbit 코멘트 리뷰에도 자동 수정, 수정 횟수 종류별 집계 ([#20](https://github.com/JangJaehyeonn/docmill/issues/20)) ([c0b469b](https://github.com/JangJaehyeonn/docmill/commit/c0b469b179cef51823f4fc9c9af5820b3aa26e74))
* **FR-27:** 셀 입력 타이밍으로 인한 저장 테스트 간헐 실패 해결 ([#162](https://github.com/JangJaehyeonn/docmill/issues/162)) ([#164](https://github.com/JangJaehyeonn/docmill/issues/164)) ([ed960d9](https://github.com/JangJaehyeonn/docmill/commit/ed960d932fde0ed29b0df4034bf766fa5f58faa3))
* **FR-37:** [#132](https://github.com/JangJaehyeonn/docmill/issues/132)에서 빠진 refresh_links 리뷰 반영 다시 넣기 ([#151](https://github.com/JangJaehyeonn/docmill/issues/151)) ([7ea123f](https://github.com/JangJaehyeonn/docmill/commit/7ea123fa00ba1838432af0ee6331045a360838e8))
* **FR-50:** 감시 종료 신호 시 진행 중 실행 기록 남기고 남은 파일은 멈추기 ([#165](https://github.com/JangJaehyeonn/docmill/issues/165)) ([e7ef908](https://github.com/JangJaehyeonn/docmill/commit/e7ef908157fa8c7f8d02875cc0fe57d74592e3fd))
* Phase 자동 진행이 시작한 인수 테스트 초안 작업 허용 ([#33](https://github.com/JangJaehyeonn/docmill/issues/33)) ([42156c2](https://github.com/JangJaehyeonn/docmill/commit/42156c2b8b65c2863134f3ede83b11e62e2dda46))
* Windows에서 Stop 훅 무한 반복 수정 (cp949 인코딩) ([#8](https://github.com/JangJaehyeonn/docmill/issues/8)) ([f55b109](https://github.com/JangJaehyeonn/docmill/commit/f55b109a1decf6ee55d6407e32a4d78e457cf317))
* 노션 현황 동기화가 하위 페이지를 지우지 않게 한다 ([#69](https://github.com/JangJaehyeonn/docmill/issues/69)) ([1988982](https://github.com/JangJaehyeonn/docmill/commit/198898230a916ff4d28cd3ed417f69f1c5a66c49))
* 릴리스 PR이 그대로일 때 Release 워크플로 실패 수정 ([#43](https://github.com/JangJaehyeonn/docmill/issues/43)) ([c0dfc81](https://github.com/JangJaehyeonn/docmill/commit/c0dfc819b7f92ca854efa428d91a99772e0e0f73))
* 봇이 일으킨 이벤트에서 자동 수정 워크플로가 실행되도록 허용 ([#19](https://github.com/JangJaehyeonn/docmill/issues/19)) ([45b31f5](https://github.com/JangJaehyeonn/docmill/commit/45b31f59ec8950b97579921b0dd578305ef6fca3))
* 이슈 생성 전에 요구사항 라벨 만들기 ([#58](https://github.com/JangJaehyeonn/docmill/issues/58)) ([a862b16](https://github.com/JangJaehyeonn/docmill/commit/a862b16461ca4237cf94a78a1db626a199cac5f7))
* 인수 테스트 초안 워크플로에 Phase 5 선택지 추가 ([#73](https://github.com/JangJaehyeonn/docmill/issues/73)) ([1fd8274](https://github.com/JangJaehyeonn/docmill/commit/1fd827401ddedee5252e0ff00a98e5043ce79c73))
* 인수 테스트 초안 작업의 턴 한도 초과 대응 ([#59](https://github.com/JangJaehyeonn/docmill/issues/59)) ([f7839e3](https://github.com/JangJaehyeonn/docmill/commit/f7839e3b9c3fd32b24608b9b3ed55fc28ab5c5dd))
* 인수 테스트 푸시 인증 수정 + Phase 진행 자동화 ([#15](https://github.com/JangJaehyeonn/docmill/issues/15)) ([e86ebd5](https://github.com/JangJaehyeonn/docmill/commit/e86ebd500356933c9e78701460fe69b1803833b0))
* 자동 구현의 git 명령 승인 대기 해소, FR-12 의존 보완 ([#64](https://github.com/JangJaehyeonn/docmill/issues/64)) ([83cd652](https://github.com/JangJaehyeonn/docmill/commit/83cd652fb085dd373ad97b03c3cfa52a43ef0565))
* 자동 수정 트리거·횟수·정체 알림 후속 보완 ([#21](https://github.com/JangJaehyeonn/docmill/issues/21)) ([cd2192a](https://github.com/JangJaehyeonn/docmill/commit/cd2192a6549bed55cb4d4150ddf68dfdb04979bb))
* 저장 전 편집기 상태 알림을 잠깐 지켜봐 방금 입력한 셀이 강제 저장에 빠지지 않게 ([#162](https://github.com/JangJaehyeonn/docmill/issues/162)) ([#163](https://github.com/JangJaehyeonn/docmill/issues/163)) ([8e4c27c](https://github.com/JangJaehyeonn/docmill/commit/8e4c27c3ec431bf5f4fd92c053e8299758a51395))


### Documentation

* FR-07 의존에 FR-18 추가 ([#44](https://github.com/JangJaehyeonn/docmill/issues/44)) ([5fe8479](https://github.com/JangJaehyeonn/docmill/commit/5fe84799ecf3777bdf4a57dd88156294a41d45a3))
* Phase 0 결과를 FR-02·FR-03 인수 기준에 반영 ([#10](https://github.com/JangJaehyeonn/docmill/issues/10)) ([daf0a01](https://github.com/JangJaehyeonn/docmill/commit/daf0a01863630e9e0cbb4074b7f3b2923da34911))
* Phase 0 엔진 검증 결과 ([#7](https://github.com/JangJaehyeonn/docmill/issues/7)) ([b73cc81](https://github.com/JangJaehyeonn/docmill/commit/b73cc81db11073d413cee1d67886f9eb0321f663))
* Phase 5 요구사항 추가 (숫자 출처·입력 변화 감지·평가·배포) ([#46](https://github.com/JangJaehyeonn/docmill/issues/46)) ([b5df69b](https://github.com/JangJaehyeonn/docmill/commit/b5df69b04c50c76d9b595eb7f00bbf3bea510f11))
* 양식 도구 순환 의존 해소, 워드 양식 적용 분리 ([#47](https://github.com/JangJaehyeonn/docmill/issues/47)) ([31d1bf3](https://github.com/JangJaehyeonn/docmill/commit/31d1bf3e820f8bc42b062cd3e187d17be45e423e))
