// 업무 흐름도 (업무 흐름 화면 /ProcessMap — 왼쪽 메뉴 소제목 · 화면 경로 줄의 '업무 흐름' 링크로 연다).
// 메뉴 이름은 메뉴 정의(MainLayout 의 MENU_INDEX)에서 가져온다 → 메뉴 이름을 바꾸면 그대로 따라간다.
//
//  nodes: [메뉴 주소, 칸(c), 줄(r), 한 줄 설명]   칸 · 줄은 0부터, 줄은 0.5 처럼 사이에 둘 수도 있다.
//         같은 화면을 두 번 그릴 때는 주소 뒤에 #이름 을 붙여 구분한다 (예: '/CurrentStockPage#src').
//         이 업무(대메뉴)가 아닌 화면은 동그라미(연계 업무)로 그려진다.
//  edges: [보내는 주소, 받는 주소, 선 위 글자?, { dashed }?]   같은 칸이면 위아래 선.
//  core: 이 업무의 중심 화면 — 위 '○○ 업무' 알약 바로 아래 가운데에 오게 배치한다 (좌우 칸 수를 맞춰 둘 것).
//  lanes: [[줄 이름, 줄 번호]] — 그 줄 뒤에 옅은 띠와 이름을 깐다 (예: AI 가공 / 수기 가공).
//  views: 아래 회색 칸의 '조회 · 분석 화면' 목록.
//  notes: 알아두기 (실제 코드 동작 기준 · backend/services/ai/AIChatGuides.py 와 같은 내용).
// 메뉴 순서나 화면 동작을 바꾸면 여기 흐름도 같이 고친다.

export const PROCESS_FLOWS = [
  {
    key: '전체',
    title: '전체 업무 흐름',
    summary: '기준정보를 갖춘 뒤 매입 · 가공으로 재고를 만들고, 매출로 내보낸 다음 대금을 정리하고 달 단위로 마감합니다.',
    core: '/CurrentStockPage',
    nodes: [
      ['/CustomerPage', 0, 0], ['/StockStandPage', 0, 1], ['/ItemMasterPage', 0, 2],
      ['/InboundRegisterPage', 1, 0], ['/AIOrderPage', 1, 2],
      ['/AIOrderOptimization', 2, 2],
      ['/ItemProcessRegister', 3, 2],
      ['/CurrentStockPage', 4, 1],
      ['/OutboundRegisterPage', 5, 1],
      ['/GrossProfit', 6, 0], ['/ReceiptPayment', 6, 1],
      ['/CustomerLedger', 7, 1],
      ['/MonthClose', 8, 1],
    ],
    edges: [
      ['/CustomerPage', '/InboundRegisterPage'],
      ['/InboundRegisterPage', '/CurrentStockPage', '매입 입고'],
      ['/StockStandPage', '/CurrentStockPage', '기초재고'],
      ['/AIOrderPage', '/AIOrderOptimization'], ['/AIOrderOptimization', '/ItemProcessRegister'],
      ['/ItemProcessRegister', '/CurrentStockPage'],
      ['/CurrentStockPage', '/OutboundRegisterPage', '출고'],
      ['/OutboundRegisterPage', '/GrossProfit', '이익'], ['/OutboundRegisterPage', '/ReceiptPayment', '수금'],
      ['/ReceiptPayment', '/CustomerLedger'],
      ['/CustomerLedger', '/MonthClose', '마감'],
    ],
    views: ['/InboundSearchPage', '/OutboundSearchPage', '/IniopStockPage', '/ItemProcessSearch', '/ReceiptPaymentSearch', '/CustomerBalanceDashboard'],
    notes: [
      '매입 · 가공으로 생긴 재고를 매출로 내보내고, 매입 · 매출에서 생긴 미지급 · 미수를 수금지급으로 정리한 뒤 달 단위로 마감합니다.',
      '마감된 달까지의 전표는 등록 · 수정 · 삭제할 수 없습니다.',
    ],
  },
  {
    key: '매입',
    title: '매입 업무 흐름',
    summary: '매입 전표를 저장하면 현재고가 생기고, 매입처에 줄 돈(미지급)이 쌓입니다.',
    core: '/InboundRegisterPage',
    nodes: [
      ['/CodeMasterPage', 0, 0.5, '창고 · 강종 · 표면 · 단위'],
      ['/CustomerPage', 1, 0, '매입처 등록'], ['/ItemMasterPage', 1, 1, '품목 등록'],
      ['/InboundRegisterPage', 2, 0.5, '매입 전표 저장'],
      ['/CurrentStockPage', 3, 0, '들어온 재고 확인'], ['/ReceiptPayment', 3, 1, '매입처에 대금 지급'],
      ['/IniopStockPage', 4, 0, '입고 내역 · 수불'], ['/CustomerLedger', 4, 1, '거래처별 미지급 잔액'],
      ['/InboundReturnPage', 2, 1.6, '돌려보낸 물건 반품'],
    ],
    edges: [
      ['/CodeMasterPage', '/CustomerPage'], ['/CodeMasterPage', '/ItemMasterPage'],
      ['/CustomerPage', '/InboundRegisterPage'], ['/ItemMasterPage', '/InboundRegisterPage'],
      ['/InboundRegisterPage', '/CurrentStockPage', '재고 생성'], ['/InboundRegisterPage', '/ReceiptPayment', '미지급'],
      ['/CurrentStockPage', '/IniopStockPage'], ['/ReceiptPayment', '/CustomerLedger'],
      ['/InboundRegisterPage', '/InboundReturnPage', '반품', { dashed: true }],
    ],
    views: ['/InboundSearchPage'],
    notes: [
      '매입반품은 원 매입 줄의 재고를 줄이고 미지급을 줄입니다. 그 재고를 매출 · 가공 · 이동에 한 번이라도 쓰면 반품할 수 없습니다.',
      '결재설정 › 결재 · 통제 › 승인 통제에서 매입 승인 통제를 켜면 등록 · 수정 · 삭제가 승인 후 반영됩니다.',
      '저장된 매입 전표는 수정 대신 삭제 후 새로 등록합니다.',
    ],
  },
  {
    key: '매출',
    title: '매출 업무 흐름',
    summary: '현재고에서 골라 매출을 저장하면 재고가 줄고, 매출처에서 받을 돈(미수)과 이익이 계산됩니다.',
    core: '/OutboundRegisterPage',
    nodes: [
      ['/InboundRegisterPage', 0, 1, '매입으로 재고 입고'],
      ['/CustomerPage', 1, 0, '매출처 · 여신한도'], ['/CurrentStockPage', 1, 1, '판매할 재고 확인'],
      ['/OutboundRegisterPage', 2, 0.5, '재고 출고 · 명세서 출력'],
      ['/GrossProfit', 3, 0, '전표별 원가 · 이익'], ['/ReceiptPayment', 3, 1, '매출처 대금 수금'],
      ['/GrossProfitDashboard', 4, 0, '거래처 · 월별 추이'], ['/CustomerLedger', 4, 1, '거래처별 미수 잔액'],
      ['/OutboundReturnPage', 2, 1.6, '돌려받은 물건 반품'],
    ],
    edges: [
      ['/InboundRegisterPage', '/CurrentStockPage', '입고'],
      ['/CustomerPage', '/OutboundRegisterPage'], ['/CurrentStockPage', '/OutboundRegisterPage'],
      ['/OutboundRegisterPage', '/GrossProfit', '원가 · 이익'], ['/OutboundRegisterPage', '/ReceiptPayment', '미수'],
      ['/GrossProfit', '/GrossProfitDashboard'], ['/ReceiptPayment', '/CustomerLedger'],
      ['/OutboundRegisterPage', '/OutboundReturnPage', '반품', { dashed: true }],
    ],
    views: ['/OutboundSearchPage'],
    notes: [
      '매출반품은 원래 재고로 되돌리고 미수 · 매출 · 원가를 반품한 날에 줄입니다. 반품이 붙은 매출은 수정 · 삭제할 수 없습니다.',
      '여신 통제를 켜면 여신한도를 넘기는 매출 · 수금 삭제/감액은 승인을 받아야 반영됩니다.',
      '매출 이익은 매출로 빠진 재고의 원가로 계산합니다.',
    ],
  },
  {
    key: '가공',
    title: '가공 업무 흐름',
    summary: '주문서를 읽어 가공주문을 만들고, 원자재 · 절단 계획을 확정한 뒤 가공 실적을 저장해 가공품 재고를 만듭니다.',
    core: '/AIOrderOptimization',
    lanes: [['AI 가공 (주문서)', 0], ['수기 가공', 2.2]],
    nodes: [
      ['/AIOrderPage', 0, 0, '주문서 PDF · 이미지 읽기'],
      ['/AIOrderManage', 1, 0, '재고 연결 · 최적화로 보내기'],
      ['/AIOrderOptimization', 2, 0, '절단 조합 계산 · 계획 확정'],
      ['/ItemProcessRegister', 3, 0, '계획 불러와 실적 저장'],
      ['/CurrentStockPage', 4, 0, '가공품 재고 확인'],
      ['/ItemProcessMaster', 3, 1.1, '원소재별 가공 규칙'],
      ['/CurrentStockPage#src', 0, 2.2, '가공할 원소재 확인'],
      ['/ItemProcessRegister#manual', 3, 2.2, '원소재 투입 · 가공품 직접 입력'],
      ['/CurrentStockPage#out', 4, 2.2, '가공품 재고 확인'],
    ],
    edges: [
      ['/AIOrderPage', '/AIOrderManage', '주문확정'], ['/AIOrderManage', '/AIOrderOptimization', '보내기'],
      ['/AIOrderOptimization', '/ItemProcessRegister', '계획 확정'],
      ['/ItemProcessRegister', '/CurrentStockPage', '가공품 입고'],
      ['/ItemProcessMaster', '/ItemProcessRegister', '가공 규칙', { dashed: true }],
      ['/ItemProcessMaster', '/ItemProcessRegister#manual', '가공 규칙', { dashed: true }],
      ['/CurrentStockPage#src', '/ItemProcessRegister#manual', '[현재고 조회]로 원소재 선택'],
      ['/ItemProcessRegister#manual', '/CurrentStockPage#out', '가공품 입고'],
    ],
    views: ['/ItemProcessSearch'],
    notes: [
      '품목 진행: 최적화 대기(주문서 통합관리) → 계획확정(AI 가공최적화) → 가공완료(재고가공 등록 저장).',
      '수기 가공: 재고가공 등록에서 [추가] → 가공처 → [현재고 조회]로 원소재 선택 → 가공품 입력. 투입 중량 = 가공품 중량 + 로스가 맞아야 저장됩니다.',
      '수기 가공에는 로스를 넣을 수 없어 [중량 자동맞춤]으로 맞춥니다. 로스 배부는 AI 가공최적화 계획에서 불러온 전표만 됩니다.',
    ],
  },
  {
    key: '재고',
    title: '재고 업무 흐름',
    summary: '기초 · 매입 · 가공으로 들어온 재고를 창고 사이로 옮기고 매출로 내보내며, 모든 움직임은 수불로 확인합니다.',
    core: '/CurrentStockPage',
    nodes: [
      ['/StockStandPage', 0, 0, '처음 보유 재고 입력'], ['/InboundRegisterPage', 0, 1, '매입 입고'], ['/ItemProcessRegister', 0, 2, '가공품 입고'],
      ['/CurrentStockPage', 1, 1, '로트별 현재고 · 원가'],
      ['/InoutmoveRegister', 2, 0, '다른 창고로 이동'], ['/OutboundRegisterPage', 2, 2, '매출 출고'],
    ],
    edges: [
      ['/StockStandPage', '/CurrentStockPage'], ['/InboundRegisterPage', '/CurrentStockPage'], ['/ItemProcessRegister', '/CurrentStockPage'],
      ['/CurrentStockPage', '/InoutmoveRegister', '창고 이동'], ['/CurrentStockPage', '/OutboundRegisterPage', '출고'],
    ],
    views: ['/IniopStockPage', '/InoutmoveSearch'],
    notes: ['재고이동은 원가를 그대로 옮기고, 매출로 빠진 원가로 매출이익을 계산합니다.'],
  },
  {
    key: '자금',
    title: '자금 업무 흐름',
    summary: '매입 · 매출에서 생긴 미지급 · 미수를 수금지급으로 정리하고 어음을 관리한 뒤 마감합니다.',
    core: '/ReceiptPayment',
    nodes: [
      ['/CustomerPage', 0, 0.5, '기초 미수 · 미지급'],
      ['/InboundRegisterPage', 1, 0, '매입 → 미지급 발생'], ['/OutboundRegisterPage', 1, 1, '매출 → 미수 발생'],
      ['/ReceiptPayment', 2, 0.5, '현금 · 상계 · 수표 · 어음'],
      ['/InstrumentStatus', 3, 0, '보관 · 배서 · 결제 · 부도'], ['/CustomerLedger', 3, 1, '거래처별 기초 · 증감 · 기말'],
      ['/MonthClose', 4, 0.5, '정리 후 달 단위 마감'],
    ],
    edges: [
      ['/CustomerPage', '/InboundRegisterPage'], ['/CustomerPage', '/OutboundRegisterPage'],
      ['/InboundRegisterPage', '/ReceiptPayment', '지급'], ['/OutboundRegisterPage', '/ReceiptPayment', '수금'],
      ['/ReceiptPayment', '/InstrumentStatus', '수표 · 어음'], ['/ReceiptPayment', '/CustomerLedger', '잔액 반영'],
      ['/InstrumentStatus', '/MonthClose'], ['/CustomerLedger', '/MonthClose'],
    ],
    views: ['/ReceiptPaymentSearch', '/CustomerBalanceDashboard'],
    notes: [
      '어음 결제 · 할인 · 부도 처리는 수금지급 등록에서 합니다.',
      '채권채무는 전표에서 바로 계산하므로 전표를 고치면 즉시 반영됩니다.',
    ],
  },
  {
    key: '인사',
    title: '인사 업무 흐름',
    summary: '직원 인사기록을 바탕으로 휴가는 결재로 신청 · 승인하고, 급여는 월별로 등록해 대장과 명세서로 확인합니다.',
    nodes: [
      ['/UserInfo', 0, 0.5, '직원 인사기록'],
      ['/LeaveSetting', 1, 0, '연차 · 휴가 기준'], ['/EApproval', 2, 0, '휴가 결재 신청'], ['/EApprovalInbox', 3, 0, '결재자 승인'], ['/LeaveStatus', 4, 0, '승인된 휴가 · 잔여 연차'],
      ['/PayrollItems', 1, 1, '지급항목 · 순서'], ['/PayrollEntry', 2, 1, '월 급여 등록'], ['/PayrollLedger', 3, 1, '월별 급여 대장'], ['/MyPayroll', 4, 1, '본인 급여명세서'],
    ],
    edges: [
      ['/UserInfo', '/LeaveSetting', '휴가'], ['/LeaveSetting', '/EApproval'], ['/EApproval', '/EApprovalInbox'], ['/EApprovalInbox', '/LeaveStatus', '승인'],
      ['/UserInfo', '/PayrollItems', '급여'], ['/PayrollItems', '/PayrollEntry'], ['/PayrollEntry', '/PayrollLedger'], ['/PayrollLedger', '/MyPayroll'],
    ],
    views: [],
    notes: ['나의 휴가에는 결재가 끝난(승인) 휴가만 보입니다.'],
  },
  {
    key: '결재',
    title: '결재 업무 흐름',
    summary: '양식별 결재선을 정해 두면 문서를 작성 · 신청하고 결재선 순서대로 승인 · 반려합니다.',
    nodes: [
      ['/EApprovalForm', 0, 0, '양식별 사용 여부 · 결재선'], ['/EApprovalFormManage', 0, 1, '양식 추가 · 입력칸'],
      ['/EApproval', 1, 0, '문서 작성 · 신청'], ['/EApprovalDrafts', 1, 1, '작성 중인 문서'],
      ['/EApprovalInbox', 2, 0, '결재선 순서대로 승인 · 반려 · 통제 승인'],
      ['/EApprovalMine', 3, 0, '신청한 문서 · 통제 요청 진행 상태'],
    ],
    edges: [
      ['/EApprovalFormManage', '/EApprovalForm', '새 양식'], ['/EApprovalForm', '/EApproval'], ['/EApproval', '/EApprovalDrafts', '임시저장', { dashed: true }],
      ['/EApproval', '/EApprovalInbox', '신청'], ['/EApprovalInbox', '/EApprovalMine', '승인 · 반려'],
    ],
    views: [],
    notes: [
      '회수는 아직 아무도 결재하지 않았을 때만 되며, 임시저장으로 돌아갑니다.',
      '반려 문서는 [다시 작성]으로 같은 내용의 새 문서를 만듭니다.',
    ],
  },
  {
    key: '설정',
    title: '시스템 설정 흐름',
    summary: '처음 도입할 때 이 순서대로 준비하면 바로 매입 · 매출을 시작할 수 있습니다.',
    nodes: [
      ['/Workplace', 0, 0.5, '사업자 정보 · 시스템 시작일'],
      ['/CodeMasterPage', 1, 0, '창고 · 강종 · 표면 · 단위'], ['/ItemMasterPage', 1, 1, '품목코드'],
      ['/CustomerPage', 2, 0, '거래처 · 기초 미수/미지급'], ['/StockStandPage', 2, 1, '보유 재고 입력'],
      ['/EApprovalForm', 3, 0.5, '통제 설정 · 결재선'],
      ['/MonthClose', 4, 0.5, '달 단위 마감'],
    ],
    edges: [
      ['/Workplace', '/CodeMasterPage'], ['/Workplace', '/ItemMasterPage'],
      ['/CodeMasterPage', '/CustomerPage'], ['/ItemMasterPage', '/StockStandPage'],
      ['/CustomerPage', '/EApprovalForm'], ['/StockStandPage', '/EApprovalForm'],
      ['/EApprovalForm', '/MonthClose', '운영'],
    ],
    views: [],
    notes: ['시스템 시작일(사업장관리) 이전 거래는 거래처의 기초 미수 · 미지급(전기이월)으로 봅니다.'],
  },
  {
    key: '관리',
    title: '관리 업무 흐름',
    summary: '고객사와 계정을 만들고 직원별 메뉴 권한 · 통제를 정하며, 서비스 이용 현황을 봅니다.',
    nodes: [
      ['/Company', 0, 0, '고객사 등록 · 라이선스'], ['/User', 1, 0, '로그인 계정 · 권한 등급'],
      ['/UserMenu', 2, 0, '직원별 볼 수 있는 메뉴'], ['/EApprovalForm', 3, 0, '통제 설정 · 결재선'],
      ['/EApprovalInbox', 4, 0, '통제 승인 · 반려'],
    ],
    edges: [['/Company', '/User'], ['/User', '/UserMenu'], ['/UserMenu', '/EApprovalForm'], ['/EApprovalForm', '/EApprovalInbox', '승인요청']],
    views: ['/LicenseRevenue', '/SharedStock', '/AiCost', '/TaxInvoiceUsage'],
    notes: [],
  },
];

// 지금 화면의 대메뉴 이름(매입 · 매출 …)으로 처음 열 탭을 고른다. 홈 · 소통 등 흐름이 없는 대메뉴는 '전체'.
export function defaultFlowKey(group) {
  return PROCESS_FLOWS.some((flow) => flow.key === group) ? group : '전체';
}
