import ReturnRegisterPage from '../returns/ReturnRegisterPage';

// 매출반품 (메뉴: OUTBOUND_RETURN) — 화면은 매입반품과 공용 (pages/returns)
export default function OutboundReturnPage() {
  return <ReturnRegisterPage kind="outbound" />;
}
