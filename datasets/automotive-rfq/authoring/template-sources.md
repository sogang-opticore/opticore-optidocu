# 빈 양식의 설계 근거

27개 양식은 2026-11-03 확인한 보관 판본과 가상 회사 기준을 바탕으로 직접 작성했다. 아래는 작성 당시의 확인 범위이며 공개 사이트의 최신판을 다시 확인했다는 뜻은 아니다. 단일한 자동차 업계 고정 서식을 주장하지 않으며, 원문 양식·예제 수치·실기업 조건을 복제하지 않았다.

## 회사 기준과 필드의 연결

| 필드사전 약어 | 공유 기준 | 양식에 적용한 내용 |
| --- | --- | --- |
| CUST | [고객별 요구](../company-a/customer-requirements.md) | B 지정 견적표 / C 견적서와 답변표, 수량·권한·납기·유효기간·예외 |
| OPS | [RFQ 처리와 기록](../company-a/operating-rules.md) | 접수·담당 기능·검토·승인·제출, 문서 식별·개정·시각 |
| NET | [회사와 협력사 관계](../company-a/company-network.md) | 소재·금형·표면처리·시험 문의와 후보/적용승인 구분 |
| MQ | [제조와 검사](../company-a/manufacturing-and-quality.md) | 소재·공정·금형·검사·외주의 적용 범위 |
| COST | [원가와 자원](../company-a/costing-and-capacity.md) | 단위·원가/판매가·반복/일회성·잔량·공유 인력·가용량 |
| 거래 연결 규칙 | 가상 거래의 식별·시점·수량 구분을 위한 설계 | 문서/요청/개정/요청행, 신규/재견적/동일건 개정, 예상량/주문량/생산로트, 원가/견적, 업무 시점의 분리 |
| 회사 운영 흐름·고객 요구 구성 | 가상 회사의 업무 구성 선택 | 부서·외주 회신 취합→비용/일정 검토→승인→제출, 요구·제출물·가격조건·예외·첨부 |

규칙을 빈 필드와 조건부 블록으로 옮겼다. 회사의 공차·가격·요율·수량·납기·판단을 양식에 선기입하지 않았다. 문서 번호와 서식 번호는 별개이며, 빈 양식에는 특정 거래의 가상 발행·수신·효력일이 없다.

## 공개자료별 확인과 적용 한계

| 약어·자료 | 작성 당시 확인 범위 | 적용한 구조 | 적용하지 않은 내용 |
| --- | --- | --- | --- |
| PUB-J · [JTEKT Supplier Manual Rev.F](https://jtekt-cs-na.com/wp-content/uploads/JTEKT-Supplier-Manual-F-12-12-2024.pdf) | 본문 2024-12-11 표기, p.9–10 §5.2–5.3 텍스트 및 p.9 화면 | 품번·설명·예상량·선택 목표가격·목적지·도면/규격, 금형비·납기·예외 | Tooling/Gauging 문맥을 양산 전체 의무로 확대하지 않음. 무예외=전부 충족, 특정 인도조건·고객소유·일률 PPAP를 강제하지 않음 |
| PUB-K · [Kongsberg Manage RFQs, Dec2024](https://www.kongsbergautomotive.com/globalassets/for-suppliers/documents-for-suppliers/supplier-portal-docs/jaggaer-supplier-user-manual---manage-rfq.pdf) | p.6·8 텍스트, p.8 화면 | 품목별 첨부·수량단위·가격기준수량, 개당 환산과 선택 원가분해의 분리 | 포털 교육 예제이며 실제 완료 응답이 아님. 예제 숫자·통화·선택 원가분해를 고객 의무로 가져오지 않음 |
| PUB-X · [JTEKT RFQ Rev.A](https://jtekt-cs-na.com/wp-content/uploads/RFQ_Form_RevA.xls) | 기존 셀 추출의 Piece Price Cost Detail r6–12·53–72, Tooling Breakdown r9–19, Supplier Exceptions r3–7 | 품번/개정·통화·단위·포장비·일회성 금형·유효기간·예외 구분 | XLS 본체를 이번 작성에서 새로 열거나 수식을 재계산하지 않음. 예시 수치·계산식 재사용 및 상세 원가의 고객 공개 의무 없음 |
| PUB-W · [Wielton 2019 개발 RFQ](https://wieltongroup.com/wp-content/uploads/2019/04/Zapytanie-us%C5%82uga-2_pl-projekt-form-i-symulacje_10.4.2019.pdf) | p.2–3 텍스트 | 품목별 index/revision, 소재·두께와 별도 CAD·재료카드 연결 | 금형설계·성형 시뮬레이션 용역 문맥. 실제 품번·재질값·6품 구조·시뮬레이션 제출물을 가져오지 않음 |
| PUB-PM · [Pressmark QMS part1](https://www.pressmark.co.uk/wp-content/uploads/2016/08/QMS-part1.pdf) | 2013–2016 문서묶음, PDF p.9–10 텍스트 | 접수→검토→원가/견적→주문 검토, 변경 시 금형·일정 재검토 | 현행 산업 표준·회사 A의 조직/ERP/서식번호로 취급하지 않음 |
| PUB-PP · [Precision Plate Quality Manual Rev.14](https://precisionplateltd.com/images/Quality_Manual.pdf) | 2025-05-01, p.35–36·72–73 텍스트 | 불명확 요구 확인, 변경 재검토, 외주 적합·가격·납기 비교, 주문과 견적 대조 | 도금업체·AS9100 문맥의 인증·조직·절차번호·평가점수·주문 자동수락을 이식하지 않음 |

공개자료는 양식의 기능과 정보 구분을 정하는 참고다. 실제 A의 인증·생산능력·가격·거래 수신·승인을 입증하지 않으며, 2026년에 확인한 자료가 2025년 거래에 수신된 것으로 기록되지 않는다.

X-01/02/03은 기술·품질·포장/물류의 선택 별첨이다. 기존 도면·규격이나 요청행에 충분한 정보가 있으면 생략한다. A-06/07 외주 문의·회신은 필요한 작업 블록만 사용하며, 모든 사례에서 27개 양식을 한꺼번에 작성하지 않는다. 거래별 채움·변경·생략은 [사례별 작성방법](case-index.md)에 연결한다.
