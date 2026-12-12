// 전자세금계산서 (메뉴: 매출 › 계산서관리 › 전자세금계산서, MenuID TAX_INVOICE) — 볼타 API 대리 정발행
// 화면 틀은 급여등록과 같다 (Payroll.module.css 를 그대로 쓴다)
//   위  : ‹ 2026년 11월 › · 연동 환경 · 진행 단계(인증서 등록 → 매출 선택 → 발행 · 확인) · [인증서 등록] / 그달 합계 5칸
//   왼쪽: [발행할 매출 | 발행 내역 | 이용료] 목록
//   오른쪽: 발행할 매출 = 고른 매출로 만들 세금계산서(거래처마다 1장) · 공급자 · 발행 설정 → [발행]
//           발행 내역   = 고른 세금계산서 상세(상태 · 국세청 승인번호 · 품목) → [보기] [상태 확인] [수정발행]
//   이용료는 목록만 넓게 — 어느 회사든 자기 회사의 그달 발행 장수 · 이용료 한 줄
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
// 세금계산서 상태(성공 · 실패 · 접수 · 확인 필요)는 모두 검정 굵은 글씨 하나로 (12/06)
const STATUS_CLASS = { ISSUED: ti.issued, FAILED: ti.issued, SENDING: ti.issued, REQUESTED: ti.issued };
const STEPS = ['인증서 등록', '매출 선택', '발행 · 확인'];
const SHORT = { 사업자등록번호: '사업자번호', 대표자명: '대표자', '거래처 등록': '거래처' };   // 목록 상태 칸용 짧은 이름
const TABS = [['targets', '발행할 매출'], ['invoices', '발행 내역'], ['usage', '이용료']];
// 발행 내역 상태 조건 (12/06): 처리 중 = 접수 · 확인 필요 (아직 결과 전)
const STATE_FILTERS = { 성공: ['ISSUED'], 실패: ['FAILED'], '처리 중': ['REQUESTED', 'SENDING'] };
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
  { key: 'total', label: '합계', width: 112, align: 'right' },
  { key: 'email', label: '받는 이메일', width: 190 }, { key: 'receipts', label: '매출전표', width: 170 },
];
// 이용료: 우리 회사의 그달 한 줄 (12/12: 충전금에서 돈이 빠진 날의 달 — 충전금현황과 같은 금액 · 부가세 별도)
// 12/12 결정: 발행 요청이 접수된 뒤 실패한 건도 이용료를 받는다 (실패 칸 = 그 건수, 이용 건수에 포함). 접수되지 않은 실패는 되돌림.
const USAGE_COLUMNS = [
  { key: 'ym', label: '월', width: 140, align: 'center' },
  { key: 'issued', label: '발행', width: 120, align: 'right' }, { key: 'canceled', label: '수정발행', width: 120, align: 'right' },
  { key: 'failed', label: '접수 후 실패', width: 120, align: 'right' },
  { key: 'count', label: '이용 건수', width: 120, align: 'right' }, { key: 'fee', label: '이용료(원, 부가세 별도)', width: 190, align: 'right' },
];
const ALIGN = { center: pc.center, right: pc.num };
// 상세의 이용료 줄 (12/12): 접수된 건은 실패해도 받고, 접수되지 않은 실패만 받지 않는다 (서버 Prepaid.billable_invoice 와 같은 기준)
const feeText = (row, prepaid) => {
  if (row.status === 'FAILED' && !row.issuancekey) return <span className={ti.muted}>접수되지 않아 청구하지 않음</span>;
  const tail = row.status === 'FAILED' ? ' · 접수 후 실패' : row.status === 'ISSUED' ? '' : ' · 결과 확인 중';
  return `${won(row.fee)}원 (부가세 별도${tail})${prepaid === false ? ' · 차감 없음' : ''}`;
};

// 안내 문구를 문장마다 한 줄로 ("…습니다. …" → 줄바꿈)
const sentences = (text) => String(text || '').split(/(?<=[.?!])\s+/).filter(Boolean);
// 발행 결과 창 첫 문장 (높임 평서문)
const resultSummary = (results) => {
  if (!results?.length) return '';
  const failed = results.filter((r) => r.status === 'FAILED').length;
  const total = results.length;
  if (!failed) return `${total}장 모두 발행 요청이 접수되었습니다.`;
  if (failed === total) return total === 1 ? '세금계산서를 발행하지 못했습니다. 아래 사유를 확인해 주세요.' : `${total}장 모두 발행하지 못했습니다. 아래 사유를 확인해 주세요.`;
  return `${total}장 중 ${total - failed}장은 접수되고 ${failed}장은 발행하지 못했습니다.`;
};

// 품목 표 (발행 미리보기 · 발행 내역 상세 공통): 규격은 '두께 × 폭 × 길이' 를 나눠 칸마다. 좁으면 좌우로 스크롤.
const ITEM_COLUMNS = [
  { key: 'date', label: '일자', width: 58, align: 'center' }, { key: 'name', label: '품목', width: 150 },
  { key: 't', label: '두께', width: 56, align: 'right' }, { key: 'w', label: '폭', width: 64, align: 'right' },
  { key: 'l', label: '길이', width: 64, align: 'right' }, { key: 'qty', label: '수량', width: 60, align: 'right' },
  { key: 'supply', label: '공급가액', width: 100, align: 'right' }, { key: 'tax', label: '세액', width: 88, align: 'right' },
];
const specParts = (spec) => {
  const parts = String(spec || '').split(' × ');
  if (parts.length === 3) return parts;
  if (parts.length === 2) return [parts[0], parts[1], ''];      // 길이 0은 규격에서 빠짐 (12/06) → 길이 칸 비움
  return [spec || '', '', ''];                                  // 그 밖의 예전 형식은 두께 칸에 그대로
};
function ItemTable({ items }) {
  const cols = useResizableColumns(ITEM_COLUMNS);   // 머리 칸 오른쪽 끝을 좌우로 끌어 너비 조절 (두 번 누르면 원래대로)
  return <div className={ti.itemScroll}>
    <table className={`${ti.miniGrid} ${ti.lined}`} style={{ width: `max(100%, ${cols.tableWidth}px)` }}>
      <colgroup>{ITEM_COLUMNS.map((c) => <col key={c.key} data-column-key={c.key} style={{ width: cols.widthOf(c) }} />)}</colgroup>
      <thead><tr>{ITEM_COLUMNS.map((c) => <th key={c.key} className={pickerClasses.resizableHead}>
        {c.label}<ColumnResizeHandle column={c} columns={cols} /></th>)}</tr></thead>
      <tbody>{items.map((it, i) => {
        const [t, w, l] = specParts(it.specification);
        const cell = { date: String(it.date).slice(5), name: it.name, t, w, l, qty: it.quantity ? won(it.quantity) : '', supply: won(it.supplyCost), tax: won(it.tax) };
        return <tr key={i} className={it.supplyCost < 0 ? ti.minusRow : ''}>
          {ITEM_COLUMNS.map((c) => <td key={c.key} className={ALIGN[c.align] || ''}
            title={c.key === 'name' ? [it.name, it.specification, it.description].filter(Boolean).join(' · ') : undefined}>{cell[c.key]}</td>)}
        </tr>;
      })}</tbody>
    </table>
  </div>;
}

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
  const [stateFilter, setStateFilter] = useState('');
  const [onlyOpen, setOnlyOpen] = useState(true);
  const [picked, setPicked] = useState(() => new Set());
  const [emails, setEmails] = useState({});            // 거래처코드 → 이번에 받을 이메일
  const [writeDate, setWriteDate] = useState(today);
  const [purpose, setPurpose] = useState('CLAIM');
  const taxtype = 'TAXABLE';   // 12/06: 영세율 숨김 — 과세만
  const [selectedNo, setSelectedNo] = useState('');
  const [previews, setPreviews] = useState({});         // 거래처코드 → 볼타로 보낼 품목 미리보기 {items, mode}
  const [openGroups, setOpenGroups] = useState(() => new Set());   // 품목 미리보기를 펼친 거래처     // 발행 내역에서 고른 세금계산서
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirmIssue, setConfirmIssue] = useState(false);
  const [results, setResults] = useState(null);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [failOpen, setFailOpen] = useState(false);   // 하루 넘게 결과가 없는 건 실패 처리 (12/06 A안)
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
      if (i.data.truncated) {   // 한 달 발행 내역이 너무 많으면 최근 건만 온다 → 일부만 보이는 것을 알린다
        notifications.show({ title: '발행 내역 일부 표시', color: 'yellow', autoClose: 8000,
          message: `${Number(month.slice(5))}월 발행 내역이 많아 최근 작성일자 순으로 ${Number(i.data.limit || 2000).toLocaleString()}건만 표시했습니다.` });
      }
      setPicked((cur) => new Set([...cur].filter((no) => (t.data.items || []).some((r) => r.receiptno === no && !r.invoiceno))));
    } catch (error) {
      if (my === seq.current) fail('조회 실패', error, '목록을 불러오지 못했습니다.');
    } finally { if (my === seq.current) setLoading(false); }
  }, []);

  // 이용료: 우리 회사의 그달 발행 장수 · 이용료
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
  useEffect(() => { void loadUsage(ym); }, [ym, loadUsage]);
  useEffect(() => () => clearInterval(certTimer.current), []);
  const reload = useCallback(() => {
    void loadSetup(); void loadMonth(ym); void loadUsage(ym);
  }, [loadMonth, loadSetup, loadUsage, ym]);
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
  // 인증서 등록 완료 화면(public/tax-cert-done.html)이 보내는 알림 → 창이 닫히기를 기다리지 않고 바로 확인
  //   (볼타 등록 결과 조회는 등록 후 30초 안에만 된다)
  const checkCertRef = useRef(checkCert);
  checkCertRef.current = checkCert;
  useEffect(() => {
    const onMessage = (event) => {
      if (event.origin !== window.location.origin || event.data?.type !== 'tax-cert-done') return;
      if (!certTimer.current) return;   // 이미 확인했으면 한 번만
      clearInterval(certTimer.current);
      certTimer.current = null;
      void checkCertRef.current();
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, []);
  const certOpening = useRef(false);   // 빠르게 두 번 눌러도 한 번만 (화면이 busy 로 다시 그려지기 전 두 번째 클릭 차단)
  const openCert = async () => {
    if (certOpening.current) return;
    // 팝업 차단을 피하려고 누르는 즉시 빈 창을 열고, 주소를 받으면 볼타 등록 화면으로 보낸다
    const win = window.open('about:blank', 'bolta-cert', 'width=560,height=760');
    if (!win) { notifications.show({ title: '인증서 등록', message: '팝업이 막혀 있습니다. 브라우저에서 팝업을 허용해 주세요.', color: 'red' }); return; }
    certOpening.current = true;
    setBusy(true);
    try {
      const { data } = await axios.post('/api/taxinvoice/cert/url', {}, authConfig());
      win.location.href = data.url;
      clearInterval(certTimer.current);
      certTimer.current = setInterval(() => {   // 등록 창이 닫히면 30초 안에 결과를 확인해야 한다
        if (!win.closed) return;
        clearInterval(certTimer.current);
        certTimer.current = null;
        void checkCert();
      }, 800);
    } catch (error) {
      win.close();
      fail('인증서 등록 준비 실패', error, '인증서 등록 화면을 열지 못했습니다.');
    } finally { certOpening.current = false; setBusy(false); }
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
    // 번호가 적혀 있는데 부족 목록에 있으면 틀린 번호 → '없음'이 아니라 '확인 필요'
    if (lack.length) return `${lack.join(' · ')} ${row.businessno && lack.includes('사업자번호') ? '확인 필요' : '없음'}`;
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
  // 충전식 고객사: 발행 뒤 잔액 · 부족 허용 금액을 넘으면 일부만 발행되지 않게 미리 막는다 (서버도 장마다 검사)
  const billing = setup?.billing;
  const issueFee = groups.length * (billing?.issue_fee || 0);
  const short = Boolean(billing?.prepaid && issueFee && billing.balance - issueFee < -billing.overdraft);
  const balanceRow = (fee) => (billing?.prepaid ? [['충전금 잔액', `${won(billing.balance)}원 → ${won(billing.balance - fee)}원`]] : []);
  const problems = [
    short && `충전금이 부족합니다 (잔액 ${won(billing.balance)}원). 충전금현황에서 충전해 주세요.`,
    !setup?.configured && '세금계산서 서비스를 준비하고 있습니다. 관리자에게 문의해 주세요.',
    setup?.missing?.length > 0 && `회사정보에서 ${withJosa(setup.missing.join(' · '), '을/를')} 입력해 주세요.`,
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
      window.dispatchEvent(new Event('prepaid-changed'));   // 헤더 종 충전금 알림
    } catch (error) { fail('발행 실패', error, '세금계산서를 보내지 못했습니다.'); } finally { setBusy(false); }
  };

  // ── 발행 내역 ──
  const shownInvoices = invoices.filter((r) => match(r.invoiceno, r.customname, r.ntsno, ...(r.receiptnos || []))
    && (!stateFilter || STATE_FILTERS[stateFilter].includes(r.status)));
  const selected = invoices.find((r) => r.invoiceno === selectedNo) || null;
  const selIndex = shownInvoices.findIndex((r) => r.invoiceno === selectedNo);
  const issuedRows = invoices.filter((r) => r.status === 'ISSUED');
  const issuedSum = issuedRows.reduce((s, r) => ({ supply: s.supply + r.supplyamt, vat: s.vat + r.vat }), { supply: 0, vat: 0 });
  const refreshRow = async () => {
    setBusy(true);
    try {
      const { data } = await axios.post(`/api/taxinvoice/invoices/${encodeURIComponent(selected.invoiceno)}/refresh`, {}, authConfig());
      setInvoices((cur) => cur.map((r) => (r.invoiceno === data.invoiceno ? data : r)));
      if (data.status === selected.status) notifications.show({ title: '상태 확인', message: '아직 처리 결과가 없습니다. 잠시 후 다시 확인해 주세요.', color: 'gray' });
      else { void loadMonth(ym); window.dispatchEvent(new Event('prepaid-changed')); }
    } catch (error) { fail('상태 확인 실패', error, '상태를 확인하지 못했습니다.'); } finally { setBusy(false); }
  };
  const doFail = async () => {
    setBusy(true);
    try {
      await axios.post(`/api/taxinvoice/invoices/${encodeURIComponent(selected.invoiceno)}/fail`, {}, authConfig());
      setFailOpen(false);
      window.dispatchEvent(new Event('prepaid-changed'));   // 접수되지 않은 건이면 이용료가 되돌아온다 (접수된 건은 그대로)
      notifications.show({ title: '실패 처리 완료', message: '이 세금계산서를 실패로 처리했습니다. [발행할 매출]에서 같은 매출을 다시 발행할 수 있습니다.', color: 'green' });
      void loadMonth(ym);
    } catch (error) {
      setFailOpen(false);
      fail('실패 처리 안 됨', error, '실패로 처리하지 못했습니다.');
      void loadMonth(ym);
    } finally { setBusy(false); }
  };
  const doCancel = async () => {
    setBusy(true);
    try {
      await axios.post(`/api/taxinvoice/invoices/${encodeURIComponent(selected.invoiceno)}/cancel`, { writedate: cancelDate }, authConfig());
      setCancelOpen(false);
      notifications.show({ title: '수정발행 접수', message: '수정발행 요청이 접수되었습니다. 발행이 완료되면 매출전표를 다시 수정할 수 있습니다.', color: 'green' });
      void loadMonth(ym);
      void loadSetup();
      window.dispatchEvent(new Event('prepaid-changed'));
    } catch (error) { fail('수정발행 실패', error, '수정발행을 보내지 못했습니다.'); } finally { setBusy(false); }
  };

  const issuer = setup?.issuer;
  // 운영 기준 화면: 연결 환경(테스트 · 운영)은 보여 주지 않고, 서비스가 준비되지 않았을 때만 알린다
  const envLabel = setup && !setup.configured ? '서비스 준비 중' : '';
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
      <Text component="span" className={userClasses.breadcrumbParent}>매출</Text>
      <Text component="span" className={userClasses.breadcrumbChevron}>›</Text>
      <Text component="span" className={userClasses.breadcrumbCurrent}>전자세금계산서</Text>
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
        {envLabel && <span className={ti.envTag}>{envLabel}</span>}

        <ol className={pc.steps} aria-label="진행 단계">
          {STEPS.map((label, i) => <li key={label} className={i < step ? pc.stepDone : i === step ? pc.stepNow : ''}><b>{i + 1}</b>{label}</li>)}
        </ol>
        <div className={pc.monthActions}>
          <button type="button" className={`${pc.btn} ${issuer?.cert_ok ? pc.btnNavy : pc.btnRed}`} onClick={openCert}
            disabled={busy || !setup?.configured || setup?.missing?.length > 0}
            title="열리는 창에서 회사 공동인증서를 직접 등록해 주세요. 인증서와 비밀번호는 저장하지 않습니다.">
            {issuer?.cert_ok ? '인증서 다시 등록' : '인증서 등록'}
          </button>
        </div>
      </div>
      <dl className={pc.kpis}>
        <div><dt>발행할 매출</dt><dd>{won(openTargets.length)}<small>건</small>{lackCount > 0 && <em>정보 부족 {lackCount}</em>}</dd></div>
        <div><dt>발행완료</dt><dd>{won(issuedRows.length)}<small>건</small></dd></div>
        <div><dt>공급가액 (발행완료)</dt><dd>{won(issuedSum.supply)}<small>원</small></dd></div>
        <div className={pc.kpiNet}><dt>세액 (발행완료)</dt><dd>{won(issuedSum.vat)}<small>원</small></dd></div>
        <div className={issuer?.cert_ok ? '' : ti.kpiWarn}><dt>공동인증서</dt>
          <dd>{!setup ? '-' : issuer?.cert_ok ? <>등록됨{issuer.days_left <= 3650 && <small className={ti.kpiSmall}>만료 {issuer.certexpires?.slice(0, 10)} · D-{issuer.days_left}</small>}</>
            : issuer?.certexpires ? '만료됨' : '미등록'}</dd></div>
      </dl>
    </section>

    <div className={`${pc.entryLayout} ${ti.layout} ${tab === 'usage' ? pc.entryFull : ''}`}>
      {/* 왼쪽: 목록 */}
      <section className={pc.listCard}>
        <div className={pc.listHead}>
          <div className={`${pc.tabs} ${ti.tabs}`} role="tablist">
            {TABS.map(([key, label]) => <button key={key} type="button" role="tab" aria-selected={tab === key} className={tab === key ? pc.tabOn : ''} onClick={() => setTab(key)}>
              {label}{tabCount[key] !== undefined && <> <span>{tabCount[key]}</span></>}
            </button>)}
          </div>
          <span className={pc.filterGap} />
          {tab === 'targets' && <label className={ti.check}><input type="checkbox" checked={onlyOpen} onChange={(e) => setOnlyOpen(e.currentTarget.checked)} />미발행만</label>}
          {tab === 'invoices' && <select className={`${pc.input} ${ti.statePick}`} value={stateFilter} onChange={(e) => setStateFilter(e.currentTarget.value)} aria-label="상태">
            <option value="">전체 상태</option>
            {Object.keys(STATE_FILTERS).map((label) => <option key={label} value={label}>{label}</option>)}
          </select>}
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
                  state: row.invoiceno ? <span className={STATUS_CLASS[row.invoicestatus]}>{row.invoicestatuslabel}</span>
                    : why ? <span className={ti.failed}>{why}</span>
                      : !emailOf(row) ? <span className={ti.waiting}>이메일 입력 필요</span> : <span className={pc.stateDone}>발행 가능</span>,
                };
                const titles = { customer: row.customname, item: row.itemtext, email: emailOf(row),
                  state: row.pending && !row.invoiceno ? `승인 대기 중인 요청(${row.pending})이 처리된 뒤 발행할 수 있습니다`
                    : why ? `거래처관리에서 ${withJosa(row.missing.join(' · '), '을/를')} 확인해 주세요` : row.invoiceno || '' };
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
                  kind: row.kind === 'CANCEL' ? '수정발행' : '정발행',
                  state: <><span className={STATUS_CLASS[row.status]}>{row.statuslabel}</span>{row.duplicateof && <b className={ti.dupMark}> · 중복 발행</b>}</>,
                  biz: bizText(row.supplied_bizno), supply: won(row.supplyamt), vat: won(row.vat), total: <b>{won(row.totalamt)}</b>,
                  email, receipts,
                };
                const titles = { customer: row.customname, state: row.duplicateof ? `같은 매출이 ${row.duplicateof}에도 발행되었습니다` : row.errormessage || '', email, receipts };
                return <tr key={row.invoiceno} className={`${row.invoiceno === selectedNo ? pc.selected : ''} ${row.status === 'FAILED' ? ti.done : ''}`}
                  onClick={() => setSelectedNo(row.invoiceno)}>
                  {INVOICE_COLUMNS.map((c, i) => bodyCell(INVOICE_COLUMNS, invoiceCols, i, content[c.key], { title: titles[c.key] }))}
                </tr>;
              })}
              {!shownInvoices.length && <tr><td colSpan={INVOICE_COLUMNS.length} className={pc.emptyCell}>{loading ? '조회 중...' : (stateFilter || keyword ? '조건에 맞는 세금계산서가 없습니다.' : `${ymLabel(ym)}에 보낸 세금계산서가 없습니다.`)}</td></tr>}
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
              {usage && (usage.count || usage.fee || usage.failed) ? <tr>
                {usageColumns.map((c, i) => bodyCell(usageColumns, usageCols, i, c.key === 'ym' ? ymLabel(usage.ym)
                  : c.key === 'fee' ? <b>{won(usage.fee)}</b> : won(usage[c.key])))}
              </tr> : null}
              {/* 12/06: 이용료가 없는 달은 안내 문구 없이 머리 칸만 */}
            </tbody>
          </table>}
          {tab === 'usage' && billing?.prepaid && <p className={ti.usageNote}>충전금에서 빠진 날 기준으로 집계하므로 충전금현황과 금액이 같습니다. 발행 요청이 접수된 뒤 실패한 건도 이용료에 포함됩니다.{usage?.pending > 0 && ` 결과를 기다리는 ${won(usage.pending)}건이 포함되어 있습니다.`}</p>}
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
            {open && (pv ? <ItemTable items={pv.items} /> : <p className={pc.itemNote}>품목을 불러오는 중...</p>)}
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
              <span>과세</span>{/* 12/06: 매출이 항상 부가세 10%로 저장되므로 영세율은 숨김 (매출등록에 영세율 구분이 생기면 다시 연다) */}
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
            <p className={ti.notice}>공급자 정보는 한 번만 등록해 두시면 모든 세금계산서에 동일하게 적용됩니다.<br />상호, 사업자번호, 대표자는 [회사정보]에 등록된 정보로 표시됩니다.<br />이용료는 정발행 {won(setup?.billing?.issue_fee)}원, 수정발행 {won(setup?.billing?.amend_fee)}원(부가세 별도)입니다.<br />발행 요청이 접수된 뒤 국세청 발행에 실패한 건도 이용료가 부과되며, 요청이 접수되지 않은 건은 받지 않습니다.</p>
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
            <span className={pc.personMeta}>{selected.invoiceno} · {selected.kind === 'CANCEL' ? `수정발행 (원본 ${selected.orginvoiceno})` : '정발행'}</span>
            <div className={pc.personNav}>
              <button type="button" className={`${pc.btn} ${pc.btnGray} ${pc.btnSmall}`} onClick={() => setSelectedNo(shownInvoices[selIndex - 1].invoiceno)} disabled={selIndex <= 0}>이전</button>
              <span>{selIndex + 1} / {shownInvoices.length}</span>
              <button type="button" className={`${pc.btn} ${pc.btnGray} ${pc.btnSmall}`} onClick={() => setSelectedNo(shownInvoices[selIndex + 1].invoiceno)} disabled={selIndex < 0 || selIndex >= shownInvoices.length - 1}>다음</button>
            </div>
          </div>
          {selected.failable && <div className={pc.lockNote}>국세청 처리 결과를 하루 넘게 받지 못했습니다.<br />
            발행되지 않은 건이라면 [실패 처리]를 누른 뒤 같은 매출을 다시 발행해 주세요.</div>}
          {selected.duplicateof && <div className={pc.lockNote}>같은 매출전표가 세금계산서 {selected.duplicateof}에도 들어 있습니다.<br />
            실패 처리한 세금계산서가 뒤늦게 발행되어 두 장이 되었습니다. 한 장을 [수정발행]으로 취소해 주세요.</div>}
          {selected.status === 'FAILED' && <div className={pc.lockNote}>이 세금계산서는 발행되지 않았습니다. {selected.errormessage}<br />
            {selected.issuancekey ? '발행 요청이 접수된 뒤 실패한 건이라 이용료는 되돌려지지 않습니다. ' : ''}내용을 확인하신 뒤 [발행할 매출]에서 같은 매출을 다시 발행해 주세요.</div>}
          <div className={pc.detailScroll}>
            <div className={pc.itemHead}><h4>세금계산서</h4><span className={STATUS_CLASS[selected.status]}>{selected.statuslabel}</span></div>
            <div className={ti.kv}><span>작성일자</span><span>{selected.writedate}</span></div>
            <div className={ti.kv}><span>구분</span><span>{selected.purpose === 'CLAIM' ? '청구' : '영수'} · {selected.taxtype === 'TAXABLE' ? '과세' : '영세율'}</span></div>
            <div className={ti.kv}><span>국세청 승인번호</span><span>{selected.ntsno || <span className={ti.muted}>{selected.status === 'ISSUED' ? '상태 확인으로 가져옵니다' : '발행완료 후 표시'}</span>}</span></div>
            <div className={ti.kv}><span>공급받는자</span><span>{selected.customname} · {bizText(selected.supplied_bizno)}</span></div>
            <div className={ti.kv}><span>받는 이메일</span><span>{[selected.supplied_email, selected.supplied_email2].filter(Boolean).join(', ')}</span></div>
            <div className={`${ti.kv} ${ti.kvWrap}`}><span>매출전표</span><span>{selected.receiptnos.join(', ') || '-'}</span></div>
            {selected.cancelno && <div className={ti.kv}><span>수정발행</span><span>{selected.cancelno}</span></div>}
            <div className={ti.kv}><span>이용료</span><span>{feeText(selected, billing?.prepaid)}</span></div>

            {selected.items?.length > 0 && <div className={pc.subSection}>
              <h4>품목</h4>
              <ItemTable items={selected.items} />
            </div>}
          </div>
          <div className={pc.saveBar}>
            <span className={pc.equation}>공급가 <b>{won(selected.supplyamt)}</b> <i>+</i> 세액 <b>{won(selected.vat)}</b> <i>=</i>
              <span className={pc.netValue}>합계 <b>{won(selected.totalamt)}</b>원</span></span>
            <div className={pc.saveActions}>
              {selected.invoiceurl && <a className={`${pc.btn} ${pc.btnNavy}`} style={{ display: 'inline-flex', alignItems: 'center', textDecoration: 'none' }}
                href={selected.invoiceurl} target="_blank" rel="noreferrer">보기</a>}
              {selected.checkable && <button type="button" className={`${pc.btn} ${pc.btnNavy}`} onClick={refreshRow} disabled={busy}>상태 확인</button>}
              {selected.failable && <button type="button" className={`${pc.btn} ${pc.btnRed}`} onClick={() => setFailOpen(true)} disabled={busy}>실패 처리</button>}
              {selected.cancelable && <button type="button" className={`${pc.btn} ${pc.btnRed}`} onClick={() => { setCancelDate(today); setCancelOpen(true); }} disabled={busy}>수정발행</button>}
            </div>
          </div>
        </>}
      </section>}
    </div>

    <ConfirmActionModal opened={failOpen} onClose={() => setFailOpen(false)} busy={busy}
      title="이 세금계산서를 실패로 처리할까요?" target={selected ? selected.customname : ''}
      message={<>처리하기 전에 발행 결과를 한 번 더 확인하며, 발행이 완료된 건은 실패로 바뀌지 않습니다.<br />실패로 처리하면 매출전표를 다시 발행할 수 있습니다.<br />
        {selected?.issuancekey ? '발행 요청이 접수된 건이라 이용료는 되돌려지지 않습니다.' : '발행 요청이 접수되지 않은 것으로 확인되면 이용료를 되돌려 드립니다.'}</>}
      actions={[{ label: '취소', kind: 'cancel', onClick: () => setFailOpen(false) },
        { label: '실패 처리', kind: 'confirm', onClick: doFail, loading: busy }]}>
      {selected && <ConfirmSummary rows={[['세금계산서', selected.invoiceno], ['합계', `${won(selected.totalamt)}원`],
        ['요청 일시', String(selected.createdat || '').slice(0, 16).replace('T', ' ')]]} />}
    </ConfirmActionModal>
    <ConfirmActionModal opened={confirmIssue} onClose={() => setConfirmIssue(false)} busy={busy}
      title="세금계산서를 발행할까요?" target={`${groups.length}장 발행`}
      message={<>거래처별로 한 장씩 국세청에 발행됩니다.<br />발행된 세금계산서는 수정발행으로만 되돌릴 수 있습니다.</>}
      actions={[{ label: '취소', kind: 'cancel', onClick: () => setConfirmIssue(false) },
        { label: '발행', kind: 'confirm', onClick: doIssue, loading: busy, autoFocus: true }]}>
      <ConfirmSummary rows={[
        ['작성일자', writeDate], ['구분', `${purpose === 'CLAIM' ? '청구' : '영수'} · ${taxtype === 'TAXABLE' ? '과세' : '영세율'}`],
        ['공급가액', `${won(sum.supply)}원`], ['세액', `${won(sum.vat)}원`],
        ['이용료', `${won(issueFee)}원 (부가세 별도)`],
        ...balanceRow(issueFee),
      ]} />
    </ConfirmActionModal>

    <ConfirmActionModal opened={Boolean(results)} onClose={() => setResults(null)} title="발행 결과"
      message={resultSummary(results)}
      actions={[{ label: '발행 내역 보기', kind: 'dark', onClick: () => { setResults(null); setTab('invoices'); } },
        { label: '확인', kind: 'confirm', onClick: () => setResults(null), autoFocus: true }]}>
      <ul className={ti.resultList}>
        {(results || []).map((r, i) => <li key={r.invoiceno || `${r.customcode}-${i}`}>
          <div className={ti.resultHead}>
            <b>{r.customname || r.customcode}</b>
            <span className={`${ti.resultTag} ${r.status === 'FAILED' ? ti.resultFail : r.status === 'SENDING' ? ti.resultWait : ti.resultOk}`}>
              {r.status === 'FAILED' ? '실패' : r.status === 'SENDING' ? '확인 필요' : '접수 완료'}</span>
          </div>
          {r.message && <p className={ti.resultMsg}>{sentences(r.message).map((line, j) => <span key={j}>{line}</span>)}</p>}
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
      title="세금계산서를 수정발행할까요?" target={selected ? selected.customname : ''}
      message={<>원 세금계산서의 금액 전체를 차감하는 수정세금계산서가 발행됩니다.<br />수정발행이 완료되면 매출전표를 다시 수정할 수 있습니다.</>}
      actions={[{ label: '닫기', kind: 'cancel', onClick: () => setCancelOpen(false) },
        { label: '수정발행', kind: 'confirm', onClick: doCancel, loading: busy }]}>
      <ConfirmSummary rows={[
        ['원 세금계산서', selected?.invoiceno || ''],
        ['차감 금액', `−${won(selected?.totalamt)}원`],
        ['작성일자', <input key="d" type="date" className={`${pc.input} ${ti.dateInput}`} value={cancelDate} min={selected?.writedate} max={today}
          onChange={(e) => setCancelDate(e.currentTarget.value)} aria-label="수정발행 작성일자" />],
        ['이용료', `${won(setup?.billing?.amend_fee || 0)}원 (부가세 별도)`],
        ...balanceRow(setup?.billing?.amend_fee || 0),
      ]} />
    </ConfirmActionModal>
  </Box>;
}
