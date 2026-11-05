# 자동차 부품 RFQ 공개 참고 자료

자동차 부품회사의 **RFQ 이해 → 요구사항 추출 → 부서별 검토 → 응답 취합 → 누락 점검** 흐름을 설계하고 시험하기 위한 공개 자료 14종의 목록입니다. 실제 발주서, 교육용 예제, 빈 응답 양식, 업무 요구서를 구분했습니다.

현재는 [가상 회사 A](../../../datasets/automotive-rfq/company-a/README.md)의 금속 프레스 부품 RFQ 데이터를 직접 제작·검수하기 위한 참고자료로 활용합니다. 공개 문서의 형식·검토 항목을 참고하되, B/C의 요구·가격·생산능력·승인 이력으로 그대로 옮기지 않습니다. 완성한 합성 자료의 저장 위치는 [데이터셋 안내](../../../datasets/README.md)를 따릅니다.

**2026-10-22에 원본 14개를 모두 저장했습니다.** 파일별 다운로드 결과, 확인된 형식·크기·해시와 검증 범위는 [DOWNLOADS.md](DOWNLOADS.md)를 참고하세요. 원본 파일은 로컬에 보관하고 Git에서 제외하며, 이 설명과 다운로드 기록은 Git에 보관합니다.

## 폴더와 문서 목록

| 번호 | 구분 | 로컬 파일 | 공식 원본 출처 |
|---|---|---|---|
| 01 | 실제 개발 RFQ | [Wielton — 차량 패널 금형·성형 개발](01-rfq/01_wielton_2019_hydroforming_rfq.pdf) | [Wielton PDF](https://wieltongroup.com/wp-content/uploads/2019/04/Zapytanie-us%C5%82uga-2_pl-projekt-form-i-symulacje_10.4.2019.pdf) |
| 02 | 공식 RFQ 교육 예제 | [Kongsberg Automotive — Manage RFQ](02-official-examples/02_kongsberg_2024_manage_rfq.pdf) | [Kongsberg Automotive PDF](https://www.kongsbergautomotive.com/globalassets/for-suppliers/documents-for-suppliers/supplier-portal-docs/jaggaer-supplier-user-manual---manage-rfq.pdf) |
| 03 | 빈 RFQ 양식 | [JTEKT — RFQ Form Rev. A](03-response-forms/03_jtekt_rfq_form_rev_a.xls) | [JTEKT XLS](https://jtekt-cs-na.com/wp-content/uploads/RFQ_Form_RevA.xls) · [공급사 자료실](https://jtekt-cs-na.com/suppliers/) |
| 04 | 제조가능성 응답 양식 | [Schaeffler A6 — Feasibility Commitment](03-response-forms/04_schaeffler_a6_feasibility.xlsx) | [Schaeffler XLSX](https://www.schaeffler.ph/remotemedien/media/_shared_media_rwd/01_company_1/suppliers_4/quality_1/s296900_91/s296900-91_a6_feasibility_commitment_en.xlsx) |
| 05 | 생산능력 응답 양식 | [Schaeffler A7 — Capacity Confirmation](03-response-forms/05_schaeffler_a7_capacity.docx) | [Schaeffler DOCX](https://www.schaeffler.ph/remotemedien/media/_shared_media_rwd/01_company_1/suppliers_4/quality_1/s296900_91/s296900_91_a7_schaeffler_capacity_confirmation_de_en.docx) |
| 06 | 제조가능성 응답 양식 | [ZF F2.4 — Feasibility Study Sign-Off](03-response-forms/06_zf_f2_4_feasibility.xlsx) | [ZF XLSX](https://www.zf.com/apps/supplierboard/rest/filesv/download?id=713) |
| 07 | 생산능력 응답 양식 | [ZF — Capacity Commitment Sheet](03-response-forms/07_zf_capacity_commitment.xlsx) | [ZF XLSX](https://www.zf.com/apps/supplierboard/rest/filesv/download?id=552) |
| 08 | 프레스·성형 공정 양식 | [Brose — Stamping/Forming Process Data Sheet](03-response-forms/08_brose_stamping_forming.xlsx) | [Brose XLSX](https://www.brose.com/de/media/purchasing-downloads/handbooks-templates/en/p100_brose-process-data-sheet-stamping_forming_110.xlsx) |
| 09 | 다이캐스팅 공정 양식 | [Brose — Die Casting Process Data Sheet](03-response-forms/09_brose_die_casting.xlsx) | [Brose XLSX](https://www.brose.com/de/media/purchasing-downloads/handbooks-templates/brose-process-data-sheet-die-casting-2016.xlsx) |
| 10 | 공급사 업무 요구서 | [JTEKT — Supplier Manual Rev. F](04-requirements/10_jtekt_supplier_manual_rev_f_2024.pdf) | [JTEKT PDF](https://jtekt-cs-na.com/wp-content/uploads/JTEKT-Supplier-Manual-F-12-12-2024.pdf) |
| 11 | 공급사 품질 요구서 | [Volvo Group — Supply Partner Quality Assurance Manual](04-requirements/11_volvo_spqam_6th_2022.pdf) | [Volvo Group PDF](https://www.volvogroup.com/content/dam/volvo-group/markets/master/suppliers/our-supplier-requirements/supply-partner-quality-assurance.pdf) |
| 12 | 제조가능성·초도품 요구서 | [Brose — Feasibility Study and Initial Sampling](04-requirements/12_brose_feasibility_initial_sampling_2026.pdf) | [Brose PDF](https://www.brose.com/de/media/purchasing-downloads/handbooks-templates/en/handbook-feasibility-study-and-initial-samplin-for-brose-suppliers-august-2026.pdf) |
| 13 | 사출 공정 양식 작성 안내 | [Brose — Injection Moulding Guidance I117](04-requirements/13_brose_injection_molding_guidance_i117.pdf) | [Brose PDF](https://www.brose.com/de/media/purchasing-downloads/handbooks-templates/en/sideletter_brose-_tcl_injection_moulding_d-e_i117.pdf) |
| 14 | 조달 물류 요구서 | [Brose — Procurement Logistics Index 125](04-requirements/14_brose_procurement_logistics_index125.pdf) | [Brose PDF](https://www.brose.com/de/media/purchasing-downloads/handbooks-templates/en/2025_procurement-logistics-index-125.pdf) |

## 문서별 설명과 활용

### 01. Wielton — 차량 패널 금형·성형 개발 RFQ

- **문서 성격:** 2019년, 폴란드어, PDF 6쪽. 트레일러 공력 패널 6종의 금형 설계·성형 시뮬레이션을 요청하는 실제 개발 발주서입니다.
- **살펴볼 내용:** 부품번호와 도면 개정, 소재·두께·치수, 해석 결과물, 제출서류.
- **필요한 이유와 활용:** 실제 발주 표현에서 부품별 기술 요구를 분리하고, 설계·생산기술·구매 담당에게 배분하는 시험에 사용합니다. 수치·단위·개정 정보가 추출 결과에 보존되는지도 확인할 수 있습니다.
- **범위:** 과거 개발 용역 발주 사례입니다. 현재 진행 중인 입찰이나 양산 부품 납품 RFQ로 취급하지 않습니다.

### 02. Kongsberg Automotive — RFQ 처리 예제

- **문서 성격:** 2024년, 영어, PDF 13쪽. 공급사 포털의 RFQ 회신 방법을 설명하는 공식 교육 자료이며, 알루미늄 주조 브래킷을 예제로 사용합니다.
- **살펴볼 내용:** 제조가능성, 포장, 원재료·가공비, 금형비, 최소주문량과 납기 등 견적 응답 항목.
- **필요한 이유와 활용:** 자동차 부품사가 어떤 정보를 검토하고 회신하는지 파악하는 자료입니다. 요구사항과 응답 칸의 연결, 견적 항목의 누락 점검, 전체 처리 흐름의 시연 설계에 사용합니다.
- **범위:** 화면 기반 교육 예제입니다. 실제 프로젝트의 완성된 견적 응답이나 공급사의 실적 자료는 아닙니다.

### 03. JTEKT — RFQ Form Rev. A

- **문서 성격:** 조향장치 부품사가 공식 공급사 자료실에서 제공하는 빈 RFQ 양식입니다. 파일 형식은 구형 Excel XLS이며, 파일명에 Rev. A가 표시돼 있습니다.
- **살펴볼 내용:** 내부 시트와 입력 항목의 확인 범위는 [다운로드 기록](DOWNLOADS.md)을 따릅니다. 양식의 세부 필드는 확인 없이 가정하지 않습니다.
- **필요한 이유와 활용:** 임의로 만든 양식 대신 실제 자동차 부품사의 양식에 요구사항·응답 정보를 연결하는 후보입니다. 10번 JTEKT 매뉴얼의 견적 제출 요구와 대조해 필수 입력·증빙 목록을 설계할 수 있습니다.

### 04. Schaeffler A6 — Feasibility Commitment

- **문서 성격:** 영어 Excel 제조가능성 검토·확약 양식입니다.
- **살펴볼 내용:** RFQ·부품·도면 번호와 개정, 제조 가능·조건부·불가 판정, 미해결 조치, 특별특성, 부품 승인과 양산 일정.
- **필요한 이유와 활용:** 요구사항을 기술·생산·품질 검토로 연결하고, 조건부 답변과 남은 조치를 취합하는 데 적합합니다. 담당자·근거·조치가 없는 답변을 찾는 초기 시험 양식으로 권장합니다.

### 05. Schaeffler A7 — Capacity Confirmation

- **문서 성격:** 독일어·영어 Word 생산능력 확인 양식입니다.
- **살펴볼 내용:** 교대·가동시간, 설비별 생산량, 주간·연간 생산능력, 가동률, 안전재고, 불량률과 부서별 서명.
- **필요한 이유와 활용:** 04번의 제조가능성 판정에 공급 수량을 충족할 근거가 있는지 함께 검토합니다. 생산관리 담당의 응답 취합, 수량·기간·단위의 일관성 검사, Word 응답서 작성 실험에 사용할 수 있습니다.

### 06. ZF F2.4 — Feasibility Study Sign-Off

- **문서 성격:** Excel 제조가능성 검토·승인 양식입니다.
- **살펴볼 내용:** 도면·규격의 완전성 및 모호성, 제품 정의, 특수공정, 특별특성, 설명·담당부서·서명.
- **필요한 이유와 활용:** 공급사가 추가 확인해야 할 질문을 추출하고, 검토 결과와 담당부서를 연결하는 데 사용합니다. 04번과 비교하면 고객사마다 다른 양식을 공통 요구사항 구조로 다룰 수 있는지 시험할 수 있습니다.

### 07. ZF — Capacity Commitment Sheet

- **문서 성격:** Excel 생산능력 검토·확약 양식입니다.
- **살펴볼 내용:** 공정 흐름, 설비·금형 수, 사이클 시간, 불량률, 가동효율, 프로젝트 할당률, 연간 생산능력과 병목.
- **필요한 이유와 활용:** “연간 몇 개 공급 가능”이라는 답변에 필요한 입력과 근거를 정의합니다. 생산관리 부서로 보낼 질문, 누락된 공정·설비 정보, 생산능력을 제한하는 공정을 찾는 시험에 사용합니다.

### 08. Brose — Stamping/Forming 공정 시트

- **문서 성격:** 프레스·판금·성형 공정의 정보를 작성하는 Excel 양식입니다.
- **살펴볼 내용:** 프레스·금형 종류, 금형 치수·수명, 소재 등급·두께·공차, 코일 폭, 분당 스트로크, 공정능력, 이미지와 서명.
- **필요한 이유와 활용:** 프레스 부품회사에 맞춰 재료·금형·설비 요구를 분리하고 생산기술 담당의 답변과 연결합니다. 치수·공차·속도처럼 단위가 서로 다른 필드의 추출과 누락 검사를 시험하기 좋습니다.

### 09. Brose — Die Casting 공정 시트

- **문서 성격:** 다이캐스팅 공정 정보를 작성하는 Excel 양식입니다. 원본 URL에 포함된 연도만으로 현재 개정판 여부를 판단하지 않습니다.
- **살펴볼 내용:** 주조기 형체력·압력, 재질·강도, 기공·표면·청정도, 금형온도, 캐비티 수, 사이클 시간과 보장 생산량.
- **필요한 이유와 활용:** 주조 공정 조건과 제품 품질 요구를 구분해 생산기술·품질 부서의 검토표를 구성합니다. 요구조건과 응답값의 단위·범위 비교, 공정별 필수 정보 점검에 사용합니다.

### 10. JTEKT — Supplier Manual Rev. F

- **문서 성격:** 2024년 Rev. F, 영어, PDF 34쪽. 공급사의 견적·품질 등 업무 요구를 설명하는 매뉴얼입니다.
- **살펴볼 내용:** 9–10쪽의 RFQ 구성과 견적 필수 항목. 도면·공차, 공정·측정방법, 금형수명·비용, 제작기간과 예외사항을 다룹니다.
- **필요한 이유와 활용:** 03번과 함께 견적 응답 체크리스트를 만들고, 기술 검토나 비용 산출에서 빠진 정보가 있는지 확인합니다. 조항의 원문 근거를 응답 점검 결과에 연결하는 시험에도 적합합니다.

### 11. Volvo Group — Supply Partner Quality Assurance Manual

- **문서 성격:** 2022년 6판, 영어, PDF 103쪽. 상용차 제조사의 공급사 품질 요구서입니다.
- **살펴볼 내용:** 23–24쪽과 50–53쪽을 우선 검토합니다. RFQ 회신과 연결되는 품질계획, 기술사양 검토, 생산능력 평가, 특별특성과 하위 공급사 자료가 포함됩니다.
- **필요한 이유와 활용:** 긴 문서에서 응답 의무·제출 증빙을 찾아 부서별로 분류하고, 근거 조항까지 연결하는 시험에 사용합니다. 짧은 RFQ만으로 드러나지 않는 공통 공급사 의무를 다루는 데 유용합니다.

### 12. Brose — Feasibility Study and Initial Sampling

- **문서 성격:** 2026년 8월 자료, 독일어·영어, PDF 20쪽. 제조가능성 검토와 초도품 제출에 관한 공급사 안내서입니다.
- **살펴볼 내용:** 충족할 수 없는 요구를 문제·대책표에 기록하고 변경안을 제안하는 절차.
- **필요한 이유와 활용:** “가능”이라는 판정에 조건·문제·대책이 빠지지 않았는지 점검하는 기준으로 사용합니다. 미해결 요구의 담당자 배정, 보완 요청과 조건부 응답 초안 작성에 활용할 수 있습니다.

### 13. Brose — 사출 공정 시트 작성 안내 I117

- **문서 성격:** 독일어·영어, PDF 22쪽. 사출 공정 시트를 작성할 때 필요한 항목을 설명하는 안내 문서입니다.
- **살펴볼 내용:** 사출 설비·조건, 형체력, 사출압력, 재료 밀도, 체류시간, 공정 감시와 허용차.
- **필요한 이유와 활용:** 플라스틱 사출 부품으로 범위를 확장할 때 기술 용어·숫자·단위를 추출하고 생산기술 검토 항목으로 변환하는 데 사용합니다.
- **범위:** 작성 안내서이며, 해당 공정 시트의 빈 Excel 양식이나 완료된 응답서는 아닙니다.

### 14. Brose — Procurement Logistics Index 125

- **문서 성격:** 2026년 적용 자료, 영어, PDF 78쪽. 부품 조달과 납품에 관한 물류 요구서입니다. 원본 URL의 `2025`와 문서의 적용 시점은 구분합니다.
- **살펴볼 내용:** 납품조건, 최소주문량, 포장책임·물류비, 라벨·납품 데이터와 추적성.
- **필요한 이유와 활용:** 기술 사양과 함께 접수되는 물류·포장·납기 요구를 분류하고 물류 담당 검토로 연결합니다. 견적에 필요한 물류비·포장 조건이나 제출 데이터가 빠졌는지 점검할 수 있습니다.

## 현재 데이터 제작에서의 활용

| 자료 | 참고할 내용 | 적용 경계 |
| --- | --- | --- |
| 02·10 | RFQ 접수·기술 검토·견적 항목·고객 질의의 연결 | 주조 예제나 실제 고객의 규칙 전체를 회사 A/B/C에 적용하지 않음 |
| 04·06 | 조건부 판단·추가 확인·담당자·조치 기록의 구조 | 완성한 회사 A의 공정·검사 근거와 별도 검토가 필요 |
| 05·07 | 수량·기간·설비/인력·병목을 확인할 항목 | 양식 확보를 생산능력 수치나 납기 확약의 근거로 사용하지 않음 |
| 08 | 프레스 부품의 소재·금형·공정 정보를 연결하는 항목 | 품번별 도면·공정경로·시간·수율은 별도 작성·검수 |
| 03·11·12·14 | 필요한 제출물·품질·포장·물류 항목의 구조 | 해당 거래단계에 필요한 부분만 참고하고 고객 요구와 구분 |
| 01 | 개발 발주서의 요구 표현·부품/개정 표기 참고 | 금형·성형 개발 용역으로서 회사 A의 반복 납품 RFQ와 구분 |
| 09·13 | 다른 공정 양식의 비교 참고 | 다이캐스팅·사출은 회사 A의 현재 자체 공정이 아니며 제작 범위 확장을 전제하지 않음 |

문서별 설명의 시험·활용 예시는 가능한 참고 용도이며 현재 실행 순서나 구현 완료를 뜻하지 않습니다. 회사 기준을 정한 별도 공개 근거는 [설정 근거와 공개 출처](../../../datasets/automotive-rfq/company-a/basis-and-sources.md)에 연결했습니다.

이 목록에는 동일 RFQ에 대한 실제 공급사의 완성된 응답 쌍이 없습니다. 가상 회사 사실·거래·요구사항·회신·정답은 별도로 작성·검수합니다. 2026년 문서는 제작 참고자료이며 2025년 가상 업무의 수신 문서로 소급하지 않습니다. 다운로드 기록과 원본 파일은 과거 수집 근거로 유지합니다.

## 보관·출처 기준

- 모든 자료는 위 공식 공개 출처에서 수집한 참고 자료입니다. 공개 열람과 오픈 라이선스는 다르며, 재배포·재사용 허용 범위는 각 권리자의 조건을 따릅니다.
- 원본은 수정하지 않고 보관하며, 추출 결과·주석·시험용 응답은 별도 파일로 만듭니다. 갱신할 때는 출처, 문서 개정, 수집일과 파일 해시를 함께 기록합니다.
- 공급사 요구서나 빈 양식은 고객사가 실제로 요구를 충족한다는 증빙이 아닙니다. 설비·공정능력·인증·납품 이력 등의 판정에는 해당 회사가 제공한 별도 근거가 필요합니다.
