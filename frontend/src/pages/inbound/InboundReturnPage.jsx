import ReturnRegisterPage from '../returns/ReturnRegisterPage';

// 매입반품 (메뉴: INBOUND_RETURN) — 화면은 매출반품과 공용 (pages/returns)
export default function InboundReturnPage() {
  return <ReturnRegisterPage kind="inbound" />;
}
