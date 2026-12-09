import { lazy, useContext } from "react";
import { BrowserRouter, Navigate, Routes, Route, Outlet, useLocation } from 'react-router-dom';

import MainLayout, { MenuAccessContext } from "./components/layout/MainLayout";
import LoginPage from "./components/auth/LoginPage";
import ErrorBoundary from "./components/common/ErrorBoundary";
// 화면 CSS (Mantine 기본 스타일보다 먼저 — 순서 이유는 pageStyles.js 참고)
import pageStyleModules from './pageStyles';

// Mantine 기본 스타일 
import '@mantine/core/styles.css';

import { pageLoaders } from './utils/pagePreload';
// 화면은 처음 열 때 내려받는다 (탭 보관 · Suspense 는 MainLayout 의 KeepAlivePage)
const HomePage = lazy(pageLoaders['/HomePage']);

const User = lazy(pageLoaders['/User']);
const UserMenu = lazy(pageLoaders['/UserMenu']);
const CustomerPage = lazy(pageLoaders['/CustomerPage']);
const CodeMasterPage = lazy(pageLoaders['/CodeMasterPage']);
const ItemMaster = lazy(pageLoaders['/ItemMasterPage']);
const ItemProcessMaster = lazy(pageLoaders['/ItemProcessMaster']);
const ItemProcessRegister = lazy(pageLoaders['/ItemProcessRegister']);
const ItemProcessSearch = lazy(pageLoaders['/ItemProcessSearch']);
const InboundRegisterPage = lazy(pageLoaders['/InboundRegisterPage']);
const InboundReturnPage = lazy(pageLoaders['/InboundReturnPage']);
const InboundSearchPage = lazy(pageLoaders['/InboundSearchPage']);
const OutboundRegisterPage = lazy(pageLoaders['/OutboundRegisterPage']);
const OutboundReturnPage = lazy(pageLoaders['/OutboundReturnPage']);
const OutboundSearchPage = lazy(pageLoaders['/OutboundSearchPage']);
const StockStandPage = lazy(pageLoaders['/StockStandPage']);
const CurrentStockPage = lazy(pageLoaders['/CurrentStockPage']);
const SharedStock = lazy(pageLoaders['/SharedStock']);
const IniopStockPage = lazy(pageLoaders['/IniopStockPage']);
const AIOrderPage = lazy(pageLoaders['/AIOrderPage']);
const AIOrderOptimization = lazy(pageLoaders['/AIOrderOptimization']);
const AIOrderManage = lazy(pageLoaders['/AIOrderManage']);
const Board = lazy(pageLoaders['/Board']);
const Company = lazy(pageLoaders['/Company']);
const LicenseRevenue = lazy(pageLoaders['/LicenseRevenue']);
const Workplace = lazy(pageLoaders['/Workplace']);
const MonthClose = lazy(pageLoaders['/MonthClose']);
const EApproval = lazy(pageLoaders['/EApproval']);
const EApprovalForm = lazy(pageLoaders['/EApprovalForm']);
const EApprovalFormManage = lazy(pageLoaders['/EApprovalFormManage']);
const LeaveStatus = lazy(pageLoaders['/LeaveStatus']);
const LeaveLedger = lazy(pageLoaders['/LeaveLedger']);
const PayrollEntry = lazy(pageLoaders['/PayrollEntry']);
const PayrollLedger = lazy(pageLoaders['/PayrollLedger']);
const TaxInvoice = lazy(pageLoaders['/TaxInvoice']);
const PayrollItems = lazy(pageLoaders['/PayrollItems']);
const MyPayroll = lazy(pageLoaders['/MyPayroll']);
const AiCost = lazy(pageLoaders['/AiCost']);
const TaxInvoiceUsage = lazy(pageLoaders['/TaxInvoiceUsage']);
const ComingSoon = lazy(pageLoaders['/Notice']);
const PlanUsage = lazy(pageLoaders['/PlanUsage']);
const PrepaidBalance = lazy(pageLoaders['/PrepaidBalance']);
const AIAssistantPage = lazy(pageLoaders['/AIAssistant']);
const UserInfo = lazy(pageLoaders['/UserInfo']);
const InoutmoveRegister = lazy(pageLoaders['/InoutmoveRegister']);
const InoutmoveSearch = lazy(pageLoaders['/InoutmoveSearch']);
const ReceiptPayment = lazy(pageLoaders['/ReceiptPayment']);
const ReceiptPaymentSearch = lazy(pageLoaders['/ReceiptPaymentSearch']);
const InstrumentStatus = lazy(pageLoaders['/InstrumentStatus']);
const CustomerLedger = lazy(pageLoaders['/CustomerLedger']);
const CustomerBalanceDashboard = lazy(pageLoaders['/CustomerBalanceDashboard']);
const GrossProfit = lazy(pageLoaders['/GrossProfit']);
const GrossProfitDashboard = lazy(pageLoaders['/GrossProfitDashboard']);
const ProcessMap = lazy(pageLoaders['/ProcessMap']);
const MockIdeas = lazy(() => import('./pages/mock/MockIdeas')); // MOCK 미리보기 (확인 후 삭제)


// control: 'inbox' | 'mine' — 결재대기함 · 결재완료함(inbox) · 보낸문서함(mine)은 메뉴 권한이 없어도 통제 승인 · 통제 요청이 있으면 연다 (통제 요약을 받을 때까지 기다림)
// anyOf: 이 중 하나라도 있으면 연다 (결재설정 = 양식·결재선(EAPPROVAL_FORM) 또는 통제 설정(CONTROL_MANAGEMENT) 권한 — 탭은 화면이 권한별로 보인다)
const RequireMenuAccess = ({ menuid, anyOf, control, children }) => {
  const access = useContext(MenuAccessContext);
  if (!access.loaded) return null;
  if ((access.companyid === '001' && access.authority === 'MASTER') || access.menuids.includes(menuid)
      || (anyOf || []).some((id) => access.menuids.includes(id))) return children;
  if (control) {
    if (!access.control?.loaded) return null;
    if (access.control[control]) return children;
  }
  return <Navigate to={access.fallbackPath || '/login'} replace />;
};

// 예전 주소 /ControlManagement (북마크 · 내메뉴 · 알림): 통제 설정은 결재 › 결재설정 › [결재 · 통제] 탭(위쪽 승인 통제 구역)으로 옮겼다
//  ?tab=inbox|mine → 결재함 › 통제 승인 / 보낸문서함 › 통제 요청
const ControlManagementRoute = () => {
  const location = useLocation();
  const tab = new URLSearchParams(location.search).get('tab');
  if (tab === 'inbox' || tab === 'mine') {
    return <Navigate to={tab === 'inbox' ? '/EApprovalInbox' : '/EApprovalMine'} state={location.state} replace />;
  }
  return <Navigate to="/EApprovalForm?tab=control" replace />;
};

// 로그인하지 않았으면(토큰 없음) 빈 화면 대신 로그인 화면으로 보낸다
const RequireAuth = ({ children }) => {
  if (!localStorage.getItem('access_token')) return <Navigate to="/login" replace />;
  return children;
};

const menuPage = (menuid, element) => <RequireMenuAccess menuid={menuid}>{element}</RequireMenuAccess>;

function App() {
  return (
    // MantineProvider(테마 · 빨강 기본색)는 main.jsx 에 하나만 둔다
    <ErrorBoundary fullPage>
      <BrowserRouter>
        <Routes>
          {/* 로그인 페이지 */}
          <Route path="/" element={<LoginPage />} />
          <Route path="/login" element={<LoginPage />} />

          {/* 메인 페이지 */}
         <Route element={
            <RequireAuth>
              <MainLayout>
                <Outlet />
              </MainLayout>
            </RequireAuth>
          }>
          <Route path="/HomePage" element={menuPage('HOME', <HomePage />)} />
          {/* 업무 흐름: 로그인한 누구나 (권한 없는 메뉴는 화면 안에서 흐리게) */}
          <Route path="/ProcessMap" element={<ProcessMap />} />
          <Route path="/MockIdeas" element={<MockIdeas />} />{/* MOCK 미리보기 (확인 후 삭제) */}

  
          <Route path="/User" element={menuPage('COMPANY_USER_MANAGEMENT', <User />)} />
          <Route path="/UserMenu" element={menuPage('USER_MENU_PERMISSION', <UserMenu />)} />
          <Route path="/CustomerPage" element={menuPage('DATA_CUSTOMER', <CustomerPage />)} />
          <Route path="/CustomPage" element={menuPage('DATA_CUSTOMER', <CustomerPage />)} />
          <Route path="/CodeMasterPage" element={menuPage('DATA_CODE', <CodeMasterPage />)} />
          <Route path="/ItemMasterPage" element={menuPage('DATA_ITEM', <ItemMaster />)} />
          <Route path="/ItemProcessMaster" element={menuPage('ITEM_PROCESS_MASTER', <ItemProcessMaster />)} />
          <Route path="/ItemProcessRegister" element={menuPage('ITEM_PROCESS_REGISTER', <ItemProcessRegister />)} />
          <Route path="/ItemProcessSearch" element={menuPage('ITEM_PROCESS_SEARCH', <ItemProcessSearch />)} />
          <Route path="/InboundRegisterPage" element={menuPage('INBOUND_REGISTER', <InboundRegisterPage />)} />
          <Route path="/InboundReturnPage" element={menuPage('INBOUND_RETURN', <InboundReturnPage />)} />
          <Route path="/InboundSearchPage" element={menuPage('INBOUND_SEARCH', <InboundSearchPage />)} />
          <Route path="/OutboundRegisterPage" element={menuPage('OUTBOUND_REGISTER', <OutboundRegisterPage />)} />
          <Route path="/OutboundReturnPage" element={menuPage('OUTBOUND_RETURN', <OutboundReturnPage />)} />
          <Route path="/OutboundSearchPage" element={menuPage('OUTBOUND_SEARCH', <OutboundSearchPage />)} />
          <Route path="/StockStandPage" element={menuPage('STOCK_INITIAL', <StockStandPage />)} />
          <Route path="/CurrentStockPage" element={menuPage('STOCK_CURRENT', <CurrentStockPage />)} />
          <Route path="/SharedStock" element={menuPage('SHARED_STOCK', <SharedStock />)} />
          <Route path="/IniopStockPage" element={menuPage('STOCK_HISTORY', <IniopStockPage />)} />
          <Route path="/InoutmoveRegister" element={menuPage('INOUTMOVE_REGISTER', <InoutmoveRegister />)} />
          <Route path="/InoutmoveSearch" element={menuPage('INOUTMOVE_SEARCH', <InoutmoveSearch />)} />
          <Route path="/ReceiptPayment" element={menuPage('RECEIPT_PAYMENT', <ReceiptPayment />)} />
          <Route path="/ReceiptPaymentSearch" element={menuPage('RECEIPT_PAYMENT_SEARCH', <ReceiptPaymentSearch />)} />
          <Route path="/InstrumentStatus" element={menuPage('INSTRUMENT_STATUS', <InstrumentStatus />)} />
          <Route path="/CustomerLedger" element={menuPage('CUSTOMER_LEDGER', <CustomerLedger />)} />
          <Route path="/CustomerBalanceDashboard" element={menuPage('CUSTOMER_BALANCE_DASHBOARD', <CustomerBalanceDashboard />)} />
          <Route path="/GrossProfit" element={menuPage('GROSS_PROFIT', <GrossProfit />)} />
          <Route path="/GrossProfitDashboard" element={menuPage('GROSS_PROFIT_DASHBOARD', <GrossProfitDashboard />)} />
          <Route path="/AIOrderPage" element={menuPage('AI_ORDER_RECOGNITION', <AIOrderPage />)} />
          <Route path="/AIOrderOptimization" element={menuPage('AI_OPTIMIZATION', <AIOrderOptimization />)} />
          <Route path="/AIOrderManage" element={menuPage('AI_ORDER_MANAGEMENT', <AIOrderManage />)} />
          <Route path="/CustomerSupport" element={menuPage('CUSTOMER_SUPPORT', <Board />)} />
          <Route path="/Board" element={menuPage('CUSTOMER_SUPPORT', <Board />)} />
          <Route path="/Workplace" element={menuPage('WORKPLACE_MANAGEMENT', <Workplace />)} />
          <Route path="/MonthClose" element={menuPage('MONTH_CLOSING', <MonthClose />)} />
          {/* 통제관리 = 통제 설정 (승인 · 내 요청은 결재함 · 보낸문서함의 통제 갈래) */}
          <Route path="/ControlManagement" element={<ControlManagementRoute />} />
          {/* 결재 문서 메뉴 5개: 같은 화면을 메뉴별로, 권한도 메뉴마다 (0028 · 0036 결재대기함/결재완료함) */}
          <Route path="/EApproval" element={menuPage('EAPPROVAL', <EApproval box="write" />)} />
          <Route path="/EApprovalDrafts" element={menuPage('EAPPROVAL_DRAFTS', <EApproval box="drafts" />)} />
          <Route path="/EApprovalMine" element={<RequireMenuAccess menuid="EAPPROVAL_MINE" control="mine"><EApproval box="mine" /></RequireMenuAccess>} />
          <Route path="/EApprovalInbox" element={<RequireMenuAccess menuid="EAPPROVAL_INBOX" control="inbox"><EApproval box="inbox" /></RequireMenuAccess>} />
          <Route path="/EApprovalDone" element={<RequireMenuAccess menuid="EAPPROVAL_DONE" control="inbox"><EApproval box="done" /></RequireMenuAccess>} />
          {/* 결재설정 / 휴가설정: 같은 화면을 탭 묶음별로, 권한은 메뉴마다 (결재설정은 전자결재 · 승인 통제 둘 중 하나) */}
          <Route path="/EApprovalFormManage" element={menuPage('EAPPROVAL_FORM_MANAGE', <EApprovalFormManage />)} />
          <Route path="/EApprovalForm" element={<RequireMenuAccess menuid="EAPPROVAL_FORM" anyOf={['CONTROL_MANAGEMENT']}><EApprovalForm screen="approval" /></RequireMenuAccess>} />
          <Route path="/LeaveSetting" element={menuPage('EAPPROVAL_LEAVE_SETTING', <EApprovalForm screen="leave" />)} />
          <Route path="/LeaveStatus" element={menuPage('EAPPROVAL_LEAVE', <LeaveStatus />)} />
          <Route path="/LeaveLedger" element={menuPage('EAPPROVAL_LEAVE_LEDGER', <LeaveLedger />)} />
          <Route path="/PayrollEntry" element={menuPage('PAYROLL', <PayrollEntry />)} />
          <Route path="/PayrollLedger" element={menuPage('PAYROLL_LEDGER', <PayrollLedger />)} />
          <Route path="/TaxInvoice" element={menuPage('TAX_INVOICE', <TaxInvoice />)} />
          <Route path="/PayrollItems" element={menuPage('PAYROLL_ITEMS', <PayrollItems />)} />
          <Route path="/MyPayroll" element={menuPage('PAYROLL_MY', <MyPayroll />)} />
          <Route path="/UserInfo" element={menuPage('USER_MANAGEMENT', <UserInfo />)} />
          <Route path="/Company" element={menuPage('COMPANY_REGISTRATION', <Company />)} />
          <Route path="/LicenseRevenue" element={menuPage('LICENSE_REVENUE', <LicenseRevenue />)} />
          <Route path="/AiCost" element={menuPage('AI_COST', <AiCost />)} />
          <Route path="/TaxInvoiceUsage" element={menuPage('TAX_INVOICE_USAGE', <TaxInvoiceUsage />)} />
          {/* 준비 중 화면: 메뉴 자리와 권한만 먼저 (메뉴 개편 2단계 · 0048) */}
          <Route path="/Notice" element={menuPage('NOTICE', <ComingSoon parent="게시판" title="공지사항" />)} />
          <Route path="/PlanUsage" element={menuPage('PLAN_USAGE', <PlanUsage />)} />
          <Route path="/PrepaidBalance" element={menuPage('PREPAID_BALANCE', <PrepaidBalance />)} />
          <Route path="/AIAssistant" element={menuPage('AI_ASSISTANT', <AIAssistantPage />)} />

          </Route>
        </Routes>
      </BrowserRouter>
    </ErrorBoundary>
  );
}

// 화면 CSS 가 번들 앞쪽(Mantine 앞)에 남도록 붙잡아 둔다 (pageStyles.js 참고)
App.pageStyleModules = pageStyleModules;

export default App;
