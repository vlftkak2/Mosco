// 세금계산서 발행 (메뉴: 자금 › 계산서 관리 › 세금계산서 발행, MenuID TAX_INVOICE) — 볼타 API 대리 정발행
// 화면 틀은 급여등록과 같다 (Payroll.module.css 를 그대로 쓴다)
//   위  : ‹ 2026년 11월 › · 연동 환경 · 진행 단계(인증서 등록 → 매출 선택 → 발행 · 확인) · [인증서 등록] / 그달 합계 5칸
//   왼쪽: [발행할 매출 | 발행 내역 | 이용료] 목록
//   오른쪽: 발행할 매출 = 고른 매출로 만들 세금계산서(거래처마다 1장) · 공급자 · 발행 설정 → [발행]
//           발행 내역   = 고른 세금계산서 상세(상태 · 국세청 승인번호 · 품목) → [보기] [상태 확인] [취소발행]
//   이용료는 목록만 넓게 — 고객사 청구용이라 모스코 · 모스코 사업장에만 보인다 (setup.usage_visible)
// 서버: backend/services/taxinvoice/TaxInvoice.py
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Box, Text } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import usePageReactivated from '../../components/common/usePageReactivated';
import ConfirmActionModal, { ConfirmSummary } from '../../components/common/ConfirmActionModal';
import { ColumnResizeHandle, pickerClasses, useResizableColumns } from '../../components/common/PickerModal';
import { apiErrorMessage } from '../../utils/apiError';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import userClasses from '../../styles/pages/User.module.css';
import pc from '../../styles/pages/Payroll.module.css';
import ti from '../../styles/pages/TaxInvoice.module.css';
import { withJosa } from '../../utils/josa';

const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const won = (value) => Number(value || 0).toLocaleString('ko-KR');
const kstToday = () => new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul' }).format(new Date());
const ymLabel = (ym) => `${ym.slice(0, 4)}년 ${Number(ym.slice(5, 7))}월`;
const shiftYm = (ym, diff) => {
  const d = new Date(Number(ym.slice(0, 4)), Number(ym.slice(5, 7)) - 1 + diff, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
};
const lastDay = (ym) => {
  const d = new Date(Number(ym.slice(0, 4)), Number(ym.slice(5, 7)), 0);
  return `${ym}-${String(d.getDate()).padStart(2, '0')}`;
};
const bizText = (no) => (no && no.length === 10 ? `${no.slice(0, 3)}-${no.slice(3, 5)}-${no.slice(5)}` : no || '');
const isEmail = (v) => /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(String(v || '').trim());
const STATUS_CLASS = { ISSUED: ti.issued, FAILED: ti.failed, SENDING: ti.waiting, REQUESTED: ti.waiting };
const STEPS = ['인증서 등록', '매출 선택', '발행 · 확인'];
const SHORT = { 사업자등록번호: '사업자번호', 대표자명: '대표자', '거래처 등록': '거래처' };   // 목록 상태 칸용 짧은 이름
const TABS = [['targets', '발행할 매출'], ['invoices', '발행 내역'], ['usage', '이용료']];
// 표 칸 정의: sticky = 왼쪽 고정(좌우 스크롤해도 남음), align = 정렬. 머리 오른쪽 끝을 끌면 너비 조절 (두 번 누르면 원래대로)
const TARGET_COLUMNS = [
  { key: 'box', label: '', width: 38, sticky: true, fixed: true }, { key: 'date', label: '매출일자', width: 72, sticky: true, align: 'center' },
  { key: 'no', label: '전표번호', width: 156, sticky: true, align: 'center' }, { key: 'customer', label: '거래처', width: 160, sticky: true },
  { key: 'biz', label: '사업자번호', width: 112, align: 'center' }, { key: 'item', label: '품목', width: 190 },
  { key: 'supply', label: '공급가액', width: 110, align: 'right' }, { key: 'vat', label: '세액', width: 96, align: 'right' },
  { key: 'total', label: '합계', width: 112, align: 'right' }, { key: 'email', label: '받는 이메일', width: 190 },
  { key: 'state', label: '상태', width: 118, align: 'center' },
];
const INVOICE_COLUMNS = [
  { key: 'date', label: '작성일자', width: 84, sticky: true, align: 'center' }, { key: 'no', label: '번호', width: 146, sticky: true, align: 'center' },
  { key: 'customer', label: '거래처', width: 160, sticky: true }, { key: 'kind', label: '구분', width: 84, align: 'center' },
  { key: 'state', label: '상태', width: 90, align: 'center' }, { key: 'biz', label: '사업자번호', width: 112, align: 'center' },
  { key: 'supply', label: '공급가액', width: 110, align: 'right' }, { key: 'vat', label: '세액', width: 96, align: 'right' },
  { key: 'total', label: '합계', width: 112, align: 'right' }, { key: 'nts', label: '국세청 승인번호', width: 210, align: 'center' },
  { key: 'email', label: '받는 이메일', width: 190 }, { key: 'receipts', label: '매출전표', width: 170 },
];
const USAGE_COLUMNS = [
  { key: 'companyid', label: '회사코드', width: 100, align: 'center' }, { key: 'companyname', label: '회사', width: 240 },
  { key: 'issued', label: '정발행', width: 110, align: 'right' }, { key: 'canceled', label: '취소발행', width: 110, align: 'right' },
  { key: 'count', label: '합계(장)', width: 110, align: 'right' }, { key: 'fee', label: '이용료(원)', width: 140, align: 'right' },
  { key: 'cost', label: '볼타 원가(원)', width: 140, align: 'right' },
];
const ALIGN = { center: pc.center, right: pc.num };

export default function TaxInvoice() {
  const today = kstToday();
  const [ym, setYm] = useState(today.slice(0, 7));
  const [tab, setTab] = useState('targets');
  const [setup, setSetup] = useState(null);
  const [managerEmail, setManagerEmail] = useState('');   // [변경] 창에서 고치는 값
  const [emailOpen, setEmailOpen] = useState(false);
  const [targets, setTargets] = useState([]);
  const [invoices, setInvoices] = useState([]);
  const [usage, setUsage] = useState(null);
  const [keyword, setKeyword] = useState('');
  const [onlyOpen, setOnlyOpen] = useState(true);
  const [picked, setPicked] = useState(() => new Set());
  const [emails, setEmails] = useState({});            // 거래처코드 → 이번에 받을 이메일
  const [writeDate, setWriteDate] = useState(today);
  const [purpose, setPurpose] = useState('CLAIM');
  const [taxtype, setTaxtype] = useState('TAXABLE');
  const [selectedNo, setSelectedNo] = useState('');
  const [previews, setPreviews] = useState({});         // 거래처코드 → 볼타로 보낼 품목 미리보기 {items, mode}
  const [openGroups, setOpenGroups] = useState(() => new Set());   // 품목 미리보기를 펼친 거래처     // 발행 내역에서 고른 세금계산서
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirmIssue, setConfirmIssue] = useState(false);
  const [results, setResults] = useState(null);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [cancelDate, setCancelDate] = useState(today);
  const seq = useRef(0);
  const usageSeq = useRef(0);
  const certTimer = useRef(null);

  const targetCols = useResizableColumns(TARGET_COLUMNS);
  const invoiceCols = useResizableColumns(INVOICE_COLUMNS);
  const usageColumns = USAGE_COLUMNS;
  const usageCols = useResizableColumns(usageColumns);

  const fail = (title, error, fallback) => notifications.show({ title, message: apiErrorMessage(error, fallback), color: 'red' });

  const loadSetup = useCallback(async () => {
    try {
      const { data } = await axios.get('/api/taxinvoice/setup', authConfig());
      setSetup(data);
      setManagerEmail(data.manageremail || '');
    } catch (error) { fail('발행 준비 정보 조회 실패', error, '발행 준비 정보를 불러오지 못했습니다.'); }
  }, []);

  // 그달 발행할 매출 · 발행 내역 · 이용료를 한 번에 (탭 숫자 · 위 합계에 모두 쓴다)
  const loadMonth = useCallback(async (month) => {
    const my = ++seq.current;
    setLoading(true);
    const params = { date_from: `${month}-01`, date_to: lastDay(month) };
    try {
      const [t, i] = await Promise.all([
        axios.get('/api/taxinvoice/targets', { ...authConfig(), params }),
        axios.get('/api/taxinvoice/invoices', { ...authConfig(), params }),
      ]);
      if (my !== seq.current) return;
      setTargets(t.data.items || []);
      setInvoices(i.data.items || []);
      setPicked((cur) => new Set([...cur].filter((no) => (t.data.items || []).some((r) => r.receiptno === no && !r.invoiceno))));
    } catch (error) {
      if (my === seq.current) fail('조회 실패', error, '목록을 불러오지 못했습니다.');
    } finally { if (my === seq.current) setLoading(false); }
  }, []);

  // 이용료(고객사 청구)는 모스코 · 모스코 사업장에만 보인다 — 고객사 화면에서는 부르지도 않는다
  const usageVisible = !!setup?.usage_visible;
  const loadUsage = useCallback(async (month) => {
    const my = ++usageSeq.current;
    try {
      const { data } = await axios.get('/api/taxinvoice/usage', { ...authConfig(), params: { ym: month } });
      if (my === usageSeq.current) setUsage(data);
    } catch (error) {
      if (my === usageSeq.current) fail('이용료 조회 실패', error, '이용료를 불러오지 못했습니다.');
    }
  }, []);

  useEffect(() => { void loadSetup(); void loadMonth(ym); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (usageVisible) void loadUsage(ym);
    else { setUsage(null); setTab((cur) => (cur === 'usage' ? 'targets' : cur)); }
  }, [usageVisible, ym, loadUsage]);
  useEffect(() => () => clearInterval(certTimer.current), []);
  const reload = useCallback(() => {
    void loadSetup(); void loadMonth(ym);
    if (usageVisible) void loadUsage(ym);
  }, [loadMonth, loadSetup, loadUsage, usageVisible, ym]);
  usePageReactivated(reload);
  useErpPageRibbon({ onSearch: reload });

  const changeYm = (next) => {
    if (!next || next === ym) return;
    setYm(next);
    setPicked(new Set());
    setSelectedNo('');
    setWriteDate(next === today.slice(0, 7) ? today : lastDay(next) < today ? lastDay(next) : today);
    void loadMonth(next);
  };

  // ── 인증서 ──
  const checkCert = async () => {
    try {
      const { data } = await axios.post('/api/taxinvoice/cert/check', {}, authConfig());
      setSetup(data.setup);
      if (data.ok) notifications.show({ title: '인증서 등록 완료', message: data.message || '공동인증서가 등록되었습니다.', color: 'green' });
      else notifications.show({ title: '인증서가 등록되지 않았습니다', message: data.message || '등록 창에서 인증서를 다시 선택해 주세요.', color: 'red' });
    } catch (error) { fail('인증서 확인 실패', error, '인증서 등록 결과를 확인하지 못했습니다.'); }
  };
  const openCert = async () => {
    // 팝업 차단을 피하려고 누르는 즉시 빈 창을 열고, 주소를 받으면 볼타 등록 화면으로 보낸다
    const win = window.open('about:blank', 'bolta-cert', 'width=560,height=760');
    if (!win) { notifications.show({ title: '인증서 등록', message: '팝업이 막혀 있습니다. 브라우저에서 팝업을 허용해 주세요.', color: 'red' }); return; }
    setBusy(true);
    try {
      const { data } = await axios.post('/api/taxinvoice/cert/url', {}, authConfig());
      win.location.href = data.url;
      clearInterval(certTimer.current);
      certTimer.current = setInterval(() => {   // 등록 창이 닫히면 30초 안에 결과를 확인해야 한다
        if (!win.closed) return;
        clearInterval(certTimer.current);
        void checkCert();
      }, 800);
    } catch (error) {
      win.close();
      fail('인증서 등록 준비 실패', error, '인증서 등록 화면을 열지 못했습니다.');
    } finally { setBusy(false); }
  };
  const saveEmail = async () => {
    setBusy(true);
    try {
      const { data } = await axios.put('/api/taxinvoice/setup', { manageremail: managerEmail.trim() }, authConfig());
      setSetup(data);
      setEmailOpen(false);
      notifications.show({ title: '저장했습니다', message: '공급자 담당자 이메일을 저장했습니다.', color: 'green' });
    } catch (error) { fail('저장 실패', error, '이메일을 저장하지 못했습니다.'); } finally { setBusy(false); }
  };

  // ── 발행할 매출 ──
  const q = keyword.trim().toLowerCase();
  const match = (...values) => !q || values.some((v) => String(v || '').toLowerCase().includes(q));
  const shownTargets = targets.filter((r) => (!onlyOpen || !r.invoiceno) && match(r.receiptno, r.customname, r.customcode));
  const openTargets = targets.filter((r) => !r.invoiceno);
  const lackCount = openTargets.filter((r) => r.missing.some((m) => m !== '이메일')).length;
  const emailOf = (row) => (emails[row.customcode] ?? row.email ?? '').trim();
  const blocker = (row) => {
    if (row.invoiceno) return '';
    if (row.pending) return '승인 대기 중';
    const lack = row.missing.filter((m) => m !== '이메일').map((m) => SHORT[m] || m);
    if (lack.length) return `${lack.join(' · ')} 없음`;
    if (row.supplyamt <= 0) return '금액 없음';
    return '';
  };
  const selectable = shownTargets.filter((r) => !r.invoiceno && !blocker(r));
  const pickedRows = targets.filter((r) => picked.has(r.receiptno));
  const groups = useMemo(() => {
    const map = new Map();
    pickedRows.forEach((row) => {
      if (!map.has(row.customcode)) {
        map.set(row.customcode, { customcode: row.customcode, customname: row.customname, businessno: row.businessno, ceoname: row.ceoname,
          masterEmail: row.email, receiptnos: [], supplyamt: 0, vat: 0 });
      }
      const g = map.get(row.customcode);
      g.receiptnos.push(row.receiptno);
      g.supplyamt += row.supplyamt;
      g.vat += row.vat;
    });
    return [...map.values()].map((g) => ({ ...g, email: (emails[g.customcode] ?? g.masterEmail ?? '').trim() }));
  }, [pickedRows, emails]);
  // 고른 매출이 바뀌면 서버가 발행 때와 같은 규칙으로 만든 품목 줄을 미리 받아 온다 (잠깐 기다렸다가 한 번만)
  const previewKey = JSON.stringify([writeDate, taxtype, groups.map((g) => [g.customcode, g.receiptnos])]);
  useEffect(() => {
    if (!groups.length) { setPreviews({}); return undefined; }
    let stale = false;
    const timer = setTimeout(async () => {
      try {
        const { data } = await axios.post('/api/taxinvoice/preview', {
          writedate: writeDate, taxtype, groups: groups.map((g) => ({ customcode: g.customcode, receiptnos: g.receiptnos })),
        }, authConfig());
        if (!stale) setPreviews(Object.fromEntries((data.groups || []).map((g) => [g.customcode, g])));
      } catch { if (!stale) setPreviews({}); }
    }, 250);
    return () => { stale = true; clearTimeout(timer); };
  }, [previewKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const toggleGroup = (code) => setOpenGroups((cur) => { const next = new Set(cur); if (next.has(code)) next.delete(code); else next.add(code); return next; });

  const sum = groups.reduce((s, g) => ({ supply: s.supply + g.supplyamt, vat: s.vat + g.vat }), { supply: 0, vat: 0 });
  const toggle = (row) => setPicked((cur) => {
    const next = new Set(cur);
    if (next.has(row.receiptno)) next.delete(row.receiptno); else next.add(row.receiptno);
    return next;
  });
  const allPicked = selectable.length > 0 && selectable.every((r) => picked.has(r.receiptno));
  const toggleAll = () => setPicked(allPicked ? new Set() : new Set(selectable.map((r) => r.receiptno)));

  const ready = Boolean(setup?.configured && !setup?.missing?.length && setup?.issuer?.cert_ok);
  const problems = [
    !setup?.configured && '세금계산서 연동 키가 서버에 설정되지 않았습니다 (관리자 문의).',
    setup?.missing?.length > 0 && `사업장관리에서 ${withJosa(setup.missing.join(' · '), '을/를')} 입력해 주세요.`,
    setup?.configured && !setup?.missing?.length && !setup?.issuer?.cert_ok && '위의 [인증서 등록]으로 공동인증서를 먼저 등록해 주세요.',
    setup && !isEmail(setup.manageremail) && '공급자 담당자 이메일을 정해 주세요 (공급자 › 담당자 이메일 › 변경).',
    groups.some((g) => !isEmail(g.email)) && '받는 이메일이 없는 거래처가 있습니다.',
    writeDate.slice(0, 7) !== ym && pickedRows.length > 0 && `작성일자는 ${ymLabel(ym)} 안의 날짜여야 합니다.`,
  ].filter(Boolean);
  const canIssue = groups.length > 0 && problems.length === 0;
  const step = !ready ? 0 : invoices.some((r) => r.kind === 'ISSUE' && r.status !== 'FAILED') && !pickedRows.length ? 2 : 1;

  const doIssue = async () => {
    setBusy(true);
    try {
      const { data } = await axios.post('/api/taxinvoice/issue', {
        writedate: writeDate, purpose, taxtype,
        groups: groups.map((g) => ({ customcode: g.customcode, receiptnos: g.receiptnos, email: g.email })),
      }, authConfig());
      setConfirmIssue(false);
      setResults(data.results || []);
      setPicked(new Set());
      void loadMonth(ym);
      void loadSetup();
    } catch (error) { fail('발행 실패', error, '세금계산서를 보내지 못했습니다.'); } finally { setBusy(false); }
  };

  // ── 발행 내역 ──
  const shownInvoices = invoices.filter((r) => match(r.invoiceno, r.customname, r.ntsno, ...(r.receiptnos || [])));
  const selected = invoices.find((r) => r.invoiceno === selectedNo) || null;
  const selIndex = shownInvoices.findIndex((r) => r.invoiceno === selectedNo);
  const issuedRows = invoices.filter((r) => r.status === 'ISSUED');
  const issuedSum = issuedRows.reduce((s, r) => ({ supply: s.supply + r.supplyamt, vat: s.vat + r.vat }), { supply: 0, vat: 0 });
  const refreshRow = async () => {
    setBusy(true);
    try {
      const { data } = await axios.post(`/api/taxinvoice/invoices/${encodeURIComponent(selected.invoiceno)}/refresh`, {}, authConfig());
      setInvoices((cur) => cur.map((r) => (r.invoiceno === data.invoiceno ? data : r)));
      if (data.status === selected.status) notifications.show({ title: '상태 확인', message: `아직 ${data.statuslabel} 상태입니다. 국세청 전송은 몇 분 걸릴 수 있습니다.`, color: 'gray' });
      else void loadMonth(ym);
    } catch (error) { fail('상태 확인 실패', error, '상태를 확인하지 못했습니다.'); } finally { setBusy(false); }
  };
  const doCancel = async () => {
    setBusy(true);
    try {
      await axios.post(`/api/taxinvoice/invoices/${encodeURIComponent(selected.invoiceno)}/cancel`, { writedate: cancelDate }, authConfig());
      setCancelOpen(false);
      notifications.show({ title: '취소발행 접수', message: "'계약의 해제' 사유로 수정세금계산서를 보냈습니다. 발행이 완료되면 원래 매출전표를 다시 수정할 수 있습니다.", color: 'green' });
      void loadMonth(ym);
    } catch (error) { fail('취소발행 실패', error, '취소발행을 보내지 못했습니다.'); } finally { setBusy(false); }
  };

  const issuer = setup?.issuer;
  const envLabel = !setup ? '' : !setup.configured ? '연동 안 됨' : setup.env === 'live' ? '운영 (국세청 전송)' : '테스트 (국세청 전송 안 함)';
  const tabCount = { targets: openTargets.length, invoices: invoices.length };

  // 표 공통: 칸 너비(조절 가능) · 왼쪽 고정 칸 위치 · 머리 · 칸
  const leftOf = (columns, cols, index) => columns.slice(0, index).reduce((sum, c) => sum + cols.widthOf(c), 0);
  const lastSticky = (columns, index) => columns[index].sticky && !columns[index + 1]?.sticky;
  const colGroup = (columns, cols) => <colgroup>{columns.map((c) => <col key={c.key} data-column-key={c.key} style={{ width: cols.widthOf(c) }} />)}</colgroup>;
  const headRow = (columns, cols, label) => <tr>{columns.map((c, i) => <th key={c.key}
    className={`${c.fixed ? '' : pickerClasses.resizableHead} ${c.sticky ? pc.stickyCol : ''} ${lastSticky(columns, i) ? ti.stickyEdge : ''}`}
    style={c.sticky ? { left: leftOf(columns, cols, i), zIndex: 4 } : undefined}>
    {label(c)}{!c.fixed && <ColumnResizeHandle column={c} columns={cols} />}
  </th>)}</tr>;
  const bodyCell = (columns, cols, index, content, { title, className = '', onClick } = {}) => {
    const c = columns[index];
    return <td key={c.key} title={typeof title === 'string' && title ? title : undefined} onClick={onClick}
      className={`${ALIGN[c.align] || ''} ${c.sticky ? pc.stickyCol : ''} ${lastSticky(columns, index) ? ti.stickyEdge : ''} ${className}`}
      style={c.sticky ? { left: leftOf(columns, cols, index) } : undefined}>{content}</td>;
  };

  return <Box className={`${simpleTheme.simple} ${simpleTheme.noIcons} ${sharedClasses.pageShell} ${userClasses.page}`}>
    <Box component="nav" className={userClasses.breadcrumb}>
      <Text component="span" className={userClasses.breadcrumbParent}>자금</Text>
      <Text component="span" className={userClasses.breadcrumbChevron}>›</Text>
      <Text component="span" className={userClasses.breadcrumbCurrent}>세금계산서 발행</Text>
    </Box>

    {/* 월 머리: 월 이동 · 연동 환경 · 단계 · 인증서 / 그달 합계 */}
    <section className={pc.monthCard}>
      <div className={pc.monthTop}>
        <div className={pc.monthNav}>
          <button type="button" className={pc.navBtn} onClick={() => changeYm(shiftYm(ym, -1))} aria-label="이전 달">‹</button>
          <label className={pc.monthPick}>
            <span>{ymLabel(ym)}</span>
            <input type="month" value={ym} onChange={(e) => changeYm(e.currentTarget.value)} aria-label="조회월" />
          </label>
          <button type="button" className={pc.navBtn} onClick={() => changeYm(shiftYm(ym, 1))} aria-label="다음 달">›</button>
        </div>
        {envLabel && <span className={`${ti.envTag} ${setup?.configured && setup?.env === 'live' ? ti.envLive : ''}`}>{envLabel}</span>}

        <ol className={pc.steps} aria-label="진행 단계">
          {STEPS.map((label, i) => <li key={label} className={i < step ? pc.stepDone : i === step ? pc.stepNow : ''}><b>{i + 1}</b>{label}</li>)}
        </ol>
        <div className={pc.monthActions}>
          <button type="button" className={`${pc.btn} ${issuer?.cert_ok ? pc.btnNavy : pc.btnRed}`} onClick={openCert}
            disabled={busy || !setup?.configured || setup?.missing?.length > 0}
            title="볼타 화면에서 회사 공동인증서를 직접 등록합니다 (모스코는 인증서 · 비밀번호를 받지 않습니다)">
            {issuer?.cert_ok ? '인증서 다시 등록' : '인증서 등록'}
          </button>
        </div>
      </div>
      <dl className={pc.kpis}>
        <div><dt>발행할 매출</dt><dd>{won(openTargets.length)}<small>건</small>{lackCount > 0 && <em>정보 부족 {lackCount}</em>}</dd></div>
        <div><dt>발행완료</dt><dd>{won(issuedRows.length)}<small>장</small></dd></div>
        <div><dt>공급가액 (발행완료)</dt><dd>{won(issuedSum.supply)}<small>원</small></dd></div>
        <div className={pc.kpiNet}><dt>세액 (발행완료)</dt><dd>{won(issuedSum.vat)}<small>원</small></dd></div>
        <div className={issuer?.cert_ok ? '' : ti.kpiWarn}><dt>공동인증서</dt>
          <dd>{!setup ? '-' : issuer?.cert_ok ? <>등록됨<small className={ti.kpiSmall}>{issuer.days_left > 3650 ? '테스트 인증서 (만료 없음)' : `만료 ${issuer.certexpires?.slice(0, 10)} · D-${issuer.days_left}`}</small></>
            : issuer?.certexpires ? '만료됨' : '미등록'}</dd></div>
      </dl>
    </section>

    <div className={`${pc.entryLayout} ${ti.layout} ${tab === 'usage' ? pc.entryFull : ''}`}>
      {/* 왼쪽: 목록 */}
      <section className={pc.listCard}>
        <div className={pc.listHead}>
          <div className={`${pc.tabs} ${ti.tabs}`} role="tablist">
            {TABS.filter(([key]) => key !== 'usage' || usageVisible).map(([key, label]) => <button key={key} type="button" role="tab" aria-selected={tab === key} className={tab === key ? pc.tabOn : ''} onClick={() => setTab(key)}>
              {label}{tabCount[key] !== undefined && <> <span>{tabCount[key]}</span></>}
            </button>)}
          </div>
          <span className={pc.filterGap} />
          {tab === 'targets' && <label className={ti.check}><input type="checkbox" checked={onlyOpen} onChange={(e) => setOnlyOpen(e.currentTarget.checked)} />미발행만</label>}
          {tab !== 'usage' && <input className={`${pc.input} ${ti.search}`} value={keyword} onChange={(e) => setKeyword(e.currentTarget.value)}
            placeholder={tab === 'targets' ? '전표번호 · 거래처' : '번호 · 거래처 · 승인번호'} aria-label="검색" />}
        </div>

        <div className={pc.gridWrap}>
          {tab === 'targets' && <table className={pc.grid} style={{ width: `max(100%, ${targetCols.tableWidth}px)` }}>
            {colGroup(TARGET_COLUMNS, targetCols)}
            <thead>{headRow(TARGET_COLUMNS, targetCols, (c) => (c.key === 'box'
              ? <input type="checkbox" className={ti.headBox} aria-label="전체 선택" checked={allPicked} onChange={toggleAll} disabled={!selectable.length} /> : c.label))}</thead>
            <tbody>
              {shownTargets.map((row) => {
                const why = blocker(row);
                const on = picked.has(row.receiptno);
                const content = {
                  box: <input type="checkbox" aria-label={`${row.receiptno} 선택`} checked={on} disabled={(Boolean(row.invoiceno) || Boolean(why)) && !on} onChange={() => toggle(row)} />,
                  date: row.receptdate.slice(5),
                  no: row.receiptno,
                  customer: <b className={pc.name}>{row.customname}</b>,
                  biz: bizText(row.businessno) || <span className={ti.failed}>없음</span>,
                  item: <>{row.itemtext}{row.returncnt > 0 ? <span className={ti.muted}> · 반품 차감</span> : ''}</>,
                  supply: won(row.supplyamt), vat: won(row.vat), total: <b>{won(row.totalamt)}</b>,
                  email: emailOf(row) || <span className={ti.muted}>없음</span>,
                  state: row.invoiceno ? <span className={STATUS_CLASS[row.invoicestatus]}>{row.invoicestatus === 'ISSUED' ? '발행완료' : '발행 중'}</span>
                    : why ? <span className={ti.failed}>{why}</span>
                      : !emailOf(row) ? <span className={ti.waiting}>이메일 입력 필요</span> : <span className={pc.stateDone}>발행 가능</span>,
                };
                const titles = { customer: row.customname, item: row.itemtext, email: emailOf(row),
                  state: row.pending && !row.invoiceno ? `승인 대기 중인 요청(${row.pending})이 처리된 뒤 발행할 수 있습니다`
                    : why ? `거래처관리에서 ${withJosa(row.missing.join(' · '), '을/를')} 입력해 주세요` : row.invoiceno || '' };
                return <tr key={row.receiptno} className={`${on ? pc.selected : ''} ${row.invoiceno ? ti.done : ''}`} onClick={() => { if (!row.invoiceno && !why) toggle(row); }}>
                  {TARGET_COLUMNS.map((c, i) => bodyCell(TARGET_COLUMNS, targetCols, i, content[c.key], {
                    title: titles[c.key], className: c.key === 'box' ? ti.boxCell : '', onClick: c.key === 'box' ? (e) => e.stopPropagation() : undefined,
                  }))}
                </tr>;
              })}
              {!shownTargets.length && <tr><td colSpan={TARGET_COLUMNS.length} className={pc.emptyCell}>{loading ? '조회 중...' : `${ymLabel(ym)}에 발행할 매출이 없습니다.`}</td></tr>}
            </tbody>
            {shownTargets.length > 0 && <tfoot><tr>
              {TARGET_COLUMNS.map((c, i) => bodyCell(TARGET_COLUMNS, targetCols, i, {
                date: '합계', no: `${shownTargets.length}건`,
                supply: won(shownTargets.reduce((s, r) => s + r.supplyamt, 0)), vat: won(shownTargets.reduce((s, r) => s + r.vat, 0)),
                total: won(shownTargets.reduce((s, r) => s + r.totalamt, 0)),
              }[c.key] ?? ''))}
            </tr></tfoot>}
          </table>}

          {tab === 'invoices' && <table className={pc.grid} style={{ width: `max(100%, ${invoiceCols.tableWidth}px)` }}>
            {colGroup(INVOICE_COLUMNS, invoiceCols)}
            <thead>{headRow(INVOICE_COLUMNS, invoiceCols, (c) => c.label)}</thead>
            <tbody>
              {shownInvoices.map((row) => {
                const email = [row.supplied_email, row.supplied_email2].filter(Boolean).join(', ');
                const receipts = (row.receiptnos || []).join(', ');
                const content = {
                  date: row.writedate.slice(5), no: row.invoiceno,
                  customer: <b className={pc.name}>{row.customname}</b>,
                  kind: row.kind === 'CANCEL' ? '취소발행' : row.cancelno ? <>정발행<span className={ti.muted}> · 취소됨</span></> : '정발행',
                  state: <span className={STATUS_CLASS[row.status]}>{row.statuslabel}</span>,
                  biz: bizText(row.supplied_bizno), supply: won(row.supplyamt), vat: won(row.vat), total: <b>{won(row.totalamt)}</b>,
                  nts: row.ntsno || '', email, receipts,
                };
                const titles = { customer: row.customname, state: row.errormessage || '', nts: row.ntsno || '', email, receipts };
                return <tr key={row.invoiceno} className={`${row.invoiceno === selectedNo ? pc.selected : ''} ${row.status === 'FAILED' ? ti.done : ''}`}
                  onClick={() => setSelectedNo(row.invoiceno)}>
                  {INVOICE_COLUMNS.map((c, i) => bodyCell(INVOICE_COLUMNS, invoiceCols, i, content[c.key], { title: titles[c.key] }))}
                </tr>;
              })}
              {!shownInvoices.length && <tr><td colSpan={INVOICE_COLUMNS.length} className={pc.emptyCell}>{loading ? '조회 중...' : `${ymLabel(ym)}에 보낸 세금계산서가 없습니다.`}</td></tr>}
            </tbody>
            {shownInvoices.length > 0 && <tfoot><tr>
              {INVOICE_COLUMNS.map((c, i) => {
                const alive = shownInvoices.filter((r) => r.status !== 'FAILED');
                return bodyCell(INVOICE_COLUMNS, invoiceCols, i, {
                  date: '합계', no: '실패 제외',
                  supply: won(alive.reduce((s, r) => s + r.supplyamt, 0)), vat: won(alive.reduce((s, r) => s + r.vat, 0)),
                  total: won(alive.reduce((s, r) => s + r.totalamt, 0)),
                }[c.key] ?? '');
              })}
            </tr></tfoot>}
          </table>}

          {tab === 'usage' && <table className={pc.grid} style={{ width: `max(100%, ${usageCols.tableWidth}px)` }}>
            {colGroup(usageColumns, usageCols)}
            <thead>{headRow(usageColumns, usageCols, (c) => c.label)}</thead>
            <tbody>
              {(usage?.items || []).map((row) => <tr key={row.companyid}>
                {usageColumns.map((c, i) => bodyCell(usageColumns, usageCols, i, c.key === 'companyid' ? row.companyid
                  : c.key === 'companyname' ? <b className={pc.name}>{row.companyname}</b>
                    : c.key === 'fee' ? <b>{won(row.fee)}</b> : won(row[c.key]), { title: c.key === 'companyname' ? row.companyname : undefined }))}
              </tr>)}
              {!usage?.items?.length && <tr><td colSpan={usageColumns.length} className={pc.emptyCell}>
                {loading ? '조회 중...' : `${ymLabel(ym)}에 운영(국세청 전송)으로 발행완료된 세금계산서가 없습니다. 테스트 발행은 이용료에 들어가지 않습니다.`}</td></tr>}
            </tbody>
            {usage?.items?.length > 0 && <tfoot><tr>
              {usageColumns.map((c, i) => bodyCell(usageColumns, usageCols, i,
                c.key === 'companyid' ? '합계' : c.key === 'companyname' ? '부가세 별도' : won(usage.total[c.key])))}
            </tr></tfoot>}
          </table>}
        </div>
      </section>

      {/* 오른쪽: 발행할 세금계산서 */}
      {tab === 'targets' && <section className={pc.detailCard}>
        <div className={pc.personHead}>
          <h3>발행할 세금계산서</h3>
          <span className={pc.personMeta}>{pickedRows.length ? `매출 ${pickedRows.length}건 → 거래처마다 1장, 모두 ${groups.length}장` : '왼쪽에서 매출을 골라 주세요'}</span>
          {pickedRows.length > 0 && <div className={pc.personNav}><button type="button" className={pc.linkBtn} onClick={() => setPicked(new Set())} disabled={busy}>선택 해제</button></div>}
        </div>
        <div className={pc.detailScroll}>
          {problems.length > 0 && pickedRows.length > 0 && <div className={ti.alert}>{problems.map((p) => <div key={p}>{p}</div>)}</div>}

          <div className={pc.itemHead}><h4>받는 쪽</h4><span>{groups.length}장</span></div>
          {!groups.length && <p className={pc.itemNote}>같은 거래처의 매출은 한 장으로 묶습니다. 작성일자와 같은 달의 매출만 묶을 수 있습니다.</p>}
          {groups.map((g) => {
            const pv = previews[g.customcode];
            const open = groups.length === 1 || openGroups.has(g.customcode);
            return <div key={g.customcode} className={ti.group}>
            <div className={ti.groupTop}><b>{g.customname}</b><span>{bizText(g.businessno)} · 매출 {g.receiptnos.length}건</span><em>{won(g.supplyamt + g.vat)}원</em></div>
            <div className={ti.kv}><span>받는 이메일</span>
              <div><input className={pc.input} value={emails[g.customcode] ?? g.masterEmail ?? ''} placeholder="이메일 (거래처관리에 없으면 입력)"
                onChange={(e) => { const value = e.currentTarget.value; setEmails((cur) => ({ ...cur, [g.customcode]: value })); }} aria-label={`${g.customname} 받는 이메일`} /></div>
            </div>
            <div className={ti.previewHead}>
              <span>품목</span>
              {groups.length > 1 && <button type="button" className={pc.linkBtn} onClick={() => toggleGroup(g.customcode)}>{open ? '접기' : '펼치기'}</button>}
            </div>
            {open && (pv ? <table className={ti.miniGrid}>
              <colgroup><col style={{ width: 46 }} /><col /><col style={{ width: 54 }} /><col style={{ width: 96 }} /><col style={{ width: 82 }} /></colgroup>
              <thead><tr><th>일자</th><th>품목 · 규격</th><th>수량</th><th>공급가액</th><th>세액</th></tr></thead>
              <tbody>{pv.items.map((it, i) => <tr key={i} className={it.supplyCost < 0 ? ti.minusRow : ''}>
                <td className={pc.center}>{String(it.date).slice(5)}</td>
                <td title={[it.name, it.specification, it.description].filter(Boolean).join(' · ')}>{it.name}
                  {it.specification ? <span className={ti.muted}> · {it.specification}</span> : ''}</td>
                <td className={pc.num}>{it.quantity ? won(it.quantity) : ''}</td>
                <td className={pc.num}>{won(it.supplyCost)}</td><td className={pc.num}>{won(it.tax)}</td>
              </tr>)}</tbody>
            </table> : <p className={pc.itemNote}>품목을 불러오는 중...</p>)}
          </div>;
          })}

          <div className={pc.subSection}>
            <h4>발행 설정</h4>
            <div className={ti.kv}><span>작성일자</span>
              <div><input type="date" className={`${pc.input} ${ti.dateInput}`} value={writeDate} min={`${ym}-01`} max={lastDay(ym) < today ? lastDay(ym) : today}
                onChange={(e) => setWriteDate(e.currentTarget.value)} aria-label="작성일자" /></div>
            </div>
            <div className={ti.kv}><span>영수 · 청구</span>
              <div className={ti.radios}>
                <label className={ti.radio}><input type="radio" name="purpose" checked={purpose === 'CLAIM'} onChange={() => setPurpose('CLAIM')} />청구</label>
                <label className={ti.radio}><input type="radio" name="purpose" checked={purpose === 'RECEIPT'} onChange={() => setPurpose('RECEIPT')} />영수</label>
              </div>
            </div>
            <div className={ti.kv}><span>과세 구분</span>
              <div className={ti.radios}>
                <label className={ti.radio}><input type="radio" name="taxtype" checked={taxtype === 'TAXABLE'} onChange={() => setTaxtype('TAXABLE')} />과세</label>
                <label className={ti.radio}><input type="radio" name="taxtype" checked={taxtype === 'ZERO_RATE'} onChange={() => setTaxtype('ZERO_RATE')} />영세율</label>
              </div>
            </div>
          </div>

          <div className={pc.subSection}>
            <h4>공급자 (우리 회사)</h4>
            <div className={ti.kv}><span>상호</span><span>{setup?.supplier?.companyname || '-'}</span></div>
            <div className={ti.kv}><span>사업자번호 · 대표</span><span>{bizText(setup?.supplier?.businessno) || '-'} · {setup?.supplier?.ceoname || '-'}</span></div>
            <div className={ti.kv}><span>담당자 이메일</span>
              <div className={ti.inline}>
                <span className={ti.grow} title={setup?.manageremail || ''}>{setup?.manageremail || <span className={ti.failed}>없음</span>}
                  {setup && !setup.manageremail_saved && setup.manageremail && <span className={ti.muted}> (내 계정 이메일)</span>}</span>
                <button type="button" className={pc.linkBtn} onClick={() => { setManagerEmail(setup?.manageremail || ''); setEmailOpen(true); }}>변경</button>
              </div>
            </div>
            <p className={ti.notice}>공급자 정보는 회사에 한 번만 정해 두면 모든 세금계산서에 같이 찍힙니다. 상호 · 사업자번호 · 대표자는 사업장관리 값을 씁니다.<br />발행완료 1장당 이용료 {won(setup?.fee)}원(부가세 별도)이 붙습니다.</p>
          </div>
        </div>
        <div className={pc.saveBar}>
          <span className={pc.equation}>공급가 <b>{won(sum.supply)}</b> <i>+</i> 세액 <b>{won(sum.vat)}</b> <i>=</i>
            <span className={pc.netValue}>합계 <b>{won(sum.supply + sum.vat)}</b>원</span></span>
          <div className={pc.saveActions}>
            <button type="button" className={`${pc.btn} ${pc.btnRed}`} onClick={() => setConfirmIssue(true)} disabled={busy || !canIssue}>발행{groups.length ? ` (${groups.length}장)` : ''}</button>
          </div>
        </div>
      </section>}

      {/* 오른쪽: 세금계산서 상세 */}
      {tab === 'invoices' && <section className={pc.detailCard}>
        {!selected ? <div className={ti.empty}><b>세금계산서를 선택해 주세요</b>왼쪽 목록에서 고르면 상태 · 국세청 승인번호 · 품목이 보입니다.</div> : <>
          <div className={pc.personHead}>
            <h3>{selected.customname}</h3>
            <span className={pc.personMeta}>{selected.invoiceno} · {selected.kind === 'CANCEL' ? `취소발행 (원본 ${selected.orginvoiceno})` : '정발행'}</span>
            <div className={pc.personNav}>
              <button type="button" className={`${pc.btn} ${pc.btnGray} ${pc.btnSmall}`} onClick={() => setSelectedNo(shownInvoices[selIndex - 1].invoiceno)} disabled={selIndex <= 0}>이전</button>
              <span>{selIndex + 1} / {shownInvoices.length}</span>
              <button type="button" className={`${pc.btn} ${pc.btnGray} ${pc.btnSmall}`} onClick={() => setSelectedNo(shownInvoices[selIndex + 1].invoiceno)} disabled={selIndex < 0 || selIndex >= shownInvoices.length - 1}>다음</button>
            </div>
          </div>
          {selected.status === 'FAILED' && <div className={pc.lockNote}>발행 실패: {selected.errormessage || selected.errorcode || '사유 없음'} — 거래처 정보를 고친 뒤 발행할 매출에서 다시 발행해 주세요.</div>}
          <div className={pc.detailScroll}>
            <div className={pc.itemHead}><h4>세금계산서</h4><span className={STATUS_CLASS[selected.status]}>{selected.statuslabel}{selected.env === 'test' ? ' (테스트)' : ''}</span></div>
            <div className={ti.kv}><span>작성일자</span><span>{selected.writedate}</span></div>
            <div className={ti.kv}><span>구분</span><span>{selected.purpose === 'CLAIM' ? '청구' : '영수'} · {selected.taxtype === 'TAXABLE' ? '과세' : '영세율'}</span></div>
            <div className={ti.kv}><span>국세청 승인번호</span><span>{selected.ntsno || <span className={ti.muted}>{selected.status === 'ISSUED' ? '상태 확인으로 가져옵니다' : '발행완료 후 표시'}</span>}</span></div>
            <div className={ti.kv}><span>공급받는자</span><span>{selected.customname} · {bizText(selected.supplied_bizno)}</span></div>
            <div className={ti.kv}><span>받는 이메일</span><span>{[selected.supplied_email, selected.supplied_email2].filter(Boolean).join(', ')}</span></div>
            <div className={`${ti.kv} ${ti.kvWrap}`}><span>매출전표</span><span>{selected.receiptnos.join(', ') || '-'}</span></div>
            {selected.cancelno && <div className={ti.kv}><span>취소발행</span><span>{selected.cancelno}</span></div>}
            <div className={ti.kv}><span>이용료</span><span>{selected.status === 'ISSUED' ? `${won(selected.fee)}원 (부가세 별도)` : <span className={ti.muted}>발행완료일 때만 청구</span>}</span></div>

            {selected.items?.length > 0 && <div className={pc.subSection}>
              <h4>품목</h4>
              <table className={ti.miniGrid}>
                <colgroup><col style={{ width: 52 }} /><col /><col style={{ width: 100 }} /><col style={{ width: 86 }} /></colgroup>
                <thead><tr><th>일자</th><th>품목 · 규격</th><th>공급가액</th><th>세액</th></tr></thead>
                <tbody>{selected.items.map((it, i) => <tr key={i}>
                  <td className={pc.center}>{String(it.date).slice(5)}</td>
                  <td title={[it.name, it.specification].filter(Boolean).join(' · ')}>{it.name}{it.specification ? <span className={ti.muted}> · {it.specification}</span> : ''}</td>
                  <td className={pc.num}>{won(it.supplyCost)}</td><td className={pc.num}>{won(it.tax)}</td>
                </tr>)}</tbody>
              </table>
            </div>}
          </div>
          <div className={pc.saveBar}>
            <span className={pc.equation}>공급가 <b>{won(selected.supplyamt)}</b> <i>+</i> 세액 <b>{won(selected.vat)}</b> <i>=</i>
              <span className={pc.netValue}>합계 <b>{won(selected.totalamt)}</b>원</span></span>
            <div className={pc.saveActions}>
              {selected.invoiceurl && <a className={`${pc.btn} ${pc.btnNavy}`} style={{ display: 'inline-flex', alignItems: 'center', textDecoration: 'none' }}
                href={selected.invoiceurl} target="_blank" rel="noreferrer">보기</a>}
              {selected.checkable && <button type="button" className={`${pc.btn} ${pc.btnNavy}`} onClick={refreshRow} disabled={busy}>상태 확인</button>}
              {selected.cancelable && <button type="button" className={`${pc.btn} ${pc.btnRed}`} onClick={() => { setCancelDate(today); setCancelOpen(true); }} disabled={busy}>취소발행</button>}
            </div>
          </div>
        </>}
      </section>}
    </div>

    <ConfirmActionModal opened={confirmIssue} onClose={() => setConfirmIssue(false)} busy={busy}
      title="세금계산서를 발행할까요?" target={`${groups.length}장 · ${setup?.env === 'live' ? '국세청 전송' : '테스트 (국세청 전송 안 함)'}`}
      message={<>거래처마다 1장씩 볼타로 보냅니다.<br />발행완료된 장은 취소발행(수정세금계산서)으로만 되돌릴 수 있습니다.</>}
      actions={[{ label: '취소', kind: 'cancel', onClick: () => setConfirmIssue(false) },
        { label: '발행', kind: 'confirm', onClick: doIssue, loading: busy, autoFocus: true }]}>
      <ConfirmSummary rows={[
        ['작성일자', writeDate], ['구분', `${purpose === 'CLAIM' ? '청구' : '영수'} · ${taxtype === 'TAXABLE' ? '과세' : '영세율'}`],
        ['공급가액', `${won(sum.supply)}원`], ['세액', `${won(sum.vat)}원`],
        ['이용료', `${won(groups.length * (setup?.fee || 0))}원 (부가세 별도)`],
      ]} />
    </ConfirmActionModal>

    <ConfirmActionModal opened={Boolean(results)} onClose={() => setResults(null)} title="발행 결과"
      message={results ? `접수 ${results.filter((r) => r.status !== 'FAILED').length}장 · 실패 ${results.filter((r) => r.status === 'FAILED').length}장` : ''}
      actions={[{ label: '발행 내역 보기', kind: 'dark', onClick: () => { setResults(null); setTab('invoices'); } },
        { label: '확인', kind: 'confirm', onClick: () => setResults(null), autoFocus: true }]}>
      <ul className={ti.resultList}>
        {(results || []).map((r, i) => <li key={r.invoiceno || `${r.customcode}-${i}`}>
          <span className={r.status === 'FAILED' ? ti.failed : ti.waiting}>{r.customname || r.customcode} · {r.status === 'FAILED' ? '실패' : r.status === 'SENDING' ? '응답 대기' : '접수'}</span>
          <span title={r.message}>{r.message}</span>
        </li>)}
      </ul>
    </ConfirmActionModal>

    <ConfirmActionModal opened={emailOpen} onClose={() => setEmailOpen(false)} busy={busy} tone="orange"
      title="공급자 담당자 이메일" message={<>회사에 한 번 저장하면 모든 세금계산서에 공급자 담당자로 찍힙니다.<br />보통 세금계산서 담당 메일(예: tax@회사.com)을 씁니다.</>}
      actions={[{ label: '닫기', kind: 'cancel', onClick: () => setEmailOpen(false) },
        { label: '저장', kind: 'confirm', onClick: saveEmail, loading: busy, disabled: !isEmail(managerEmail) }]}>
      <input className={pc.input} value={managerEmail} onChange={(e) => setManagerEmail(e.currentTarget.value)} aria-label="공급자 담당자 이메일"
        placeholder="tax@company.com" onKeyDown={(e) => { if (e.key === 'Enter' && isEmail(managerEmail)) void saveEmail(); }} data-autofocus />
    </ConfirmActionModal>

    <ConfirmActionModal opened={cancelOpen && Boolean(selected)} onClose={() => setCancelOpen(false)} busy={busy}
      title="취소발행할까요?" target={selected ? `${selected.invoiceno} · ${selected.customname}` : ''}
      message={<>'계약의 해제' 수정세금계산서로 전액(−{won(selected?.totalamt)}원)을 상계합니다.<br />이용료 1장이 더 들고, 발행완료되면 원 매출을 다시 고칠 수 있습니다.</>}
      actions={[{ label: '닫기', kind: 'cancel', onClick: () => setCancelOpen(false) },
        { label: '취소발행', kind: 'confirm', onClick: doCancel, loading: busy }]}>
      <label className={ti.modalField}>계약 해제일(작성일자)
        <input type="date" className={`${pc.input} ${ti.dateInput}`} value={cancelDate} min={selected?.writedate} max={today} onChange={(e) => setCancelDate(e.currentTarget.value)} />
      </label>
    </ConfirmActionModal>
  </Box>;
}
