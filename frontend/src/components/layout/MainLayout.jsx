
import { AppShell, Burger, Text, Box, Modal, PasswordInput, Menu, Popover } from '@mantine/core';
import { useDisclosure } from '@mantine/hooks';
import { SidebarNav, ThemeSwitch, firstMenuMatch } from './MainLayoutLink';
import PageTabs from './PageTabs';
import ConfirmDeleteModal from '../common/ConfirmDeleteModal';
import UnsavedConfirmModal from '../common/UnsavedConfirmModal';
import '../../styles/layout/shellTheme.css';
import classes from '../../styles/layout/MainLayout.module.css';
import { Suspense, createContext, memo, useCallback, useContext, useEffect, useEffectEvent, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate, useLocation, useOutlet, UNSAFE_LocationContext as LocationContext } from 'react-router-dom';
import { clearAIOrderPageSession } from '../../pages/ai/AIOrderPageSession';
import { clearAIOrderDraft } from '../../pages/ai/AIOrderDraft';
import {
  IconBell, IconHourglass, IconKey, IconLogout, IconReload, IconSearch, IconSelector, IconShieldLock, IconSitemap, IconUser,
} from '@tabler/icons-react';
import '@mantine/notifications/styles.css';
import { notifications } from '@mantine/notifications';
import axios from 'axios'; // axios 추가
import { IconCheck, IconX } from '@tabler/icons-react'; // 아이콘 추가
import Steel119Logo from './Steel119Logo';
import AIAssistant from './AIAssistant';
import { ShortcutHelp, useRibbonShortcutTitles, useShellShortcuts } from './ShellShortcuts';
import ErrorBoundary from '../common/ErrorBoundary';
import { PagePathContext, anyDirty, clearAllDirty, clearDirty, isDirty } from '../../utils/dirtyRegistry';
import { ACCOUNT_SWITCH_NOTICE_KEY, clearAuthStorage, logoutOnServer } from '../../utils/sessionGuard';
import { apiErrorMessage } from '../../utils/apiError';
import { preloadPage, preloadPagesWhenIdle } from '../../utils/pagePreload';
import { loadMaster } from '../../utils/masterCache';
import { NEED_LEVEL, num as won } from '../../pages/system/prepaidCommon';

export const PageRibbonContext = createContext(null);
const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform);

// 열린 탭의 화면을 계속 띄워 두고(숨김만) 탭마다 리본을 따로 보관한다 → 탭을 옮겨도 화면 상태가 그대로.
// 탭을 닫을 때만 화면이 지워진다.
// 탭이 지금 보이는지 (숨었다가 다시 보이면 화면이 최신 데이터를 다시 불러올 수 있게)
export const PageActiveContext = createContext(true);
// 탭이 화면에 다시 나타난 횟수 (처음 열 때 1, 다른 탭에 갔다 돌아올 때마다 +1)
export const PageActivationContext = createContext(0);

// 마지막으로 받은 메뉴 권한 (로그인 토큰이 같을 때만 쓴다 → 다른 계정 · 재로그인 값은 쓰지 않음)
const MENU_CACHE_KEY = 'user_menuids_cache';
// 토큰 자체를 한 번 더 저장하지 않고 끝부분(서명 일부)만 비교용으로 쓴다
const tokenFingerprint = (token) => String(token || '').slice(-24);
function readCachedMenuids() {
  try {
    const cached = JSON.parse(sessionStorage.getItem(MENU_CACHE_KEY) || 'null');
    const token = localStorage.getItem('access_token');
    return cached && token && cached.token === tokenFingerprint(token) && Array.isArray(cached.menuids) ? cached.menuids : null;
  } catch {
    return null;
  }
}
function writeCachedMenuids(menuids) {
  try {
    sessionStorage.setItem(MENU_CACHE_KEY, JSON.stringify({ token: tokenFingerprint(localStorage.getItem('access_token')), menuids }));
  } catch { /* 저장 공간이 없으면 캐시 없이 동작 */ }
}

// 화면 파일을 받는 짧은 동안 빈 화면 대신 보이는 자리 (아이콘 없이 연한 문구만 — 화면 틀이 바로 보이게)
function PageLoadingPlaceholder() {
  return <div role="status" aria-live="polite"
    style={{ padding: '24px 20px', color: '#8a8f98', fontSize: 13, minHeight: 240 }}>화면을 불러오는 중입니다…</div>;
}

const KeepAlivePage = memo(function KeepAlivePage({ path, active, activation, element, setRibbons }) {
  const ribbonContext = useMemo(() => ({
    registerPageRibbon: (content) => setRibbons((current) => ({ ...current, [path]: content })),
  }), [path, setRibbons]);
  // 숨은 탭에는 마지막으로 보였을 때의 주소를 그대로 준다. useNavigate · useLocation 은 주소가 바뀔 때마다 다시 그려지므로,
  // 그대로 두면 열린 탭 전체가(숨어 있어도) 탭을 옮길 때마다 다시 그려져 이동이 느려진다.
  const liveLocation = useContext(LocationContext);
  const [tabLocation, setTabLocation] = useState(liveLocation);
  if (active && tabLocation !== liveLocation) setTabLocation(liveLocation);
  return <div style={{ display: active ? 'contents' : 'none' }} data-tab-path={path} aria-hidden={active ? undefined : true}>
    <LocationContext.Provider value={active ? liveLocation : tabLocation}>
      <PageActiveContext.Provider value={active}>
        <PageActivationContext.Provider value={activation}>
          <PageRibbonContext.Provider value={ribbonContext}>
            <PagePathContext.Provider value={path}>
              <ErrorBoundary><Suspense fallback={<PageLoadingPlaceholder />}>{element}</Suspense></ErrorBoundary>
            </PagePathContext.Provider>
          </PageRibbonContext.Provider>
        </PageActivationContext.Provider>
      </PageActiveContext.Provider>
    </LocationContext.Provider>
  </div>;
});
export const MenuAccessContext = createContext({ menuids: [], loaded: false, authority: 'USER', fallbackPath: null });

// 메뉴 구성: 대메뉴 > 소제목 > 화면 ('전체화면 목업 V3' 시안 기준 이름 · 순서). icon: NavIcon 이름.
// MenuID 는 그대로 (권한 · 즐겨찾기가 그대로 이어진다). 이름을 바꾸면 backend/sql/migrations 의 메뉴 카탈로그(menuname · sort_order)도 같이 맞춘다.
//  access: 다른 메뉴의 권한을 그대로 쓰는 화면 (MenuID 는 즐겨찾기 저장용)
//  disabled: 화면을 만들기 전 자리 (흐리게 보이고 누를 수 없음)
//  action: 화면 대신 동작 (AI 업무비서 = 오른쪽 대화창 열기)
//  ai: 업무 흐름도의 AI 배지
//  assistant: 옆 메뉴에서 파란 버튼으로 보이는 화면 (AI 업무비서)
//  plan: 준비 중인 화면 — 이름 뒤에 (예정)
const mockdata = [
  {
    // 메인: 대메뉴를 누르면 메인 화면(대시보드)이 열린다 (메뉴 항목 없음 · 권한 HOME)
    label: '메인',
    icon: 'home',
    link: '/HomePage',
    MenuID: 'HOME',
    links: [
      { label: 'AI 업무', links: [
        { label: 'AI 업무비서', link: '/AIAssistant', MenuID: 'AI_ASSISTANT' },
      ] },
      { label: '나의정보', links: [
        { label: '나의급여', link: '/MyPayroll', MenuID: 'PAYROLL_MY' },
        { label: '나의휴가', link: '/LeaveStatus', MenuID: 'EAPPROVAL_LEAVE' },
      ] },
    ],
  },
  {
    label: '결재',
    icon: 'apr',
    links: [
      { label: '전자결재', links: [
        { label: '문서작성', link: '/EApproval', MenuID: 'EAPPROVAL' },
        { label: '임시저장함', link: '/EApprovalDrafts', MenuID: 'EAPPROVAL_DRAFTS' },
        { label: '보낸문서함', link: '/EApprovalMine', MenuID: 'EAPPROVAL_MINE' },
      ] },
      { label: '결재함', links: [
        { label: '결재대기함', link: '/EApprovalInbox', MenuID: 'EAPPROVAL_INBOX' },
        { label: '결재완료함', link: '/EApprovalDone', MenuID: 'EAPPROVAL_DONE' },
      ] },
      { label: '결재관리', links: [
        { label: '양식관리', link: '/EApprovalFormManage', MenuID: 'EAPPROVAL_FORM_MANAGE' },
        // 결재설정: 양식 결재선 + 통제 설정(통제관리 권한) — 둘 중 하나만 있어도 보인다 (탭은 화면이 권한별로)
        { label: '결재설정', link: '/EApprovalForm', MenuID: 'EAPPROVAL_FORM', anyOf: ['EAPPROVAL_FORM', 'CONTROL_MANAGEMENT'] },
      ] },
    ],
  },
  {
    label: '매입',
    icon: 'buy',
    links: [
      { label: '매입관리', links: [
        { label: '매입등록', link: '/InboundRegisterPage', MenuID: 'INBOUND_REGISTER' },
        { label: '매입반품', link: '/InboundReturnPage', MenuID: 'INBOUND_RETURN' },
        { label: '매입현황', link: '/InboundSearchPage', MenuID: 'INBOUND_SEARCH' },
      ] },
    ],
  },
  {
    label: '재고',
    icon: 'stk',
    links: [
      { label: '재고관리', links: [
        { label: '현재고현황', link: '/CurrentStockPage', MenuID: 'STOCK_CURRENT' },
        { label: '재고수불현황', link: '/IniopStockPage', MenuID: 'STOCK_HISTORY' },
        { label: '기초재고등록', link: '/StockStandPage', MenuID: 'STOCK_INITIAL' },
      ] },
      { label: '재고이동', links: [
        { label: '재고이동등록', link: '/InoutmoveRegister', MenuID: 'INOUTMOVE_REGISTER' },
        { label: '재고이동현황', link: '/InoutmoveSearch', MenuID: 'INOUTMOVE_SEARCH' },
      ] },
    ],
  },
  {
    label: '가공',
    icon: 'prc',
    links: [
      { label: 'AI 가공', links: [
        { label: 'AI 주문서인식', link: '/AIOrderPage', MenuID: 'AI_ORDER_RECOGNITION' },
        { label: '주문서관리', link: '/AIOrderManage', MenuID: 'AI_ORDER_MANAGEMENT' },
        { label: '가공최적화', link: '/AIOrderOptimization', MenuID: 'AI_OPTIMIZATION' },
      ] },
      { label: '가공관리', links: [
        { label: '재고가공등록', link: '/ItemProcessRegister', MenuID: 'ITEM_PROCESS_REGISTER' },
        { label: '재고가공현황', link: '/ItemProcessSearch', MenuID: 'ITEM_PROCESS_SEARCH' },
        { label: '가공공정관리', link: '/ItemProcessMaster', MenuID: 'ITEM_PROCESS_MASTER' },
      ] },
    ],
  },
  {
    label: '매출',
    icon: 'sal',
    links: [
      { label: '대시보드', links: [
        { label: '이익현황', link: '/GrossProfitDashboard', MenuID: 'GROSS_PROFIT_DASHBOARD' },
      ] },
      { label: '매출관리', links: [
        { label: '매출등록', link: '/OutboundRegisterPage', MenuID: 'OUTBOUND_REGISTER' },
        { label: '매출반품', link: '/OutboundReturnPage', MenuID: 'OUTBOUND_RETURN' },
        { label: '매출현황', link: '/OutboundSearchPage', MenuID: 'OUTBOUND_SEARCH' },
        { label: '매출이익률분석', link: '/GrossProfit', MenuID: 'GROSS_PROFIT' },
      ] },
      { label: '계산서관리', links: [
        { label: '전자세금계산서', link: '/TaxInvoice', MenuID: 'TAX_INVOICE' },
      ] },
    ],
  },
  {
    label: '자금',
    icon: 'cash',
    links: [
      { label: '대시보드', links: [
        { label: '자금현황', link: '/CustomerBalanceDashboard', MenuID: 'CUSTOMER_BALANCE_DASHBOARD' },
      ] },
      { label: '자금관리', links: [
        { label: '수금지급등록', link: '/ReceiptPayment', MenuID: 'RECEIPT_PAYMENT' },
        { label: '수금지급현황', link: '/ReceiptPaymentSearch', MenuID: 'RECEIPT_PAYMENT_SEARCH' },
        { label: '어음수표현황', link: '/InstrumentStatus', MenuID: 'INSTRUMENT_STATUS' },
      ] },
      { label: '장부관리', links: [
        { label: '거래처원장', link: '/CustomerLedger', MenuID: 'CUSTOMER_LEDGER' },
      ] },
    ],
  },
  {
    label: '인사',
    icon: 'hr',
    links: [
      { label: '인사관리', links: [
        { label: '인사기록부', link: '/UserInfo', MenuID: 'USER_MANAGEMENT' },
      ] },
      { label: '급여관리', links: [
        { label: '급여등록', link: '/PayrollEntry', MenuID: 'PAYROLL' },
        { label: '급여대장', link: '/PayrollLedger', MenuID: 'PAYROLL_LEDGER' },
        { label: '급여설정', link: '/PayrollItems', MenuID: 'PAYROLL_ITEMS' },
      ] },
      { label: '휴가관리', links: [
        { label: '휴가현황', link: '/LeaveLedger', MenuID: 'EAPPROVAL_LEAVE_LEDGER' },
        { label: '휴가설정', link: '/LeaveSetting', MenuID: 'EAPPROVAL_LEAVE_SETTING' },
      ] },
    ],
  },
  {
    label: '게시판',
    icon: 'brd',
    links: [
      { label: '사내게시판', links: [
        { label: '공지사항', link: '/Notice', MenuID: 'NOTICE' },
        { label: '자유게시판', disabled: true },
      ] },
      { label: '고객센터', links: [
        { label: '문의게시판', link: '/CustomerSupport', MenuID: 'CUSTOMER_SUPPORT' },
      ] },
    ],
  },
  {
    label: '설정',
    icon: 'set',
    links: [
      { label: '기초정보', links: [
        { label: '회사정보', link: '/Workplace', MenuID: 'WORKPLACE_MANAGEMENT' },
        { label: '공통코드관리', link: '/CodeMasterPage', MenuID: 'DATA_CODE' },
        { label: '품목코드관리', link: '/ItemMasterPage', MenuID: 'DATA_ITEM' },
        { label: '거래처관리', link: '/CustomerPage', MenuID: 'DATA_CUSTOMER' },
      ] },
      { label: '시스템관리', links: [
        { label: '계정관리', link: '/User', MenuID: 'COMPANY_USER_MANAGEMENT' },
        { label: '권한관리', link: '/UserMenu', MenuID: 'USER_MENU_PERMISSION' },
        { label: '월마감관리', link: '/MonthClose', MenuID: 'MONTH_CLOSING' },
      ] },
      { label: '요금관리', links: [
        { label: '충전금현황', link: '/PlanUsage', MenuID: 'PLAN_USAGE' },
      ] },
    ],
  },
  {
    label: '어드민',
    icon: 'adm',
    links: [
      { label: '서비스관리', links: [
        { label: '고객사관리', link: '/Company', MenuID: 'COMPANY_REGISTRATION' },
        { label: '충전금관리', link: '/PrepaidBalance', MenuID: 'PREPAID_BALANCE' },
      ] },
      { label: '모니터링', links: [
        { label: '사용량현황', link: '/AiCost', MenuID: 'AI_COST' },
        { label: '라이선스현황', link: '/LicenseRevenue', MenuID: 'LICENSE_REVENUE' },
        { label: '타사재고현황', link: '/SharedStock', MenuID: 'SHARED_STOCK' },
      ] },
    ],
  },
];

// 메뉴 트리에서 실제 화면(link 가 있는 항목)만 펼친다
const flattenMenuLinks = (items) => items.flatMap((item) => (item.links ? flattenMenuLinks(item.links) : [item]));

// 업무 흐름 화면(ProcessMap)이 쓰는 메뉴 목록: 주소(소문자) → { 이름 · 주소 · AI 배지 · 대메뉴 }. 메뉴 이름을 바꾸면 흐름도에도 그대로 따라간다.
export const MENU_INDEX = new Map(mockdata.flatMap((group) => flattenMenuLinks(group.links || [])
  .filter((item) => item.link)
  .map((item) => [item.link.toLowerCase(), { label: item.label, link: item.link, ai: Boolean(item.ai), group: group.label }])));

function findMenuLabel(items, path) {
  const normalizePath = (value) => String(value || '').replace(/\/+$/, '').toLowerCase() || '/';
  const normalizedPath = normalizePath(path);
  const canonicalPath = normalizedPath === '/inboundregister'
    ? '/inboundregisterpage'
    : normalizedPath;
  // 예전 주소로 들어와도 같은 메뉴 이름을 보여준다
  const routeLabelAliases = {
    '/inboundregister': '매입등록',
    '/inboundsearch': '매입현황',
    '/board': '문의게시판',
    '/processmap': '업무 흐름',
    '/mockideas': '새 기능 미리보기', // MOCK (확인 후 삭제)
  };


  if (routeLabelAliases[normalizedPath]) return routeLabelAliases[normalizedPath];

  // 하위 섹션까지 내려가며 찾는다. 못 찾으면 '' (경로를 돌려주면 첫 섹션에서 바로 끝나 버린다)
  const found = flattenMenuLinks(items)
    .find((item) => item.link && normalizePath(item.link) === canonicalPath);
  if (found) return found.label;
  return canonicalPath === '/homepage' ? '메인' : path;
}

const isHomePath = (path) => String(path || '').replace(/\/+$/, '').toLowerCase() === '/homepage';

export default function MainLayout({ children }) {
  const [opened, { toggle }] = useDisclosure();
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => {
    try {
      return localStorage.getItem('steel119-sidebar-collapsed') === 'Y';
    } catch {
      return false;
    }
  });
  const [pwModalOpened, { open: openPwModal, close: closePwModal }] = useDisclosure(false);
  // 화면 색(라이트 / 다크)은 헤더 버튼(ThemeSwitch)가 혼자 맡는다 → 전환할 때 이 화면 전체를 다시 그리지 않음
  // 메뉴 검색 (헤더 검색칸 → 왼쪽 옆 메뉴에 결과, Ctrl+K · '/' 로 바로 이동)
  // '/' 는 입력칸 · 표 등 화면 안에 포커스가 없을 때(바탕 · 네비 · 헤더 · 탭줄)만 받는다 → 화면에서 '/' 를 입력하는 데 방해되지 않음
  const [menuQuery, setMenuQuery] = useState('');
  const menuSearchRef = useRef(null);
  const clearMenuQuery = useCallback(() => setMenuQuery(''), []);
  const focusMenuSearch = () => { menuSearchRef.current?.focus(); menuSearchRef.current?.select(); };
  // 다른 탭에서 다른 법인 · 계정으로 로그인해 이 탭을 다시 연 경우 (sessionGuard.installAccountSwitchGuard) 안내
  useEffect(() => {
    let switched = null;
    try { switched = sessionStorage.getItem(ACCOUNT_SWITCH_NOTICE_KEY); sessionStorage.removeItem(ACCOUNT_SWITCH_NOTICE_KEY); } catch { /* 무시 */ }
    if (switched === null) return;
    notifications.show({ title: '로그인 정보 변경', color: 'orange', autoClose: 8000,
      message: `다른 탭에서 ${switched ? `${switched} 법인으로` : '다른 계정으로'} 로그인해 이 화면을 새로 열었고, 저장하지 않은 입력은 반영되지 않았습니다.` });
  }, []);
  useEffect(() => {
    const onKey = (event) => {
      if (event.key !== '/' || event.ctrlKey || event.metaKey || event.altKey || event.isComposing || event.defaultPrevented) return;
      const el = document.activeElement;
      if (el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))) return;
      if (el && el !== document.body && !el.closest?.('[data-shell-chrome]')) return;
      event.preventDefault();
      menuSearchRef.current?.focus();
      menuSearchRef.current?.select();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, []);

  const [pwdForm, setPwdForm] = useState({
    current: '',
    next: '',
    confirm: ''
  });

  const navigate = useNavigate();
  const setSidebarCollapsedSaved = useCallback((next) => {
    setSidebarCollapsed(next);
    try {
      localStorage.setItem('steel119-sidebar-collapsed', next ? 'Y' : 'N');
    } catch {
      // Ignore storage errors; the current page can still toggle the sidebar.
    }
  }, []);
  const toggleSidebar = () => setSidebarCollapsedSaved(!sidebarCollapsed);
  const expandSidebar = useCallback(() => setSidebarCollapsedSaved(false), [setSidebarCollapsedSaved]);
  const location = useLocation();
  const { pathname } = location; // 2. 현재 경로 가져오기
  const outlet = useOutlet();
  const isDashboard = String(pathname || '').replace(/\/+$/, '').toLowerCase() === '/homepage';
  const isInboundWorkspace = [
    '/inboundregisterpage', '/inboundregister', '/inboundsearchpage', '/inboundsearch', '/inboundreturnpage', '/outboundreturnpage',
    '/customerpage', '/itemmasterpage', '/codemasterpage', '/aiorderpage',
    '/currentstockpage', '/iniopstockpage', '/stockstandpage', '/aiordermanage', '/aiorderoptimization', '/itemprocessmaster', '/itemprocessregister', '/itemprocesssearch', '/customersupport', '/board',
    '/outboundregisterpage', '/outboundsearchpage', '/inoutmoveregister', '/inoutmovesearch', '/receiptpayment', '/receiptpaymentsearch', '/instrumentstatus', '/customerledger', '/customerbalancedashboard', '/grossprofit', '/grossprofitdashboard', '/company', '/licenserevenue', '/aicost', '/taxinvoice', '/taxinvoiceusage', '/aiassistant', '/sharedstock', '/user', '/usermenu', '/workplace', '/monthclose', '/userinfo', '/controlmanagement', '/eapproval', '/eapprovaldrafts', '/eapprovalmine', '/eapprovalinbox', '/eapprovaldone', '/eapprovalform', '/eapprovalformmanage', '/leavesetting', '/leavestatus', '/leaveledger', '/payrollentry', '/payrollledger', '/payrollitems', '/mypayroll', '/processmap', '/notice', '/planusage', '/prepaidbalance',
  ].includes(String(pathname || '').replace(/\/+$/, '').toLowerCase());
  // 탭별 화면 / 리본 보관 (key = 경로)
  const [pageCache, setPageCache] = useState({});
  const [ribbons, setRibbons] = useState({});
  const [activations, setActivations] = useState(() => ({ [pathname]: 1 }));
  const [tabState, setTabState] = useState(() => ({
    pathname,
    tabs: [{ path: pathname, label: findMenuLabel(mockdata, pathname) }],
  }));
  if (pathname !== tabState.pathname) {
    setActivations((current) => ({ ...current, [pathname]: (current[pathname] || 0) + 1 }));
    const tab = { path: pathname, label: findMenuLabel(mockdata, pathname) };
    const tabs = tabState.tabs.some((item) => item.path === tab.path)
      ? tabState.tabs
      : [...tabState.tabs, tab];
    setTabState({ pathname, tabs });
  }
  const pageTabs = tabState.tabs;
  // 메인은 왼쪽 고정 탭으로 열고, 업무 탭 줄에는 나머지 화면만 둔다
  const workTabs = useMemo(() => pageTabs.filter((tab) => !isHomePath(tab.path)), [pageTabs]);
  // 탭 순서 바꾸기: 보이는 탭 자리만 새 순서로 채운다 (홈 · 폭이 모자라 숨은 탭 자리는 그대로)
  const commitTabOrder = useCallback((order) => setTabState((current) => {
    const moved = new Set(order);
    const byPath = new Map(current.tabs.map((tab) => [tab.path, tab]));
    let next = 0;
    const tabs = current.tabs.map((tab) => (moved.has(tab.path) ? byPath.get(order[next++]) || tab : tab));
    return { ...current, tabs };
  }), []);

  // 저장하지 않은 변경이 있는 탭을 닫을 때 확인 창 ({ kind: 'one', path } | { kind: 'all' })
  const [pendingClose, setPendingClose] = useState(null);
  // 사업장 전환: 새 토큰을 받아 그 사업장 홈으로 다시 연다 (열린 탭 · 화면은 모두 새로). 다른 탭은 sessionGuard 가 따라 다시 연다.
  const switchSite = useCallback(async (companyid, next = '/HomePage') => {
    try {
      const { data } = await axios.post('/api/switch-site', { companyid }, { headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
      localStorage.setItem('access_token', data.access_token);
      localStorage.setItem('user_company', data.user_company);
      localStorage.setItem('user_companyname', data.user_companyname);
      localStorage.setItem('user_authority', data.user_authority);   // 모스코 MASTER 는 다른 사업장에선 관리자(SUBMASTER)
      try { localStorage.setItem(`last_login_company:${String(data.user_email || '').toLowerCase()}`, data.user_company); } catch { /* 기억 못 해도 전환은 한다 */ }
      clearAIOrderDraft();   // 예전 사업장에서 넘긴 '저장 전' 주문은 새 사업장으로 가져가지 않는다
      clearAllDirty();
      window.location.assign(next);
    } catch (error) {
      notifications.show({ title: '사업장 전환 실패', message: error?.response?.data?.detail || '사업장을 전환하지 못했습니다.', color: 'red' });
    }
  }, []);
  // 화면에서 사업장 전환을 요청할 때 (예: 다른 사업장에서 휴가신청서 → 소속 사업장으로 전환) — components/common/HomeSiteNote
  //  헤더의 사업장 전환과 같이, 저장하지 않은 탭이 있으면 먼저 확인한다 (전환하면 열린 화면이 모두 새로 열린다)
  useEffect(() => {
    const onSwitch = (event) => {
      const { companyid, next = '/HomePage' } = event.detail || {};
      if (!companyid) return;
      if (anyDirty(workTabs.map((tab) => tab.path))) { setPendingClose({ kind: 'site', companyid, next }); return; }
      void switchSite(companyid, next);
    };
    window.addEventListener('erp:switch-site', onSwitch);
    return () => window.removeEventListener('erp:switch-site', onSwitch);
  }, [switchSite, workTabs]);
  const closePageTab = useCallback((event, path, force = false) => {
    event?.stopPropagation?.();
    if (!force && isDirty(path)) { setPendingClose({ kind: 'one', path }); return; }
    clearDirty(path);
    if (String(path || '').replace(/\/+$/, '').toLowerCase() === '/aiorderpage') {
      clearAIOrderPageSession();
    }
    // 주문서 관리 탭을 닫으면 저장 전 주문도 버린다 (탭이 열려 있는 동안은 다른 화면에 다녀와도 유지)
    if (String(path || '').replace(/\/+$/, '').toLowerCase() === '/aiordermanage') {
      clearAIOrderDraft();
    }
    const remaining = pageTabs.filter((tab) => tab.path !== path);
    if (!remaining.length) remaining.push({ path: '/HomePage', label: findMenuLabel(mockdata, '/HomePage') });
    setTabState({ pathname, tabs: remaining });
    // 닫은 탭의 화면과 리본을 지운다 (다시 열면 처음 상태로 시작)
    setPageCache((current) => { const next = { ...current }; delete next[path]; return next; });
    setRibbons((current) => { const next = { ...current }; delete next[path]; return next; });
    if (pathname === path) navigate(remaining[remaining.length - 1].path);
  }, [pageTabs, pathname, navigate]);
  // 탭 모두 닫기 / 현재 탭 제외 모두 닫기: 대시보드(와 지금 탭)만 남기고 나머지 화면과 리본을 지운다 (각 탭을 닫을 때와 같은 정리)
  const closeManyTabs = useCallback((keepCurrent, force = false) => {
    const home = pageTabs.find((tab) => isHomePath(tab.path)) || { path: '/HomePage', label: findMenuLabel(mockdata, '/HomePage') };
    const keep = new Set([home.path, ...(keepCurrent ? [pathname] : [])]);
    const closing = pageTabs.filter((tab) => !keep.has(tab.path)).map((tab) => tab.path);
    if (!closing.length) return;
    if (force !== true && anyDirty(closing)) { setPendingClose({ kind: keepCurrent ? 'others' : 'all' }); return; }
    closing.forEach(clearDirty);
    const paths = closing.map((path) => String(path || '').replace(/\/+$/, '').toLowerCase());
    if (paths.includes('/aiorderpage')) clearAIOrderPageSession();
    if (paths.includes('/aiordermanage')) clearAIOrderDraft();
    const kept = pageTabs.filter((tab) => keep.has(tab.path));
    setTabState({ pathname, tabs: kept.some((tab) => tab.path === home.path) ? kept : [home, ...kept] });
    const pick = (current) => Object.fromEntries(Object.entries(current).filter(([path]) => keep.has(path)));
    setPageCache(pick);
    setRibbons(pick);
    if (!keep.has(pathname)) navigate(home.path);
  }, [pageTabs, pathname, navigate]);
  const closeAllTabs = useCallback((force = false) => closeManyTabs(false, force), [closeManyTabs]);
  const closeOtherTabs = useCallback((force = false) => closeManyTabs(true, force), [closeManyTabs]);
  // 초기화 (헤더 버튼 · Alt+R): 지금 탭 화면만 처음 상태로 다시 띄운다 (다시 그리면서 최신 데이터를 읽음). 저장 안 한 변경이 있으면 먼저 묻는다.
  const refreshCurrentTab = useCallback((force = false) => {
    if (force !== true && isDirty(pathname)) { setPendingClose({ kind: 'refresh', path: pathname }); return; }
    clearDirty(pathname);
    setPageCache((current) => (current[pathname]
      ? { ...current, [pathname]: { ...current[pathname], version: current[pathname].version + 1 } }
      : current));
  }, [pathname]);

  // 전자결재: 내가 결재할 문서 · 최근 반려 (헤더 알림)
  const [eapprSummary, setEapprSummary] = useState(null);
  useEffect(() => {
    if (!localStorage.getItem('access_token')) return undefined;
    let alive = true;
    const loadEappr = () => axios.get('/api/eapproval/summary', { headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } })
      .then(({ data }) => { if (alive) setEapprSummary(data); })
      .catch(() => { /* 알림만 못 보여 줌 */ });
    void loadEappr();
    const onVisible = () => { if (document.visibilityState === 'visible') void loadEappr(); };
    window.addEventListener('eapproval-changed', loadEappr);
    window.addEventListener('menu-permissions-changed', loadEappr);   // 결재함 권한이 바뀌면 알림도 바로 다시
    document.addEventListener('visibilitychange', onVisible);
    const timer = window.setInterval(() => { if (document.visibilityState !== 'hidden') void loadEappr(); }, 60 * 1000);
    return () => {
      alive = false;
      window.removeEventListener('eapproval-changed', loadEappr);
      window.removeEventListener('menu-permissions-changed', loadEappr);
      document.removeEventListener('visibilitychange', onVisible);
      window.clearInterval(timer);
    };
  }, []);

  // 결재 알림 빠른 확인: 5초마다 '바뀐 것이 있나'만 묻고(시각 · 건수 한 줄), 달라졌을 때만 위 두 요약을 다시 받는다
  // → 상대가 결재를 올리거나 처리하면 5초 안에 알림 · 팝업이 뜬다. 다른 탭을 보거나 창을 내려 두면 묻지 않는다.
  useEffect(() => {
    if (!localStorage.getItem('access_token')) return undefined;
    let last = null;
    let busy = false;
    const check = () => {
      if (busy || document.visibilityState === 'hidden') return;
      busy = true;
      axios.get('/api/eapproval/notify-stamp', { headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } })
        .then(({ data }) => {
          const stamp = data?.stamp ?? null;
          if (last !== null && stamp !== last) {
            window.dispatchEvent(new Event('eapproval-changed'));
            window.dispatchEvent(new Event('approval-changed'));
          }
          last = stamp;
        })
        .catch(() => { /* 다음 확인 때 다시 */ })
        .finally(() => { busy = false; });
    };
    check();
    const timer = window.setInterval(check, 5 * 1000);
    return () => window.clearInterval(timer);
  }, []);

  // 승인 통제: 사용 여부 · 승인자 여부 · 대기 건수 (헤더 알림 · 통제관리 메뉴 표시)
  const [controlSummary, setControlSummary] = useState(null);
  const [controlLoaded, setControlLoaded] = useState(false);
  useEffect(() => {
    const token = localStorage.getItem('access_token');
    if (!token) return undefined;
    let alive = true;
    // 받은 요약은 결재함 · 보낸문서함(통제 갈래)과 같이 쓴다 (control:summary) → 화면을 처음 열어도 목록이 바로 시작된다
    const loadControl = () => loadMaster('control:summary', async () => (await axios.get('/api/control/summary', { headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } })).data)
      .then((data) => { if (alive) setControlSummary(data); })
      .catch(() => { /* 알림만 못 보여 줌 */ })
      .finally(() => { if (alive) setControlLoaded(true); });
    void loadControl();
    const onVisible = () => { if (document.visibilityState === 'visible') void loadControl(); };
    window.addEventListener('approval-changed', loadControl);
    window.addEventListener('menu-permissions-changed', loadControl);
    document.addEventListener('visibilitychange', onVisible);
    const timer = window.setInterval(() => { if (document.visibilityState !== 'hidden') void loadControl(); }, 60 * 1000);
    return () => {
      alive = false;
      window.removeEventListener('approval-changed', loadControl);
      window.removeEventListener('menu-permissions-changed', loadControl);
      document.removeEventListener('visibilitychange', onVisible);
      window.clearInterval(timer);
    };
  }, []);

  // 승인요청 안내 창 (매입 · 매출 · 거래처 · 수금지급 저장 · 삭제가 승인요청으로 들어갔을 때)
  const [approvalNotice, setApprovalNotice] = useState(null);
  useEffect(() => {
    const onPending = (event) => setApprovalNotice(event.detail || {});
    window.addEventListener('approval-pending', onPending);
    return () => window.removeEventListener('approval-pending', onPending);
  }, []);

  // 새로고침 · 주소로 바로 들어올 때 권한 응답을 기다리며 빈 화면이 보이지 않도록, 같은 로그인(토큰)에서 마지막으로 받은
  // 메뉴 권한으로 먼저 그린다. 곧바로 서버 응답으로 다시 맞추며(권한이 빠졌으면 그 화면을 닫음), 데이터 권한은 API 마다 서버가 검사한다.
  const [myPermissions, setMyPermissions] = useState(() => readCachedMenuids() || []);
  const [myPermissionsLoaded, setMyPermissionsLoaded] = useState(() => readCachedMenuids() !== null);
  // 게시판 알림 (헤더 종): 문의게시판(운영사 = 답변 기다리는 문의, 고객사 = 내 문의 답변 · 새 공지)
  //   + 사내게시판 공지사항(12/12, 우리 회사 새 공지). 권한 있는 쪽만 받아 한 탭에 합친다. 글을 열면 사라진다.
  const canBoard = myPermissions.includes('CUSTOMER_SUPPORT');
  const canNotice = myPermissions.includes('NOTICE');
  const [boardAlerts, setBoardAlerts] = useState(null);
  useEffect(() => {
    if ((!canBoard && !canNotice) || !localStorage.getItem('access_token')) { setBoardAlerts(null); return undefined; }
    let alive = true;
    const get = (on, url) => (on ? axios.get(url, { headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } })
      .then(({ data }) => data).catch(() => null) : Promise.resolve(null));
    const loadBoard = () => Promise.all([get(canBoard, '/api/board/notifications'), get(canNotice, '/api/company-notice/notifications')])
      .then(([support, company]) => {
        if (!alive || (!support && !company)) return;   // 둘 다 실패하면 알림만 못 보여 줌
        const items = [...(support?.items || []), ...(company?.items || []).map((item) => ({ ...item, area: 'company' }))]
          .sort((a, b) => new Date(b.event_at || 0).getTime() - new Date(a.event_at || 0).getTime());
        setBoardAlerts({ items, count: (support?.count || 0) + (company?.count || 0), support: Boolean(support) });
      });
    void loadBoard();
    const onVisible = () => { if (document.visibilityState === 'visible') void loadBoard(); };
    window.addEventListener('board-changed', loadBoard);
    document.addEventListener('visibilitychange', onVisible);
    const timer = window.setInterval(() => { if (document.visibilityState !== 'hidden') void loadBoard(); }, 60 * 1000);
    return () => {
      alive = false;
      window.removeEventListener('board-changed', loadBoard);
      document.removeEventListener('visibilitychange', onVisible);
      window.clearInterval(timer);
    };
  }, [canBoard, canNotice]);
  // 충전금 알림 (헤더 종): 고객사 = 우리 회사 잔액 부족 · 0원 · 발행 불가(충전금현황 권한), 모스코 = 충전 필요 고객사 · 충전 요청(충전금관리 권한)
  // 충전식 고객사가 아니고 처리할 것도 없으면 탭이 생기지 않는다. 계산서 발행 · AI 사용 · 충전 뒤에는 'prepaid-changed' 로 바로 다시 받는다.
  const canPlanUsage = myPermissions.includes('PLAN_USAGE');
  // 모스코 MASTER 는 메뉴권한 없이 모든 메뉴를 본다 (아래 canSeeMenu 와 같은 규칙). 회사 · 권한은 로그인 정보에서 바로 읽는다
  const canPrepaidAdmin = myPermissions.includes('PREPAID_BALANCE')
    || (String(localStorage.getItem('user_company') || '') === '001' && String(localStorage.getItem('user_authority') || '').toUpperCase() === 'MASTER');
  const [prepaidAlerts, setPrepaidAlerts] = useState(null);
  useEffect(() => {
    if ((!canPlanUsage && !canPrepaidAdmin) || !localStorage.getItem('access_token')) { setPrepaidAlerts(null); return undefined; }
    let alive = true;
    const get = (on, url) => (on ? axios.get(url, { headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } })
      .then(({ data }) => data).catch(() => null) : Promise.resolve(null));
    const loadPrepaid = () => Promise.all([get(canPlanUsage, '/api/prepaid/my/alert'), get(canPrepaidAdmin, '/api/prepaid-admin/alerts')])
      .then(([mine, admin]) => {
        if (!alive) return;
        const showMine = mine?.level ? mine : null;
        const showAdmin = admin && (admin.count || admin.requests?.length) ? admin : null;
        setPrepaidAlerts(showMine || showAdmin ? { mine: showMine, admin: showAdmin } : null);
      });
    void loadPrepaid();
    const onVisible = () => { if (document.visibilityState === 'visible') void loadPrepaid(); };
    window.addEventListener('prepaid-changed', loadPrepaid);
    document.addEventListener('visibilitychange', onVisible);
    const timer = window.setInterval(() => { if (document.visibilityState !== 'hidden') void loadPrepaid(); }, 60 * 1000);
    return () => {
      alive = false;
      window.removeEventListener('prepaid-changed', loadPrepaid);
      document.removeEventListener('visibilitychange', onVisible);
      window.clearInterval(timer);
    };
  }, [canPlanUsage, canPrepaidAdmin]);
  // 알림 줄을 누르면 그 화면을 연다. 모스코는 충전금관리를 '충전 필요' 보기로 연다 (화면이 이미 열려 있으면 이벤트로 바꾼다)
  const openPrepaid = useCallback((admin) => {
    if (admin) try { sessionStorage.setItem('prepaid:filter', 'low'); } catch { /* 보기만 못 바꿈 */ }
    navigate(admin ? '/PrepaidBalance' : '/PlanUsage');
    if (admin) window.dispatchEvent(new Event('prepaid-filter'));
  }, [navigate]);
  // 알림 줄을 누르면 그 게시판에서 글을 연다 (게시판이 아직 안 열렸으면 열릴 때 읽어 간다)
  //   사내 공지 → 공지사항(/Notice), 그 밖 → 문의게시판. [모두 보기]는 문의게시판 권한이 없으면 공지사항으로
  const openBoardPost = useCallback((item) => {
    const company = item ? item.area === 'company' : !canBoard;
    if (item) try { sessionStorage.setItem(company ? 'notice:open' : 'board:open', JSON.stringify({ id: item.id, category: item.category })); } catch { /* 열기만 못 함 */ }
    navigate(company ? '/Notice' : '/CustomerSupport');   // 메뉴와 같은 주소 (다르면 탭이 하나 더 열린다)
    window.dispatchEvent(new Event(company ? 'notice-open' : 'board-open'));
  }, [navigate, canBoard]);

  const [currentAuthority, setCurrentAuthority] = useState(() =>
    String(localStorage.getItem('user_authority') || 'USER').toUpperCase()
  );
  const [currentCompanyId, setCurrentCompanyId] = useState(() =>
    String(localStorage.getItem('user_company') || '')
  );

  const [userInfo] = useState(() => ({
    // 초기값이 있으면 그 값을 사용하고, 없으면 빈 문자열
    name: localStorage.getItem('user_name') || '',
    email: localStorage.getItem('user_email') || '',
    companyname: localStorage.getItem('user_companyname') || '',
  }));
  // 헤더 왼쪽 회사명 = 지금 사업장. 들어갈 수 있는 사업장이 여러 곳이면 눌러서 전환한다 (POST /api/switch-site)
  const [companyName, setCompanyName] = useState(userInfo.companyname);
  const [sites, setSites] = useState([]);   // [{ companyid, companyname }] 본사가 맨 앞

  // 메뉴 즐겨찾기 (사용자별, 서버 usermenufavorite01t 에 저장). 첫 화면을 바로 그리려고 이 브라우저에도 사본을 둔다.
  const favoriteCacheKey = `steel119-menu-favorites:${localStorage.getItem('user_company') || ''}:${userInfo.email}`.toLowerCase();
  const [favoriteIds, setFavoriteIds] = useState(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(favoriteCacheKey) || '[]');
      return Array.isArray(saved) ? saved : [];
    } catch {
      return [];
    }
  });
  const favoriteIdsRef = useRef(favoriteIds);
  const applyFavorites = useCallback((next) => {
    favoriteIdsRef.current = next;
    setFavoriteIds(next);
    try { localStorage.setItem(favoriteCacheKey, JSON.stringify(next)); } catch { /* 저장 공간을 못 쓰면 화면 상태만 유지 */ }
  }, [favoriteCacheKey]);
  useEffect(() => {
    const token = localStorage.getItem('access_token');
    if (!token || !userInfo.email) return undefined;
    let cancelled = false;
    axios.get('/api/user-menu/favorites', { headers: { Authorization: `Bearer ${token}` } })
      .then(({ data }) => { if (!cancelled && Array.isArray(data.menuids)) applyFavorites(data.menuids); })
      .catch((error) => console.error('메뉴 즐겨찾기 조회 실패:', error));
    return () => { cancelled = true; };
  }, [applyFavorites, userInfo.email]);
  const saveFavorites = useCallback((next) => {
    const previous = favoriteIdsRef.current;
    applyFavorites(next);
    axios.put('/api/user-menu/favorites', { menuids: next }, {
      headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` },
    }).catch((error) => {
      console.error('메뉴 즐겨찾기 저장 실패:', error);
      if (favoriteIdsRef.current === next) applyFavorites(previous);
      notifications.show({ title: '즐겨찾기 저장 실패', message: '잠시 후 다시 시도해 주세요.', color: 'red', position: 'bottom-right' });
    });
  }, [applyFavorites]);
  const toggleFavorite = useCallback((menuid) => {
    const previous = favoriteIdsRef.current;
    saveFavorites(previous.includes(menuid) ? previous.filter((id) => id !== menuid) : [...previous, menuid]);
  }, [saveFavorites]);
  // 즐겨찾기 순서 변경: 화면에 보이는 순서 + (권한이 빠져 안 보이는 즐겨찾기는 뒤에 그대로)
  const reorderFavorites = useCallback((visibleOrder) => {
    const rest = favoriteIdsRef.current.filter((id) => !visibleOrder.includes(id));
    saveFavorites([...visibleOrder, ...rest]);
  }, [saveFavorites]);

  // 내 메뉴 권한 다시 읽기: 화면 이동마다 읽지 않고(이동이 느려짐), 창으로 돌아올 때와 권한 저장 직후에만 읽는다.
  // (권한이 빠진 메뉴는 서버가 403 으로 막으므로 다음 확인 때까지 화면에 남아 있어도 안전하다)
  const [permissionsVersion, setPermissionsVersion] = useState(0);
  // navigate 는 주소가 바뀔 때마다 새로 만들어지므로, 아래 권한 읽기가 이동마다 다시 돌지 않게 ref 로 쓴다
  const navigateRef = useRef(navigate);
  useEffect(() => { navigateRef.current = navigate; }, [navigate]);
  useEffect(() => {
    const refresh = () => setPermissionsVersion((value) => value + 1);
    const onVisible = () => { if (document.visibilityState === 'visible') refresh(); };
    window.addEventListener('menu-permissions-changed', refresh);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      window.removeEventListener('menu-permissions-changed', refresh);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    const token = localStorage.getItem('access_token');
    if (!token || !userInfo.email) {
      return undefined;
    }

    axios.get('/api/user-menu/mine', {
      headers: { Authorization: `Bearer ${token}` },
    }).then(({ data }) => {
      if (!cancelled) {
        const nextMenuids = data.menuids || [];
        // 바뀐 게 없으면 같은 배열을 유지해 메뉴 전체를 다시 그리지 않는다
        setMyPermissions((current) => (current.length === nextMenuids.length && current.every((id, index) => id === nextMenuids[index]) ? current : nextMenuids));
        writeCachedMenuids(nextMenuids);
        const authority = String(data.authority || 'USER').toUpperCase();
        setCurrentAuthority(authority);
        localStorage.setItem('user_authority', authority);
        setCurrentCompanyId(String(data.companyid || ''));
        localStorage.setItem('user_company', String(data.companyid || ''));
        if (data.username) localStorage.setItem('user_name', data.username);
        if (data.companyname) { localStorage.setItem('user_companyname', data.companyname); setCompanyName(data.companyname); }
        setSites(Array.isArray(data.sites) ? data.sites : []);
        setMyPermissionsLoaded(true);
      }
    }).catch((error) => {
      console.error('사용자 메뉴 권한 조회 실패:', error);
      if (!cancelled) {
        setMyPermissions([]);
        setMyPermissionsLoaded(true);
        if (error.response?.status === 401) {
          setCurrentAuthority('USER');
          setCurrentCompanyId('');
          ['access_token', 'user_name', 'user_email', 'user_company', 'user_companyname', 'user_authority']
            .forEach((key) => localStorage.removeItem(key));
          navigateRef.current('/login', { replace: true });
        }
      }
    });

    return () => { cancelled = true; };
  }, [permissionsVersion, userInfo.email]);

// 1. 함수 앞에 async를 붙입니다.
const handlePasswordChange = async (e) => {
    e.preventDefault();

    const company = localStorage.getItem('user_company');
    if (!company) {
      notifications.show({
        title: '로그인 정보 갱신 필요',
        message: '회사 정보가 없습니다. 로그아웃한 뒤 다시 로그인해 주세요.',
        color: 'orange',
        position: 'bottom-right',
      });
      return;
    }

    // [로직 추가] 새 비밀번호와 확인용 비밀번호가 일치하는지 프론트에서 먼저 체크
    if (pwdForm.next !== pwdForm.confirm) {
      notifications.show({
        title: '입력 오류',
        message: '새 비밀번호가 일치하지 않습니다.',
        color: '#e62222ff',
        position: 'bottom-right'
      });
      return;
    }

    try {
      const res = await axios.post('/passwordapi/change-password', {
        password: pwdForm.current,    // 사용자가 입력한 현재 비번
        changepassword: pwdForm.next  // 사용자가 입력한 새 비번
      }, {
        headers: {
          Authorization: `Bearer ${localStorage.getItem('access_token') || ''}`,
        },
      });

      if (res.data.success === false) {
        notifications.show({
          title: '변경 실패',
          message: res.data.message, // "현재 비밀번호가 일치하지 않습니다" 출력
          color: '#e62222ff',
          icon: <IconX size={18} />,
          position: 'bottom-right',
        });
        return; // 여기서 중단
      }

      // 서버가 세션을 새로 만들었으면(다른 기기는 로그아웃) 새 토큰으로 바꿔 둔다
      if (res.data.access_token) localStorage.setItem('access_token', res.data.access_token);

      // 최종 성공 시
      notifications.show({
        title: '변경 완료',
        message: '비밀번호를 변경했습니다.',
        color: 'teal',
        icon: <IconCheck size={18} />,
        position: 'bottom-right',
        autoClose: 3000,
      });
      closePwModal();
      setPwdForm({ current: '', next: '', confirm: '' });
      
    } catch (error) {
      console.error('비밀번호 변경 요청 실패:', error);
      // 400: 현재 비밀번호 틀림 · 429: 시도 횟수 초과 · 422: 입력값 오류 → 서버 사유를 그대로
      const errorDetail = typeof error.response?.data?.detail !== 'string' && typeof error.response?.data?.message === 'string'
        ? error.response.data.message
        : apiErrorMessage(error, '비밀번호 변경에 실패했습니다.');
      notifications.show({
        title: '변경 실패',
        message: errorDetail,
        color: '#e62222ff',
        icon: <IconX size={18} />,
        position: 'bottom-right',
      });
    }
  };

  // 3. 페이지 이동 시 스크롤 최상단 이동 로직
  useEffect(() => {
    window.scrollTo(0, 0);
    // 만약 특정 컨테이너 내부 스크롤이라면 아래 코드 사용
    // const contentElement = document.querySelector(`.${classes.contentCard}`);
    // if (contentElement) contentElement.scrollTop = 0;
  }, [pathname]);

  useEffect(() => {
    if (!userInfo.name || !userInfo.email) {
      navigate('/');
    }
  }, [userInfo, navigate]);

  const handleLogout = () =>{
    clearAIOrderPageSession();
    clearAIOrderDraft();
    logoutOnServer();   // 서버 세션도 끊는다 (기다리지 않음 · 실패해도 무시)
    clearAuthStorage();
    navigate('/login');
  }


const isPlatformMaster = currentCompanyId === '001' && currentAuthority === 'MASTER';
// AI 업무비서: 메뉴권한(AI_ASSISTANT)이 있는 사람만 — 모스코 전용 메뉴라 모스코 · 모스코 사업장 계정만 받을 수 있다 (서버가 막음)
const canUseAssistant = isPlatformMaster || (myPermissionsLoaded && myPermissions.includes('AI_ASSISTANT'));
// 결재대기함 · 결재완료함 · 보낸문서함: 전자결재 권한이 없어도 통제 승인(승인자 · 통제관리 권한자) / 통제 요청(통제를 쓰는 회사 직원)이 있으면 열린다
const controlBoxes = { inbox: Boolean(controlSummary?.is_approver), mine: Boolean(controlSummary?.active) };   // 결재함 = 결재선에 있는 직원, 보낸문서함 = 통제를 쓰는 회사 직원 (회사 전체 관리는 결재설정 › 진행 문서)
const canSeeMenu = (link) => {
  // 모든 메뉴는 메뉴권한으로 (모스코 전용 메뉴는 모스코 · 모스코 사업장 계정만 받을 수 있다 — 서버가 막음). 모스코 MASTER 는 전체.
  if ((link.link === '/EApprovalInbox' || link.link === '/EApprovalDone') && controlBoxes.inbox) return true;
  if (link.link === '/EApprovalMine' && controlBoxes.mine) return true;
  // AI 업무비서: 대화창과 같은 조건
  if (link.MenuID === 'AI_ASSISTANT') return canUseAssistant;
  if (isPlatformMaster) return true;
  if (link.anyOf) return link.anyOf.some((id) => myPermissions.includes(id));
  const required = link.access || link.MenuID;   // access: 다른 메뉴의 권한을 그대로 쓰는 화면 (지금은 없음 — 0028 부터 화면마다 권한)
  return !required || myPermissions.includes(required);
};
// 화면이 아직 없는 메뉴(disabled)는 비활성으로 보인다. 섹션은 비활성 메뉴만 있어도 보이지만,
// 대메뉴는 실제로 열 수 있는 화면이 하나도 없으면 숨긴다 (예: 권한 없는 사용자의 어드민).
const hasEnabledLink = (item) => (item.links ? item.links.some(hasEnabledLink) : !item.disabled);
const filterMenu = (items, depth = 0) => items
  .map((item) => {
    if (!item.links) return item;
    const links = filterMenu(item.links, depth + 1);
    // 메인처럼 대메뉴 자체가 화면이면: 그 화면 권한이 없으면 펼치기만, 볼 수 있는 하위 메뉴가 없으면 바로 열리는 메뉴로
    if (depth === 0 && item.link && !canSeeMenu(item)) return { ...item, link: undefined, links };
    if (depth === 0 && item.link && !links.length) return { ...item, links: undefined };
    return { ...item, links };
  })
  .filter((item) => {
    if (!item.links) return item.disabled || canSeeMenu(item);
    // 메인처럼 대메뉴 자체가 화면인 경우: 그 화면 권한만 있어도 보인다
    if (depth === 0) return item.links.some(hasEnabledLink) || Boolean(item.link && canSeeMenu(item));
    return item.links.length > 0;
  });
const visibleMockdata = filterMenu(mockdata);

  // 단축키 (F1 단축키 표 · 리본 F3~F9 · 탭 Alt+…): ShellShortcuts.jsx
  const headerActionsRef = useRef(null);
  const [helpOpen, setHelpOpen] = useState(false);
  const tabOrder = [pageTabs.find((tab) => isHomePath(tab.path))?.path || '/HomePage', ...workTabs.map((tab) => tab.path)];
  const goTab = (step) => {
    const index = tabOrder.indexOf(pathname);
    const next = tabOrder[(Math.max(index, 0) + step + tabOrder.length) % tabOrder.length];
    if (next && next !== pathname) navigate(next);
  };
  useShellShortcuts(headerActionsRef, {
    toggleHelp: () => setHelpOpen((value) => !value),
    prevTab: () => goTab(-1),
    nextTab: () => goTab(1),
    refreshTab: () => refreshCurrentTab(),
    closeTab: () => { if (!isHomePath(pathname)) closePageTab(null, pathname); },
    home: () => navigate('/HomePage'),
    search: focusMenuSearch,
    favorite: (index) => {
      const byId = new Map();
      const walk = (list) => list.forEach((item) => { if (item.links) walk(item.links); else if (item.MenuID && item.link && !item.disabled) byId.set(item.MenuID, item); });
      walk(visibleMockdata);
      const item = favoriteIds.map((id) => byId.get(id)).filter(Boolean)[index];
      if (item) navigate(item.link);
    },
  });
  useRibbonShortcutTitles(headerActionsRef, [pathname]);
  // 업무흐름도: 지금 화면의 대메뉴 흐름으로 연다
  const openProcessMap = () => {
    if (/^\/processmap\/*$/i.test(pathname)) return;
    const group = MENU_INDEX.get(String(pathname).replace(/\/+$/, '').toLowerCase())?.group || '전체';
    navigate(`/ProcessMap?flow=${encodeURIComponent(group)}&from=${encodeURIComponent(pathname)}`);
  };


const firstAccessiblePath = flattenMenuLinks(visibleMockdata)
  .find((item) => item.link && item.link !== '/HomePage')?.link;
const noAccessibleMenus = !isPlatformMaster
  && myPermissionsLoaded
  && !myPermissions.includes('HOME')
  && !firstAccessiblePath;

useEffect(() => {
  if (!isDashboard || isPlatformMaster || !myPermissionsLoaded || myPermissions.includes('HOME')) return;
  if (firstAccessiblePath) {
    navigate(firstAccessiblePath, { replace: true });
  }
}, [currentAuthority, firstAccessiblePath, isDashboard, isPlatformMaster, myPermissions, myPermissionsLoaded, navigate]);

// 로그인 후 브라우저가 한가할 때, 열 수 있는 메뉴 화면 코드를 메뉴 순서대로(매입 → 매출 → …) 미리 받아 둔다 → 처음 눌러도 바로 열린다
const preloadPathList = (myPermissionsLoaded || isPlatformMaster)
  ? flattenMenuLinks(visibleMockdata).filter((item) => item.link && !item.disabled).map((item) => item.link).join('|')
  : '';
useEffect(() => (preloadPathList ? preloadPagesWhenIdle(preloadPathList.split('|')) : undefined), [preloadPathList]);


// 대시보드 권한이 없으면 대시보드 화면을 띄우지 않고 안내 문구만 보인다
const dashboardBlocked = isDashboard && !isPlatformMaster && (!myPermissionsLoaded || !myPermissions.includes('HOME'));
// 처음 여는 탭이면 화면을 보관한다. 이미 열린 탭이라도 조건(주소 ?…, 전달값)을 들고 다시 열리면 새로 시작한다.
const cachedPage = pageCache[pathname];
const opensWithParams = Boolean(location.search) || location.state != null;
// (닫은 탭은 이동이 끝나기 전 한 번 더 그려질 때 다시 보관되지 않도록, 열린 탭 목록에 있을 때만)
const isOpenTab = pageTabs.some((tab) => tab.path === pathname);
if (!dashboardBlocked && outlet && isOpenTab && (!cachedPage || (opensWithParams && cachedPage.locationKey !== location.key))) {
  setPageCache((current) => ({
    ...current,
    [pathname]: { element: outlet, locationKey: location.key, version: (current[pathname]?.version || 0) + 1 },
  }));
}

// 값이 같으면 같은 객체를 유지한다 — 새 객체면 이 값을 읽는 화면(대시보드 등)이 숨어 있어도 탭 이동마다 다시 그려진다
const fallbackPath = firstAccessiblePath || '/HomePage';
// 지금 사용자가 열 수 있는 화면 주소(소문자) — 업무 흐름에서 권한 없는 메뉴를 흐리게 보일 때 쓴다
const visiblePathList = flattenMenuLinks(visibleMockdata).filter((item) => item.link && !item.disabled).map((item) => item.link.toLowerCase()).join('|');
const visiblePaths = useMemo(() => new Set(visiblePathList ? visiblePathList.split('|') : []), [visiblePathList]);
const menuAccessContextValue = useMemo(() => ({
  menuids: myPermissions,
  loaded: myPermissionsLoaded,
  authority: currentAuthority,
  companyid: currentCompanyId,
  fallbackPath,
  visiblePaths,
  control: { loaded: controlLoaded, inbox: controlBoxes.inbox, mine: controlBoxes.mine },
}), [currentAuthority, currentCompanyId, fallbackPath, myPermissions, myPermissionsLoaded, visiblePaths, controlLoaded, controlBoxes.inbox, controlBoxes.mine]);

//   /* 잠시 주석처리 */
// const links = useMemo(() => {
//   return mockdata.map((group) => {
//     // 1. 하위 메뉴(links)가 있는 그룹 처리
//     if (group.links) {
//       const updatedSubLinks = group.links.map((sub) => ({
//         ...sub,
//         // 권한이 없으면 disabled: true
//         disabled: !myPermissions.includes(sub.MenuID)
//       }));

//       return <LinksGroup {...group} links={updatedSubLinks} key={group.label} />;
//     }

//     // 2. 단일 메뉴(Home 등) 처리
//     const isDisabled = group.MenuID !== null && !myPermissions.includes(group.MenuID);
//     return <LinksGroup {...group} disabled={isDisabled} key={group.label} />;
//   });
// }, [myPermissions]);


  // 옆 메뉴 맨 위 = 지금 사업장. 들어갈 수 있는 사업장이 여러 곳이면 눌러서 전환한다 (같은 법인 그룹에서 이 계정에 체크된 사업장)
  const companyBadge = (name) => <span className={classes.coMark} aria-hidden="true">{String(name || '').replace(/^\s*(\(주\)|㈜|주식회사)\s*/, '').charAt(0)}</span>;
  const companySwitch = companyName && (sites.length > 1 ? (
    <Menu position="bottom-start" offset={6} withinPortal shadow="none" classNames={{ dropdown: classes.shellMenu, item: classes.shellMenuItem }}>
      <Menu.Target>
        <button type="button" className={`${classes.co} ${classes.coButton}`} title={companyName} aria-label={`사업장 전환 (지금: ${companyName})`}>
          {companyBadge(companyName)}<span className={classes.coName}>{companyName}</span><IconSelector size={18} stroke={1.75} />
        </button>
      </Menu.Target>
      <Menu.Dropdown>
        <div className={classes.shellMenuLabel}>사업장 전환</div>
        {sites.map((site) => {
          const current = site.companyid === currentCompanyId;
          return <Menu.Item key={site.companyid} className={current ? classes.siteCurrent : undefined} aria-current={current ? 'true' : undefined}
            leftSection={companyBadge(site.companyname || site.companyid)} rightSection={current ? <IconCheck size={16} stroke={1.75} /> : null}
            onClick={() => {
              if (current) return;
              if (anyDirty(workTabs.map((tab) => tab.path))) { setPendingClose({ kind: 'site', companyid: site.companyid }); return; }
              void switchSite(site.companyid);
            }}>{site.companyname || site.companyid}</Menu.Item>;
        })}
      </Menu.Dropdown>
    </Menu>
  ) : <div className={classes.co} title={companyName}>{companyBadge(companyName)}<span className={classes.coName}>{companyName}</span></div>);

  return (
    <>
    <AppShell
      layout="default"
      transitionDuration={220}
      transitionTimingFunction="ease"
      className={`${classes.shell} ${isInboundWorkspace || isDashboard ? classes.appShellInbound : ''} ${sidebarCollapsed ? `${classes.sidebarCollapsed} steel119-sidebar-collapsed` : ''}`}
      header={{ height: 52 }}
      navbar={{
        width: sidebarCollapsed ? 64 : 264,
        breakpoint: 'sm',
        collapsed: { mobile: !opened },
      }}
      padding="sm"
    >
      <AppShell.Header className={classes.appHeader} data-shell-chrome="">
        <Burger className={classes.mobileBurger} opened={opened} onClick={toggle} hiddenFrom="sm" size="sm" />

        <button type="button" className={classes.logoLink} aria-label="스틸119 메인으로" onClick={() => navigate('/HomePage')}>
          <Steel119Logo className={classes.brandLockup} redClass={classes.lgRed} inkClass={classes.lgInk} />
        </button>
        <label className={classes.hsearch}>
          <IconSearch size={18} stroke={1.75} />
          <input ref={menuSearchRef} type="text" placeholder="메뉴 검색" autoComplete="off" aria-label="메뉴 검색 (Ctrl+K)" value={menuQuery}
            onChange={(event) => { setMenuQuery(event.target.value); if (sidebarCollapsed && event.target.value) expandSidebar(); }}
            onKeyDown={(event) => {
              if (event.key === 'Escape') { setMenuQuery(''); event.currentTarget.blur(); return; }
              // Enter: 맨 위 결과를 연다 (한글 조합을 끝내는 Enter 는 제외)
              if (event.key !== 'Enter' || event.nativeEvent.isComposing || event.keyCode === 229) return;
              const match = firstMenuMatch(visibleMockdata, menuQuery);
              if (match?.link) { setMenuQuery(''); event.currentTarget.blur(); navigate(match.link); }
            }} />
          <kbd>{IS_MAC ? '⌘+K' : 'Ctrl+K'}</kbd>
        </label>

        <div className={classes.hright}>
          <div className={classes.ribbon} role="toolbar" aria-label="화면 명령">
            <button type="button" className={classes.ribbonButton} title="초기화 (Alt+R)" disabled={!pageCache[pathname]} onClick={() => refreshCurrentTab()}>
              <IconReload size={17} stroke={1.75} />초기화
            </button>
            <Box ref={headerActionsRef} className={classes.headerActions}>
              {ribbons[pathname] ?? null}
            </Box>
            <button type="button" className={classes.ribbonButton} title="현재 탭 닫기 (Alt+W)" disabled={isDashboard} onClick={() => closePageTab(null, pathname)}>
              <IconX size={17} stroke={1.75} />닫기
            </button>
          </div>
          <span className={classes.hsep} aria-hidden="true" />
          <ShortcutHelp opened={helpOpen} onChange={setHelpOpen} />
          <button type="button" className={classes.headerButton} title="업무흐름도" aria-label="업무흐름도"
            onPointerEnter={() => preloadPage('/ProcessMap')} onFocus={() => preloadPage('/ProcessMap')} onClick={openProcessMap}>
            <IconSitemap size={20} stroke={1.75} />
          </button>
          <ThemeSwitch className={classes.headerButton} />
          {(controlSummary?.active || eapprSummary?.enabled || boardAlerts || prepaidAlerts) && <ApprovalBell summary={controlSummary?.active ? controlSummary : null} eappr={eapprSummary?.enabled ? eapprSummary : null}
            board={boardAlerts} onOpenBoard={openBoardPost} prepaid={prepaidAlerts} onOpenPrepaid={openPrepaid}
            seenKey={`steel119-prepaid-seen:${currentCompanyId}:${userInfo.email}`.toLowerCase()}
            onOpen={(item) => navigate(item?.mine || !controlBoxes.inbox ? '/EApprovalMine' : '/EApprovalInbox', { state: { request: item || null } })}
            onOpenEappr={(item, mine) => navigate(mine ? '/EApprovalMine' : '/EApprovalInbox', { state: { doc: item || null } })} />}
          {/* 결재 알림 팝업: 켜 둔 동안 새로 생긴 결재 요청 · 내 건 결과 (어느 메뉴에서든 헤더 알림 아래에 뜬다) */}
          <ApprovalToasts eappr={eapprSummary?.enabled ? eapprSummary : null} control={controlSummary?.active ? controlSummary : null}
            onGo={(go) => {
              if (go.box) { navigate(go.box === 'inbox' ? '/EApprovalInbox' : '/EApprovalMine'); return; }
              const path = go.mine ? '/EApprovalMine' : '/EApprovalInbox';
              navigate(path, { state: go.request ? { request: go.request } : { doc: go.doc } });
            }} />
          <Menu position="bottom-end" offset={6} withinPortal shadow="none" classNames={{ dropdown: classes.shellMenu, item: classes.shellMenuItem, divider: classes.shellMenuDivider }}>
            <Menu.Target>
              <button type="button" className={classes.ubtn} aria-label="내 계정">
                <span className={classes.uav}><IconUser size={16} stroke={2.2} /></span>
                <span className={classes.uname}>{userInfo.name ? `${userInfo.name}님` : '사용자'}</span>
              </button>
            </Menu.Target>
            <Menu.Dropdown>
              <div className={classes.uh}>
                <b>{userInfo.name ? `${userInfo.name}님` : '사용자'}</b>
                {userInfo.email && <span>{userInfo.email}</span>}
              </div>
              <Menu.Divider />
              <Menu.Item leftSection={<IconKey size={16} stroke={1.75} />} onClick={openPwModal}>비밀번호 변경</Menu.Item>
              <Menu.Item className={classes.logoutItem} leftSection={<IconLogout size={16} stroke={1.75} />} onClick={handleLogout}>로그아웃</Menu.Item>
            </Menu.Dropdown>
          </Menu>
        </div>

        <UnsavedConfirmModal opened={Boolean(pendingClose)} onClose={() => setPendingClose(null)}
          onConfirm={() => {
            const target = pendingClose;
            setPendingClose(null);
            if (target?.kind === 'all') closeAllTabs(true);
            else if (target?.kind === 'others') closeOtherTabs(true);
            else if (target?.kind === 'refresh') { if (target.path === pathname) refreshCurrentTab(true); }
            else if (target?.kind === 'site') void switchSite(target.companyid, target.next);
            else if (target?.path) closePageTab(null, target.path, true);
          }}
          target={pendingClose?.kind === 'one' || pendingClose?.kind === 'refresh' ? findMenuLabel(mockdata, pendingClose.path) : undefined} />

        <ConfirmDeleteModal opened={Boolean(approvalNotice)} onClose={() => setApprovalNotice(null)}
          onConfirm={() => {   // 보낸문서함 › 통제 요청을 열고 방금 올린 요청을 골라 둔다
            const requestno = approvalNotice?.requestno;
            setApprovalNotice(null);
            navigate('/EApprovalMine', { state: { request: requestno ? { requestno } : null } });
          }}
          icon={<IconHourglass size={24} stroke={1.8} />} title={`${approvalNotice?.label ? `${approvalNotice.label} ` : ''}승인 요청 완료`}
          target={approvalNotice?.requestno} message={`${approvalNotice?.reason_text ? `${approvalNotice.reason_text} ` : ''}승인을 요청했으며, 승인되면 자동으로 반영됩니다.`}
          note="진행 상황은 결재 › 보낸문서함에서 확인할 수 있습니다." cancelLabel="닫기" confirmLabel="내 요청 보기" />

        <Modal opened={pwModalOpened} onClose={closePwModal} centered size={380} withCloseButton={false} padding={0} radius={16}
          overlayProps={{ backgroundOpacity: 0.2 }} classNames={{ content: classes.pwModal }}>
          <form onSubmit={handlePasswordChange}>
            <div className={classes.pwTop}>
              <span className={classes.pwIcon} aria-hidden="true"><IconShieldLock size={24} stroke={1.8} /></span>
              <h2>비밀번호 변경</h2>
              <p>현재 비밀번호를 확인한 뒤 새 비밀번호로 바꿉니다.</p>
            </div>
            <div className={classes.pwFields}>
              <PasswordInput label="현재 비밀번호" placeholder="현재 비밀번호" required data-autofocus autoComplete="current-password"
                value={pwdForm.current} onChange={(e) => setPwdForm({ ...pwdForm, current: e.target.value })} />
              <PasswordInput label="새 비밀번호" placeholder="새 비밀번호" required autoComplete="new-password"
                value={pwdForm.next} onChange={(e) => setPwdForm({ ...pwdForm, next: e.target.value })} />
              <PasswordInput label="새 비밀번호 확인" placeholder="새 비밀번호 다시 입력" required autoComplete="new-password"
                value={pwdForm.confirm} onChange={(e) => setPwdForm({ ...pwdForm, confirm: e.target.value })}
                error={pwdForm.confirm && pwdForm.next !== pwdForm.confirm ? '새 비밀번호가 일치하지 않습니다.' : null} />
            </div>
            <div className={classes.pwActions}>
              <button type="button" className={classes.pwCancel} onClick={closePwModal}>취소</button>
              <button type="submit" className={classes.pwSubmit}
                disabled={!pwdForm.current || !pwdForm.next || pwdForm.next !== pwdForm.confirm}>변경하기</button>
            </div>
          </form>
        </Modal>
      </AppShell.Header>

      <AppShell.Navbar className={classes.navBar} p={0} data-shell-chrome="">
        <SidebarNav items={visibleMockdata} pathname={pathname} navKey={location.key} collapsed={sidebarCollapsed} onToggleSidebar={toggleSidebar} onExpand={expandSidebar}
          query={menuQuery} onClearQuery={clearMenuQuery} loaded={myPermissionsLoaded || isPlatformMaster} company={companySwitch}
          favoriteIds={favoriteIds} onToggleFavorite={toggleFavorite} onReorderFavorites={reorderFavorites} />
      </AppShell.Navbar>

      <AppShell.Main className={`${classes.appMain} ${isDashboard ? classes.appMainDashboard : isInboundWorkspace ? classes.appMainInbound : ''}`}>
        <PageTabs tabs={workTabs} pathname={pathname} homeActive={isDashboard} onOpen={navigate} onClose={closePageTab}
          onCloseOthers={closeOtherTabs} onCloseAll={closeAllTabs} onReorder={commitTabOrder} />
        {/* 클래스 적용 */}
        <div className={`${classes.contentCard} ${isDashboard ? classes.dashboardContentCard : isInboundWorkspace ? classes.inboundContentCard : ''}`}>
          <MenuAccessContext.Provider value={menuAccessContextValue}>
            {dashboardBlocked && (!myPermissionsLoaded
              ? <Text c="dimmed" ta="center" mt="xl">메뉴 권한을 확인하고 있습니다.</Text>
              : <Text c="dimmed" ta="center" mt="xl">
                  {noAccessibleMenus
                    ? '접근할 수 있는 메뉴가 없습니다. 관리자에게 메뉴 권한을 요청해 주세요.'
                    : '대시보드 권한이 없어 허용된 메뉴로 이동합니다.'}
                </Text>)}
            {Object.entries(pageCache).map(([path, entry]) => (
              <KeepAlivePage key={`${path}#${entry.version}`} path={path} active={path === pathname && !dashboardBlocked} activation={activations[path] || 0}
                element={entry.element} setRibbons={setRibbons} />
            ))}
          </MenuAccessContext.Provider>
        </div>
      </AppShell.Main>
      {canUseAssistant && <AIAssistant hideTab={String(pathname || '').replace(/\/+$/, '').toLowerCase() === '/aiassistant'} />}
    </AppShell>
  </>
  );

}


// ── 헤더 알림 (종) — 시안 '헤더 알림' 기준 ─────────────────────────
// 한 목록으로 보인다 (전자결재 · 통제 공통 규칙, 줄 색 · 태그로 구분):
//  내 차례인 결재 요청 · 반려된 내 건(최근 2주) = 처리할 일 → 색 바탕 + 점, 숫자에 포함
//  최종 승인된 내 건(최근 7일) = 결과 안내 → 회색 줄, 숫자에서 제외
//  진행 중인 내 건 · 내가 회수한 건은 알리지 않는다 (보낸문서함에서 확인). 줄을 누르면 그 화면에서 연다.
const BELL_RESULT = { APPROVED: '승인', REJECTED: '반려' };
// 게시판 알림 태그: 문의 종류 · 상태
const BOARD_LABEL = { stock: '재고문의', system: '시스템문의', notice: '공지사항' };
const BOARD_TAG = {
  inquiry: (item) => `${BOARD_LABEL[item.category] || '문의'} · ${item.status === 'followup' ? '추가문의' : '새 문의'}`,
  answer: (item) => `${BOARD_LABEL[item.category] || '문의'} · 답변`,
  notice: () => '새 공지',
  company: () => '사내 공지',
};
const KST_PARTS = (value) => Object.fromEntries(new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
}).formatToParts(value).map((part) => [part.type, part.value]));
// 오늘은 시간만 (오후 4:40) · 어제 · 11월 27일 (한국 시간)
const bellTime = (value) => {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  const at = KST_PARTS(date);
  const now = KST_PARTS(new Date());
  const yesterday = KST_PARTS(new Date(Date.now() - 24 * 60 * 60 * 1000));
  const sameDay = (a, b) => a.year === b.year && a.month === b.month && a.day === b.day;
  const hour = Number(at.hour);
  if (sameDay(at, now)) return `${hour < 12 ? '오전' : '오후'} ${hour % 12 || 12}:${at.minute}`;
  return sameDay(at, yesterday) ? '어제' : `${Number(at.month)}월 ${Number(at.day)}일`;
};

// ── 결재 알림 팝업 (헤더 알림 바로 아래) ─────────────────────────────
// ERP 를 켜 둔 동안 '내가 결재할 차례'가 새로 생겼을 때만 띄운다 (결재자 전용).
// 요청자에게는 띄우지 않는다 — 내 건의 반려 · 승인 결과는 종 알림 · 보낸문서함에서 본다.
// 헤더 알림 자료(전자결재 · 통제 요약)를 그대로 쓴다 — 5초 빠른 확인에서 바뀐 것이 있을 때 새로 받는다.
// 처음 받은 목록은 기준으로만 기억한다 (로그인 · 새로고침 전에 쌓여 있던 건은 종 알림에서 본다).
const TOAST_MS = 8000;
const TOAST_BADGE = { todo: '결', rejected: '반', approved: '승' };
const TOAST_HEAD = {
  todo: (n) => (n > 1 ? `새 결재 요청 ${n}건` : '새 결재 요청'),
  rejected: (n) => (n > 1 ? `결재 반려 ${n}건` : '결재 반려'),
  approved: (n) => (n > 1 ? `결재 승인 ${n}건` : '결재 승인'),
};
function toastEvents(source, data) {
  if (!data) return null;
  const events = [];
  if (source === 'a') {
    (data.items || []).forEach((d) => events.push({ key: `t:${d.docno}:${d.current_step}:${d.submitted_at}`, type: 'todo', who: d.writer_name, tag: d.formname, text: d.title, target: { doc: d } }));
    return events;
  }
  (data.items || []).forEach((q) => {
    const tag = `${q.target_label} ${q.action_label}`;
    if (!q.mine && q.my_turn) events.push({ key: `t:${q.requestno}:${q.current_step}`, type: 'todo', who: q.requested_name, tag, text: q.party, target: { request: q } });
  });
  return events;
}
// 같은 종류가 한 번에 여러 건이면 카드 한 장으로 묶는다
function toastCards(events) {
  return ['todo', 'rejected', 'approved'].flatMap((type) => {
    const list = events.filter((e) => e.type === type);
    if (!list.length) return [];
    const one = list.length === 1;
    const first = list[0];
    return [{
      id: `${type}:${first.key}:${Date.now()}`, type, head: TOAST_HEAD[type](list.length),
      // 동그라미: 보낸 사람 성 한 글자 (여러 명 · 결과 알림이면 건수 · 종류 글자)
      badge: one ? (first.who || '').trim().charAt(0) || TOAST_BADGE[type] : String(list.length),
      title: `${first.text || first.tag || ''}${one ? '' : ` 외 ${list.length - 1}건`}`,
      meta: one ? [first.who, first.tag].filter(Boolean).join(' · ')
        : [...new Set(list.map((e) => e.who || e.tag).filter(Boolean))].slice(0, 3).join(', '),
      go: one ? first.target : { box: type === 'todo' ? 'inbox' : 'mine' },
      action: type === 'todo' ? (one ? '결재하기' : '결재대기함 열기') : (one ? '확인하기' : '보낸문서함 열기'),
    }];
  });
}

// 마우스를 올리면 멈추고(아래 남은 시간 막대도 멈춤), 떼면 처음부터 다시 센다
function ApprovalToastCard({ toast, onClose, onGo }) {
  const timer = useRef(null);
  const [round, setRound] = useState(0);
  const start = useCallback(() => { window.clearTimeout(timer.current); timer.current = window.setTimeout(() => onClose(toast.id), TOAST_MS); }, [onClose, toast.id]);
  useEffect(() => { start(); return () => window.clearTimeout(timer.current); }, [start]);
  const leave = () => { setRound((n) => n + 1); start(); };
  return <div role="status" className={`${classes.apToast} ${classes[`apToast_${toast.type}`] || ''}`}
    onMouseEnter={() => window.clearTimeout(timer.current)} onMouseLeave={leave}>
    <span className={classes.apToastAvatar} aria-hidden="true">{toast.badge}</span>
    <div className={classes.apToastBody}>
      <div className={classes.apToastHead}><span className={classes.apToastKind}>{toast.head}</span><span className={classes.apToastTime}>지금</span></div>
      {toast.title && <div className={classes.apToastTitle} title={toast.title}>{toast.title}</div>}
      {toast.meta && <div className={classes.apToastMeta} title={toast.meta}>{toast.meta}</div>}
      <div className={classes.apToastFoot}>
        <button type="button" className={classes.apToastLater} onClick={() => onClose(toast.id)}>닫기</button>
        <button type="button" className={classes.apToastGo} onClick={() => { onClose(toast.id); onGo(toast.go); }}>{toast.action}</button>
      </div>
    </div>
    <button type="button" className={classes.apToastClose} aria-label="알림 닫기" onClick={() => onClose(toast.id)}>✕</button>
    <span key={round} className={classes.apToastLife} style={{ animationDuration: `${TOAST_MS}ms` }} aria-hidden="true" />
  </div>;
}

function ApprovalToasts({ eappr, control, onGo }) {
  const seen = useRef({ a: null, c: null });
  const [toasts, setToasts] = useState([]);
  const take = useEffectEvent((source, data) => {
    const events = toastEvents(source, data);
    if (!events) return;
    const prev = seen.current[source];
    if (!prev) { seen.current[source] = new Set(events.map((e) => e.key)); return; }
    const fresh = events.filter((e) => !prev.has(e.key));
    events.forEach((e) => prev.add(e.key));
    if (fresh.length) setToasts((current) => [...toastCards(fresh), ...current].slice(0, 4));
  });
  useEffect(() => { take('a', eappr); }, [eappr]);
  useEffect(() => { take('c', control); }, [control]);
  const close = useCallback((id) => setToasts((current) => current.filter((t) => t.id !== id)), []);
  if (!toasts.length) return null;
  return createPortal(<div className={classes.apToastStack} aria-live="polite">
    {toasts.map((toast) => <ApprovalToastCard key={toast.id} toast={toast} onClose={close} onGo={onGo} />)}
  </div>, document.body);
}

// 충전금 알림을 이미 눌러 본 줄 (이 브라우저 · 사업장 · 사용자별). 단계가 바뀌거나 새 고객사 · 새 요청이 생기면 키가 달라져 다시 알린다
const readSeen = (key) => { try { const v = JSON.parse(localStorage.getItem(key) || '[]'); return Array.isArray(v) ? v : []; } catch { return []; } };
// 충전금 줄: 고객사 = 우리 회사 단계 한 줄, 모스코 = 충전 요청마다 한 줄 + 충전 필요 고객사 한 줄(심한 순 3곳 이름)
function prepaidRows(prepaid) {
  const rows = [];
  const mine = prepaid?.mine;
  if (mine?.level) rows.push({ key: `pm:${mine.level}`, level: mine.level, tag: NEED_LEVEL[mine.level].tag, title: NEED_LEVEL[mine.level].title(mine.balance),
    who: `잔액 ${won(mine.balance)}원 · ${mine.pending ? '충전 요청 입금 확인 중' : '충전금현황에서 충전'}`, at: mine.at, admin: false });
  const admin = prepaid?.admin;
  (admin?.requests || []).forEach((r) => rows.push({ key: `pr:${r.requestid}`, level: 'request', tag: '충전 요청', title: `${r.companyname} ${won(r.qty)}원 충전 요청`,
    who: '입금 확인 후 충전', at: r.at, admin: true }));
  if (admin?.count) {
    const names = admin.companies.slice(0, 3).map((c) => c.companyname).join(', ');
    rows.push({ key: `pa:${admin.companies.map((c) => `${c.companyid}.${c.level}`).join(',')}`, level: admin.companies[0].level, tag: '충전 필요',
      title: `충전 필요 고객사 ${admin.count}곳`, who: `${names}${admin.count > 3 ? ` 외 ${admin.count - 3}곳` : ''}`,
      at: admin.companies.map((c) => c.at).filter(Boolean).sort().pop(), admin: true });
  }
  return rows;
}

function ApprovalBell({ summary, eappr, board, prepaid, seenKey, onOpen, onOpenEappr, onOpenBoard, onOpenPrepaid }) {
  const [opened, setOpened] = useState(false);
  const [seen, setSeen] = useState(() => readSeen(seenKey));
  useEffect(() => { setSeen(readSeen(seenKey)); }, [seenKey]);
  const markSeen = (key) => setSeen((current) => {
    const next = [...current.filter((k) => k !== key), key].slice(-100);
    try { localStorage.setItem(seenKey, JSON.stringify(next)); } catch { /* 이 창에서만 기억 */ }
    return next;
  });
  const prepaidList = prepaidRows(prepaid);
  const prepaidCount = prepaidList.filter((row) => !seen.includes(row.key)).length;
  // 알림 숫자 = 내가 처리할 것(결재 대기 문서 · 내 차례 통제 요청) + 최근 반려된 내 것(문서 · 통제 요청)
  const controlTodo = summary ? (summary.pending || 0) : 0;
  const controlRejected = summary ? (summary.my_rejected || 0) : 0;
  const eapprTodo = eappr ? (eappr.todo || 0) : 0;
  const eapprRejected = eappr ? (eappr.my_rejected || 0) : 0;
  const boardCount = board ? (board.count || 0) : 0;
  const count = controlTodo + controlRejected + eapprTodo + eapprRejected + boardCount + prepaidCount;
  const label = [(eapprTodo || controlTodo) && `결재 대기 ${eapprTodo + controlTodo}건`,
    (eapprRejected || controlRejected) && `최근 반려 ${eapprRejected + controlRejected}건`,
    boardCount && `게시판 ${boardCount}건`, prepaidCount && `충전금 ${prepaidCount}건`].filter(Boolean).join(' · ') || '알림 없음';
  // 탭: 결재(전자결재 · 승인통제) / 문의게시판 / 충전금 — 두 가지 이상 있을 때만 탭이 보인다. 열 때는 알림이 있는 쪽부터
  const hasApproval = Boolean(summary || eappr);
  const hasBoard = Boolean(board);
  const hasPrepaid = prepaidList.length > 0;
  const approvalCount = count - boardCount - prepaidCount;
  const tabs = [hasApproval && ['approval', '결재', approvalCount, classes.bellCountA, '결재 알림'],
    hasBoard && ['board', '게시판', boardCount, classes.bellCountB, '게시판 알림'],
    hasPrepaid && ['prepaid', '충전금', prepaidCount, classes.bellCountP, '충전금 알림']].filter(Boolean);
  const [tab, setTab] = useState('approval');
  const shownTab = tabs.some((t) => t[0] === tab) ? tab : tabs[0]?.[0];
  const toggle = () => {
    if (!opened) setTab((tabs.find((t) => t[2] > 0) || tabs[0])?.[0]);
    setOpened(!opened);
  };
  const open = (item) => { setOpened(false); onOpen(item); };
  const openEappr = (item, mine = false) => { setOpened(false); onOpenEappr(item, mine); };

  const eapprRows = [
    ...(eappr?.items || []).map((item) => ({
      key: item.docno, kind: 'a', pending: true, tag: item.formname, title: item.title || item.formname,
      who: item.writer_name, at: item.submitted_at, onClick: () => openEappr(item),
    })),
    ...(eappr?.rejected_items || []).map((item) => ({
      key: `r:${item.docno}`, kind: 'a', pending: true, tag: item.formname, title: item.title || item.formname,
      result: 'REJECTED', at: item.completed_at, onClick: () => openEappr(item, true),
    })),
  ];
  // 종 목록에는 처리할 것만: 내 차례인 요청 · 내 건의 반려 (승인 완료는 할 일이 없어 빠진다 — 승인된 순간 팝업으로만 알림)
  const controlRows = (summary?.items || []).filter((item) => !item.mine || item.status === 'REJECTED').map((item) => {
    const kindLabel = `${item.target_label} ${item.action_label}`;
    // 줄마다: 내가 올린 요청이면 결과(처리한 사람), 아니면 내 차례인 결재 요청(요청자)
    const pending = item.mine ? item.status === 'REJECTED' : Boolean(item.my_turn);
    return {
      key: item.requestno, kind: 'c', pending, tag: kindLabel, title: item.party || kindLabel,
      who: item.mine ? null : item.requested_name, result: item.mine ? item.status : null,
      at: item.decided_at || item.requested_at, onClick: () => open(item),
    };
  });
  // 게시판: 문의(운영사) · 내 문의 답변 · 새 공지 · 사내 공지 — 글을 열면 사라진다
  const boardRows = (board?.items || []).map((item) => ({
    key: `b:${item.id}`, kind: 'b', pending: true, tag: BOARD_TAG[item.kind]?.(item) || '게시판', title: item.title,
    who: item.kind === 'inquiry' ? item.companyname : null, at: item.event_at,
    onClick: () => { setOpened(false); onOpenBoard(item); },
  }));
  // 충전금: 누르면 그 화면을 열고 '본 줄'로 바꾼다 (상황이 그대로면 회색으로 남고, 충전되면 사라진다)
  const prepaidBellRows = prepaidList.map((row) => ({
    ...row, kind: 'p', pending: !seen.includes(row.key),
    onClick: () => { markSeen(row.key); setOpened(false); onOpenPrepaid(row.admin); },
  }));
  // 고른 탭의 목록: 처리할 줄이 먼저, 그다음 최근 순 (결재 탭은 결재 문서 · 통제 요청을 줄 색과 태그로 구분)
  const rows = (shownTab === 'prepaid' ? prepaidBellRows : shownTab === 'board' ? boardRows : [...eapprRows, ...controlRows]).sort((a, b) => (Number(b.pending) - Number(a.pending))
    || (new Date(b.at || 0).getTime() - new Date(a.at || 0).getTime()));
  // 모두 보기: 처리할 것이 있으면 결재함, 아니면 보낸문서함
  const footToInbox = eapprTodo + controlTodo > 0 || (Boolean(eappr) && !summary);

  return <Popover opened={opened} onChange={setOpened} position="bottom-end" offset={6} width={360} shadow="none" withinPortal>
    <Popover.Target>
      <button type="button" className={classes.bell} title={label} aria-label={label} onClick={toggle}>
        <IconBell size={20} stroke={1.75} />
        {count > 0 && <span className={classes.bellBadge} />}
      </button>
    </Popover.Target>
    <Popover.Dropdown className={classes.bellPanel}>
      <div className={classes.bellTabs} role={tabs.length > 1 ? 'tablist' : undefined}>
        {tabs.length > 1 ? tabs.map(([key, text, n, countClass]) =>
          <button key={key} type="button" role="tab" aria-selected={shownTab === key} className={shownTab === key ? classes.bellTabOn : undefined} onClick={() => setTab(key)}>
            {text} <em className={countClass}>{n}</em>
          </button>)
          : <span className={classes.bellHead}>{tabs[0]?.[4] || '알림'} <em className={tabs[0]?.[0] === 'prepaid' ? classes.bellCountP : undefined}>{count}</em></span>}
      </div>
      {rows.length ? <div className={classes.bellList}>
        {rows.map((row) => <button key={row.key} type="button" onClick={row.onClick}
          className={`${classes.bellItem} ${row.kind === 'a' ? classes.bellItemA : row.kind === 'b' ? classes.bellItemB : row.kind === 'p' ? `${classes.bellItemP} ${classes[`bellLevel_${row.level}`] || ''}` : classes.bellItemC} ${row.pending ? classes.bellUnread : classes.bellRead}`}>
          <span className={classes.bellDot} aria-hidden="true" />
          <span className={classes.bellBody}>
            <span className={classes.bellTitle} title={row.title}>{row.title}</span>
            <span className={classes.bellSub}>
              {row.tag && <em className={classes.bellTag}>{row.tag}</em>}
              {row.result ? <b className={row.result === 'REJECTED' ? classes.bellRejected : undefined}>{BELL_RESULT[row.result]}</b> : row.who && <span>{row.who}</span>}
              <span className={classes.bellTime}>{bellTime(row.at)}</span>
            </span>
          </span>
        </button>)}
      </div> : <div className={classes.bellEmpty}>새 알림이 없습니다.</div>}
      {shownTab === 'board' && <button type="button" className={classes.bellFoot} onClick={() => { setOpened(false); onOpenBoard(null); }}>
        {board?.support ? '문의게시판에서 모두 보기 ›' : '공지사항에서 모두 보기 ›'}
      </button>}
      {shownTab === 'prepaid' && <button type="button" className={classes.bellFoot} onClick={() => { setOpened(false); onOpenPrepaid(Boolean(prepaid?.admin)); }}>
        {prepaid?.admin ? '충전금관리에서 보기 ›' : '충전금현황에서 보기 ›'}
      </button>}
      {shownTab === 'approval' && hasApproval && <button type="button" className={classes.bellFoot} onClick={() => (footToInbox ? openEappr(null) : openEappr(null, true))}>
        {footToInbox ? '결재대기함에서 모두 보기 ›' : '보낸문서함에서 모두 보기 ›'}
      </button>}
    </Popover.Dropdown>
  </Popover>;
}
