import { useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { ActionIcon, Badge, Box, Button, Group, Loader, Pagination, Paper, Select, Stack, Table, Text, TextInput } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconCopy, IconDeviceFloppy, IconFileImport, IconFileSpreadsheet, IconFilter, IconPlus, IconPrinter, IconSearch, IconTrash, IconX } from '@tabler/icons-react';
import { PageRibbonContext } from '../../components/layout/MainLayout';
import ErpDateInput from '../../components/common/ErpDateInput';
import ConfirmDeleteModal from '../../components/common/ConfirmDeleteModal';
import UnsavedConfirmModal from '../../components/common/UnsavedConfirmModal';
import usePageReactivated from '../../components/common/usePageReactivated';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import codeClasses from '../../styles/pages/CodeMasterPage.module.css';
import classes from '../../styles/pages/InboundRegister.module.css';
import own from '../../styles/pages/ReturnRegister.module.css';
import outboundClasses from '../../styles/pages/OutboundRegister.module.css';
import { cachedDateFormat, kstDate, todayKST } from '../../utils/dateFormat';
import { apiErrorMessage } from '../../utils/apiError';
import { isApprovalPending, notifyApprovalPending } from '../../utils/approval';
import { loadXLSXOrNotify } from '../../utils/excelSafe';
import { applyExcelHeaderStyle } from '../../utils/excelHeaderStyle';
import { useUnsavedChanges } from '../../utils/dirtyRegistry';
import { useRequestKey } from '../../utils/requestKey';
import ReturnOriginalPicker from './ReturnOriginalPicker';
import { amountShare, returnableOf, decimalText, formatAmount, formatNumber, roundTo } from './returnMath';

// 매입반품 · 매출반품 공용 화면. 원전표(매입 · 매출)의 줄을 불러와 반품 수량 · 중량만 입력한다.
// 금액 · 원가 · 재고는 서버가 원 줄 기준으로 계산하고(화면 금액은 미리보기), 저장 후에는 수정 없이 삭제만 할 수 있다.
export const RETURN_CONFIGS = {
  inbound: {
    kind: 'inbound', api: '/api/inbound-return', menu: '매입', title: '매입반품', party: '매입처', orgTitle: '원 매입전표', loadLabel: '매입전표 조회',
    orgDate: '매입일자', orgQty: '매입', listTitle: '매입반품 목록', detailTitle: '매입반품 상세',
    newHint: '오른쪽 [매입전표 조회]로 반품할 매입전표를 골라 주세요. 그 매입 재고를 매출 · 가공 · 재고이동에 쓴 줄은 반품할 수 없습니다.',
    effect: '저장하면 그 매입 재고가 줄고 매입처 미지급금이 반품 공급가만큼 줄어듭니다.',
    lookupHint: '반품일자를 입력한 뒤 돌려보낼 매입전표와 줄을 선택합니다.',
  },
  outbound: {
    kind: 'outbound', api: '/api/outbound-return', menu: '매출', title: '매출반품', party: '매출처', orgTitle: '원 매출전표', loadLabel: '매출전표 조회',
    orgDate: '매출일자', orgQty: '판매', listTitle: '매출반품 목록', detailTitle: '매출반품 상세',
    newHint: '오른쪽 [매출전표 조회]로 반품받을 매출전표를 골라 주세요. 판매한 수량 안에서는 수금 후에도 반품할 수 있습니다.',
    effect: '저장하면 원래 재고로 되돌아오고 매출처 미수금이 반품 공급가만큼 줄어듭니다. 반품이 붙은 매출은 수정 · 삭제할 수 없습니다.',
    lookupHint: '반품일자를 입력한 뒤 돌려받을 매출전표와 줄을 선택합니다.',
  },
};

const PAGE_SIZE_OPTIONS = [{ value: '15', label: '15개씩' }, { value: '50', label: '50개씩' }, { value: '100', label: '100개씩' }];
const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const dateText = (value) => (value ? String(value).slice(0, 10) : '');
const dateTimeText = (value) => {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const parts = cachedDateFormat('en-CA', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(date);
  const get = (type) => parts.find((part) => part.type === type)?.value || '';
  return `${get('year')}-${get('month')}-${get('day')} ${get('hour')}:${get('minute')}`;
};
// 엑셀 등록 · 수정 일시: 초까지 (매입등록 · 매출등록 엑셀과 같은 표기)
const excelDateTimeText = (value) => {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const parts = cachedDateFormat('en-CA', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }).formatToParts(date);
  const get = (type) => parts.find((part) => part.type === type)?.value || '';
  return `${get('year')}-${get('month')}-${get('day')} ${get('hour')}:${get('minute')}:${get('second')}`;
};
// 엑셀 숫자 칸 (계산 · 합계가 되도록 숫자로 넣는다)
const excelNumber = (value) => {
  if (value === null || value === undefined || String(value).trim() === '') return '';
  const number = Number(String(value).replace(/,/g, ''));
  return Number.isFinite(number) ? number : value;
};
const safeFilePart = (value) => {
  const invalidCharacters = '<>:"/\\|?*';
  const safePart = [...String(value || '').trim()]
    .map((character) => (character.charCodeAt(0) < 32 || invalidCharacters.includes(character) ? '_' : character))
    .join('')
    .replace(/\s+/g, '_');
  return safePart || '미입력';
};
// 규격 칸: 두께 · 폭 · 길이를 따로 (0 이면 비움)
const specCell = (value) => (Number(value) > 0 ? formatNumber(value) : '');
const monthStart = () => { const today = kstDate(); return `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-01`; };
const monthEnd = () => { const today = kstDate(); const last = new Date(today.getFullYear(), today.getMonth() + 1, 0).getDate(); return `${monthStart().slice(0, 8)}${String(last).padStart(2, '0')}`; };
// 조회조건: 매입등록 · 매출등록과 같게 (기간 이번 달 1일~말일 · 거래처 · 창고 · 전표번호) + 반품만의 원전표번호
const makeFilters = () => ({ date_from: monthStart(), date_to: monthEnd(), customer: '', warehouse: '', receiptno: '', orgreceiptno: '' });
const FILTER_TEXT_KEYS = ['customer', 'warehouse', 'receiptno', 'orgreceiptno'];
const emptyHeader = () => ({ receptdate: todayKST(), orgreceiptno: '', orgreceptdate: '', customcode: '', customname: '', manager: '', description: '' });

// 반품 수량 몫의 중량 한도 = 남은 중량 × (반품 수량 ÷ 남은 수량), 소수 3자리. 수량 전부면 남은 중량 전부 (서버 weight_share 와 같은 계산)
const weightShareOf = (line, qty) => {
  const { qty: maxQty, weight: maxWeight } = returnableOf(line);
  // 수량을 아직 안 넣었으면 남은 중량까지 (수량 0 검사는 따로 한다)
  if (!(maxQty > 0) || !(qty > 0) || !(qty < maxQty)) return maxWeight;
  return roundTo(maxWeight * qty / maxQty, 3);
};

const LIST_COLUMNS = [
  ['receptdate', '반품일자', 100], ['receiptno', '반품번호', 150], ['customname', '거래처', 130], ['orgreceiptno', '원전표', 155],
  ['first_item', '품명', 150], ['total_qty', '수량', 70], ['total_weight', '중량', 90], ['supply_amount', '공급가', 125],
  ['vat_amount', '부가세', 115], ['total_amount', '합계금액', 125], ['created_at', '등록일자', 130],
  ['created_by', '등록자', 80],
];

// 열 너비 조절 (매입등록과 같은 방식): 머리글 오른쪽 끝을 끌면 그 열이 넓어지고 좁아진다.
// 끄는 동안 같은 group 의 <col> (아래 소계 표 포함) · 표 최소 너비를 함께 바꾸고, 놓을 때 상태에 저장한다.
const useColumnResize = (group, defaults) => {
  const [widths, setWidths] = useState(defaults);
  const startResize = useCallback((event, index) => {
    event.preventDefault();
    event.stopPropagation();
    const scope = event.currentTarget.closest('[data-resize-scope]') || document;
    const startX = event.clientX;
    const start = widths[index];
    const total = widths.reduce((sum, width) => sum + width, 0);
    let next = start;
    const move = (pointerEvent) => {
      next = Math.max(36, Math.min(1600, start + pointerEvent.clientX - startX));
      scope.querySelectorAll(`col[data-resize-col="${group}-${index}"]`).forEach((col) => { col.style.width = `${next}px`; });
      scope.querySelectorAll(`table[data-resize-table="${group}"]`).forEach((table) => { table.style.minWidth = `${total + next - start}px`; });
    };
    const finish = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', finish);
      window.removeEventListener('pointercancel', finish);
      setWidths((current) => current.map((width, at) => (at === index ? next : width)));
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', finish);
    window.addEventListener('pointercancel', finish);
  }, [group, widths]);
  return {
    tableWidth: widths.reduce((sum, width) => sum + width, 0),
    cols: widths.map((width, index) => <col key={index} data-resize-col={`${group}-${index}`} style={{ width }} />),
    handle: (index) => <span className={codeClasses.columnResizeHandle} onPointerDown={(event) => startResize(event, index)} role="separator" aria-label="열 너비 조절" />,
  };
};

const NEW_LINE_WIDTHS = [36, 44, 140, 76, 56, 64, 64, 64, 64, 80, 64, 80, 72, 86, 78, 96, 84, 100, 80, 64, 120];
const SAVED_LINE_WIDTHS = [36, 44, 140, 76, 56, 64, 64, 64, 70, 78, 76, 96, 84, 100, 96, 80, 64, 110];

export default function ReturnRegisterPage({ kind }) {
  const config = RETURN_CONFIGS[kind];
  const pageLayout = useContext(PageRibbonContext);
  const registerPageRibbon = pageLayout?.registerPageRibbon;
  const listResize = useColumnResize('list', LIST_COLUMNS.map((column) => column[2]));
  const showOrgCols = true;   // 상세 비고 왼쪽에 원전표번호 · 원순번 (헤더의 원전표 칸 대신)
  const withOrgCols = (widths) => (showOrgCols ? [...widths.slice(0, -1), 130, 64, widths[widths.length - 1]] : widths);
  const newResize = useColumnResize('new', withOrgCols(NEW_LINE_WIDTHS));
  const savedResize = useColumnResize('saved', withOrgCols(SAVED_LINE_WIDTHS));
  const orgColCount = showOrgCols ? 2 : 0;

  const [filterInputs, setFilterInputs] = useState(makeFilters);
  const [filters, setFilters] = useState(makeFilters);
  const [filterOpen, setFilterOpen] = useState(true);
  const [receipts, setReceipts] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(15);
  const [loading, setLoading] = useState(false);
  const focusRef = useRef('');
  const requestIdRef = useRef(0);
  const subtotalRef = useRef(null);   // 목록 소계 줄 (목록을 가로로 넘기면 같이 넘긴다)
  const listTableRef = useRef(null);   // 목록 표 (가로 스크롤 막대는 매입 기본처럼 소계 줄 아래에 따로 둔다)

  const [mode, setMode] = useState('new');            // new = 새 반품 입력 · saved = 저장된 반품 보기
  const [saved, setSaved] = useState(null);           // 저장된 반품 (머리 + 줄 + edit_lock)
  const [header, setHeader] = useState(emptyHeader);
  const [lines, setLines] = useState([]);             // 새 반품: 원 줄 + 입력 (qty · weight · description 문자열)
  const [checked, setChecked] = useState([]);         // 새 반품에서 뺄 줄 (원 순번)
  const [detailLoading, setDetailLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteBlocked, setDeleteBlocked] = useState('');

  // 저장된 반품에서 담당자만 고친 상태 (매입등록처럼 [저장]으로 반영한다)
  const managerChanged = mode === 'saved' && Boolean(saved) && (header.manager || '').trim() !== (saved?.manager || '').trim();
  const drafting = (mode === 'new' && lines.length > 0) || managerChanged;
  const saveManagerRef = useRef(null);
  useUnsavedChanges(drafting);
  const requestKey = useRequestKey(drafting);

  // ── 목록 ────────────────────────────────────────────────────────
  const loadList = useCallback(async (requestedPage, requestedFilters, requestedPageSize) => {
    const requestId = ++requestIdRef.current;
    setLoading(true);
    try {
      const params = { page: requestedPage, page_size: requestedPageSize };
      Object.entries(requestedFilters).forEach(([key, value]) => { if (String(value || '').trim()) params[key] = String(value).trim(); });
      if (focusRef.current) params.focus_receiptno = focusRef.current;
      const { data } = await axios.get(`${config.api}/receipts`, { ...authConfig(), params });
      if (requestId !== requestIdRef.current) return;
      setReceipts(data.items || []);
      setTotal(data.total || 0);
      if (focusRef.current && data.page && data.page !== requestedPage) setPage(data.page);
      focusRef.current = '';
    } catch (error) {
      if (requestId === requestIdRef.current) {
        notifications.show({ title: `${config.title} 조회 실패`, message: apiErrorMessage(error, '목록을 불러오지 못했습니다.'), color: 'red' });
      }
    } finally {
      if (requestId === requestIdRef.current) setLoading(false);
    }
  }, [config]);

  useEffect(() => { void loadList(page, filters, pageSize); }, [loadList, page, filters, pageSize]);
  // 열려 있는 저장된 반품의 삭제 불가 배지(월마감 · 삭제 승인 대기 · 재고 재사용)만 다시 읽는다 ([조회] · 탭 복귀 때)
  const refreshLock = () => {
    const receiptno = mode === 'saved' ? saved?.receiptno : '';
    if (!receiptno) return;
    axios.get(`${config.api}/receipts/${encodeURIComponent(receiptno)}`, authConfig())
      .then(({ data }) => setSaved((current) => (current?.receiptno === receiptno && data?.receipt ? { ...current, edit_lock: data.receipt.edit_lock, edit_lock_label: data.receipt.edit_lock_label } : current)))
      .catch(() => {});
  };
  usePageReactivated(() => {
    void loadList(page, filters, pageSize);
    refreshLock();
  });

  const runSearch = useCallback(() => {
    if (filterInputs.date_from && filterInputs.date_to && filterInputs.date_from > filterInputs.date_to) {
      notifications.show({ title: '조회 조건 확인', message: '시작일은 종료일보다 늦을 수 없습니다.', color: 'orange' });
      return;
    }
    setFilters({ ...filterInputs, ...Object.fromEntries(FILTER_TEXT_KEYS.map((key) => [key, filterInputs[key].trim()])) });
    setPage(1);
    refreshLock();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- refreshLock 은 지금 열린 반품만 읽는 일회성 호출
  }, [filterInputs, mode, saved?.receiptno]);

  // ── 상세 ────────────────────────────────────────────────────────
  const resetEditor = useCallback(() => {
    setMode('new');
    setSaved(null);
    setHeader(emptyHeader());
    setLines([]);
    setChecked([]);
  }, []);

  // 입력 중인 반품을 버릴지 묻는 창 (다른 화면과 같은 공통 확인 창). 확인 = true · 취소 = false
  const [discardAsk, setDiscardAsk] = useState(null);
  const confirmDiscard = useCallback(() => (drafting ? new Promise((resolve) => setDiscardAsk({ resolve })) : Promise.resolve(true)), [drafting]);
  const answerDiscard = (ok) => { discardAsk?.resolve(ok); setDiscardAsk(null); };

  const openReturn = useCallback(async (receiptno) => {
    if (!receiptno) return;
    if (!(await confirmDiscard())) return;
    setDetailLoading(true);
    try {
      const { data } = await axios.get(`${config.api}/receipts/${encodeURIComponent(receiptno)}`, authConfig());
      const receipt = data.receipt;
      setSaved(receipt);
      setMode('saved');
      setHeader({ receptdate: dateText(receipt.receptdate), orgreceiptno: receipt.orgreceiptno, orgreceptdate: dateText(receipt.orgreceptdate),
        customcode: receipt.customcode, customname: receipt.customname, manager: receipt.manager || '', description: receipt.description || '' });
      setLines([]);
      setChecked([]);
    } catch (error) {
      notifications.show({ title: '반품 전표 조회 실패', message: apiErrorMessage(error, '반품 전표를 불러오지 못했습니다.'), color: 'red' });
    } finally {
      setDetailLoading(false);
    }
  }, [config, confirmDiscard]);

  const openPicker = useCallback(async () => {
    if (mode !== 'new') {
      if (!(await confirmDiscard())) return;
      resetEditor();
    }
    setPickerOpen(true);
  }, [mode, confirmDiscard, resetEditor]);

  const startNew = useCallback(async () => {
    if (!(await confirmDiscard())) return;
    resetEditor();
    setPickerOpen(true);
  }, [confirmDiscard, resetEditor]);

  const applyOriginal = useCallback((original, pickedLines) => {
    setMode('new');
    setSaved(null);
    setHeader((current) => ({
      ...current, orgreceiptno: original.receiptno, orgreceptdate: dateText(original.receptdate),
      customcode: original.customcode, customname: original.customname,
      receptdate: current.receptdate < dateText(original.receptdate) ? dateText(original.receptdate) : current.receptdate,
    }));
    setLines(pickedLines.map((line) => {
      // 불러오기 창에서 입력한 반품 수량 · 중량 그대로 (없으면 남은 양 전부)
      const { qty, weight } = returnableOf(line);
      return { ...line, input_qty: line.input_qty || decimalText(qty), input_weight: line.input_weight || decimalText(weight), input_description: '' };
    }));
    setChecked([]);
    setPickerOpen(false);
  }, []);

  const changeLine = useCallback((lineno, field, value) => {
    const clean = field === 'input_description' ? value : value.replace(/[^0-9.]/g, '').replace(/(\..*)\./g, '$1');
    setLines((current) => current.map((line) => {
      if (line.lineno !== lineno) return line;
      const { qty, weight } = returnableOf(line);
      // 반품할 양은 반품 가능한 양을 넘겨 넣을 수 없다 (넘기면 가능한 양으로 맞춘다).
      // 중량은 반품 수량 몫까지만 (예: 50개 · 175kg 에서 25개 → 87.5kg 까지) — 서버도 같은 규칙으로 막는다
      const limit = field === 'input_qty' ? qty : field === 'input_weight' ? weightShareOf(line, Number(line.input_qty)) : null;
      const capped = limit != null && clean !== '' && Number(clean) > limit ? decimalText(limit) : clean;
      const next = { ...line, [field]: capped };
      if (field === 'input_qty') {
        // 수량을 바꾸면 중량은 남은 양 비율로 (전부면 남은 중량 전부) — 직접 고칠 수 있다
        const q = Number(capped);
        if (Number.isFinite(q) && q > 0 && qty > 0) next.input_weight = decimalText(q >= qty ? weight : roundTo(weight * q / qty, 3));
      }
      return next;
    }));
  }, []);

  const lineState = useCallback((line) => {
    const { qty: maxQty, weight: maxWeight } = returnableOf(line);
    const qty = Number(line.input_qty);
    const weight = Number(line.input_weight);
    let error = '';
    if (!(qty > 0) || !(weight > 0)) error = '반품 수량 · 중량은 0보다 커야 합니다.';
    else if (qty > maxQty + 1e-9 || weight > maxWeight + 1e-9) error = `반품할 수 있는 양(수량 ${formatNumber(maxQty)} · 중량 ${formatNumber(maxWeight)}kg)을 넘었습니다.`;
    else if (weight > weightShareOf(line, qty) + 1e-9) error = `반품 수량 ${formatNumber(qty)}에 해당하는 중량은 ${formatNumber(weightShareOf(line, qty))}kg 까지입니다.`;
    else if ((Math.abs(qty - maxQty) < 1e-9) !== (Math.abs(weight - maxWeight) < 1e-9)) error = '수량을 전부 반품하면 중량도 남은 양 전부여야 합니다 (반대도 같음).';
    const amounts = error ? { supply: 0, vat: 0 } : amountShare(line, qty, weight, kind);
    return { error, qty, weight, ...amounts };
  }, [kind]);

  const computed = useMemo(() => lines.map((line) => ({ line, ...lineState(line) })), [lines, lineState]);
  const firstError = useMemo(() => computed.find((row) => row.error) || null, [computed]);
  const totals = useMemo(() => {
    // 수량은 수량단위별로 묶어 '10EA, 2BOX' (매입등록 소계와 같은 표기)
    const qtyByUnit = (entries) => {
      const byUnit = new Map();
      entries.forEach(([unit, qty]) => byUnit.set(unit || 'EA', (byUnit.get(unit || 'EA') || 0) + qty));
      return [...byUnit.entries()].map(([unit, qty]) => `${formatNumber(qty)}${unit}`).join(', ');
    };
    if (mode === 'saved') {
      const items = saved?.items || [];
      const sums = items.reduce((sum, item) => ({ qty: sum.qty + Number(item.qty || 0), weight: sum.weight + Number(item.weight || 0),
        supply: sum.supply + Number(item.supplyamt || 0), vat: sum.vat + Number(item.vat || 0), cost: sum.cost + Number(item.costamt || 0) }),
      { qty: 0, weight: 0, supply: 0, vat: 0, cost: 0 });
      return { ...sums, qtyText: qtyByUnit(items.map((item) => [item.qtyunit_name || item.qtyunit, Number(item.qty || 0)])) };
    }
    const sums = computed.reduce((sum, row) => ({ qty: sum.qty + (row.qty || 0), weight: sum.weight + (row.weight || 0),
      supply: sum.supply + row.supply, vat: sum.vat + row.vat, cost: 0 }), { qty: 0, weight: 0, supply: 0, vat: 0, cost: 0 });
    return { ...sums, qtyText: qtyByUnit(computed.map((row) => [row.line.qtyunit_name || row.line.qtyunit, row.qty || 0])) };
  }, [mode, saved, computed]);

  // ── 저장 · 삭제 ─────────────────────────────────────────────────
  const save = useCallback(async () => {
    if (mode !== 'new') {
      // 저장된 반품은 담당자만 고칠 수 있다 (수량 · 금액은 삭제 후 다시 등록)
      await saveManagerRef.current?.();
      return;
    }
    if (!header.orgreceiptno || !lines.length) {
      notifications.show({ title: '반품할 줄이 없습니다', message: `[${config.loadLabel}]로 반품할 줄을 먼저 넣어 주세요.`, color: 'orange' });
      return;
    }
    if (!header.receptdate) {
      notifications.show({ title: '반품일자를 입력해 주세요', message: '반품일자는 필수입니다.', color: 'orange' });
      return;
    }
    if (header.orgreceptdate && header.receptdate < header.orgreceptdate) {
      notifications.show({ title: '반품일자 확인', message: `반품일자는 ${config.orgDate}(${header.orgreceptdate})보다 앞설 수 없습니다.`, color: 'orange' });
      return;
    }
    const bad = computed.find((row) => row.error);
    if (bad) {
      notifications.show({ title: `${bad.line.lineno}행 ${bad.line.itemname || ''}`, message: bad.error, color: 'orange' });
      return;
    }
    setSaving(true);
    try {
      const payload = {
        receptdate: header.receptdate, orgreceiptno: header.orgreceiptno, manager: header.manager.trim(), description: header.description.trim(),
        items: lines.map((line) => ({ orglineno: line.lineno, qty: line.input_qty, weight: line.input_weight, description: (line.input_description || '').trim() })),
        request_key: requestKey.take(),
      };
      const { data } = await axios.post(`${config.api}/receipts`, payload, authConfig());
      requestKey.reset();
      if (isApprovalPending(data)) {
        notifyApprovalPending(data);
        resetEditor();
        void loadList(page, filters, pageSize);
        return;
      }
      notifications.show({ title: `${config.title} 저장 완료`, message: `${data.receiptno} ${config.title}을 저장했습니다 (공급가 ${formatAmount(data.supply_amount)}원).`, color: 'teal' });
      setLines([]);
      focusRef.current = data.receiptno;
      setFilters((current) => ({ ...current }));
      void openReturnAfterSave(data.receiptno);
    } catch (error) {
      notifications.show({ title: `${config.title} 저장 실패`, message: apiErrorMessage(error, '반품을 저장하지 못했습니다.'), color: 'red', autoClose: 8000 });
    } finally {
      setSaving(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, header, lines, computed, config, requestKey, resetEditor, loadList, page, filters, pageSize]);

  // 저장 직후에는 입력 중인 내용이 없으므로 확인 없이 연다
  const openReturnAfterSave = async (receiptno) => {
    setDetailLoading(true);
    try {
      const { data } = await axios.get(`${config.api}/receipts/${encodeURIComponent(receiptno)}`, authConfig());
      const receipt = data.receipt;
      setSaved(receipt);
      setMode('saved');
      setHeader({ receptdate: dateText(receipt.receptdate), orgreceiptno: receipt.orgreceiptno, orgreceptdate: dateText(receipt.orgreceptdate),
        customcode: receipt.customcode, customname: receipt.customname, manager: receipt.manager || '', description: receipt.description || '' });
    } catch { /* 목록에서 다시 열면 된다 */ } finally {
      setDetailLoading(false);
    }
  };

  const requestDelete = useCallback(() => {
    if (mode === 'new') {
      if (!checked.length) {
        notifications.show({ title: '삭제할 줄을 선택해 주세요', message: '새 반품에서는 체크한 줄을 뺍니다. 저장된 반품은 목록에서 열어 삭제합니다.', color: 'orange' });
        return;
      }
      setLines((current) => current.filter((line) => !checked.includes(line.lineno)));
      setChecked([]);
      return;
    }
    setDeleteBlocked(saved?.edit_lock || '');
    setDeleteOpen(true);
  }, [mode, checked, saved]);

  const confirmDelete = useCallback(async () => {
    if (!saved) return;
    setSaving(true);
    try {
      const { data } = await axios.delete(`${config.api}/receipts/${encodeURIComponent(saved.receiptno)}`, authConfig());
      setDeleteOpen(false);
      if (isApprovalPending(data)) {
        notifyApprovalPending(data);
        void openReturnAfterSave(saved.receiptno);
        return;
      }
      notifications.show({ title: `${config.title} 삭제 완료`, message: `${saved.receiptno} 전표를 삭제했습니다. 재고가 반품 전으로 돌아갔습니다.`, color: 'teal' });
      resetEditor();
      void loadList(page, filters, pageSize);
    } catch (error) {
      setDeleteBlocked(apiErrorMessage(error, '삭제하지 못했습니다.'));
    } finally {
      setSaving(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [saved, config, resetEditor, loadList, page, filters, pageSize]);

  // ── 리본 ────────────────────────────────────────────────────────
  // 엑셀: 열려 있는 저장된 반품 전표를 줄마다 한 행으로 (매입등록 · 매출등록 엑셀과 같은 틀, 맨 끝 등록 · 수정 정보)
  const exportDocument = useCallback(async () => {
    const items = mode === 'saved' ? (saved?.items || []) : [];
    if (!saved?.receiptno || !items.length) {
      notifications.show({ title: `다운로드할 ${config.title} 전표 없음`, message: `먼저 저장된 ${config.title} 전표를 선택해 주세요.`, color: 'orange' });
      return;
    }
    setExporting(true);
    try {
      const XLSX = await loadXLSXOrNotify();
      if (!XLSX) return;
      const fields = [
        ['No.', (_, index) => index + 1],
        ['반품번호', () => saved.receiptno || ''],
        ['반품일자', () => dateText(saved.receptdate)],
        [config.party, () => saved.customname || ''],
        ['담당자', () => saved.manager || ''],
        ['원전표번호', () => saved.orgreceiptno || ''],
        [config.orgDate, () => dateText(saved.orgreceptdate)],
        ['원순번', (item) => excelNumber(item.orglineno)],
        ['품명', (item) => item.itemname || ''],
        ['제품명', (item) => item.productname || ''],
        ['강종', (item) => item.materialname || ''],
        ['표면', (item) => item.surfacename || ''],
        ['두께', (item) => (Number(item.thickness) > 0 ? excelNumber(item.thickness) : '')],
        ['폭', (item) => (Number(item.width) > 0 ? excelNumber(item.width) : '')],
        ['길이', (item) => (Number(item.length) > 0 ? excelNumber(item.length) : '')],
        ['반품 수량', (item) => excelNumber(item.qty)],
        ['수량단위', (item) => item.qtyunit_name || item.qtyunit || ''],
        ['반품 중량', (item) => excelNumber(item.weight)],
        ['단가', (item) => excelNumber(item.unitprice)],
        ['공급가', (item) => excelNumber(item.supplyamt)],
        ['부가세', (item) => excelNumber(item.vat)],
        ['합계금액', (item) => excelNumber(item.unitamt)],
        ['반품원가', (item) => excelNumber(item.costamt)],
        ['창고', (item) => item.warehousecodename || ''],
        ['단가기준', (item) => item.unit || ''],
        ['비고', (item) => item.description || ''],
        ['등록일자', () => excelDateTimeText(saved.created_at)],
        ['등록자', () => saved.created_by || ''],
        ['수정일자', () => excelDateTimeText(saved.updated_at)],
        ['수정자', () => saved.updated_by || ''],
      ];
      const workbook = XLSX.utils.book_new();
      const worksheet = XLSX.utils.aoa_to_sheet([
        fields.map(([label]) => label),
        ...items.map((item, index) => fields.map(([, getValue]) => getValue(item, index))),
      ]);
      applyExcelHeaderStyle(worksheet, fields.length);
      worksheet['!cols'] = fields.map(([label]) => ({ wch: Math.min(28, Math.max(14, String(label).length + 4)) }));
      worksheet['!autofilter'] = { ref: XLSX.utils.encode_range({ s: { r: 0, c: 0 }, e: { r: items.length, c: fields.length - 1 } }) };
      XLSX.utils.book_append_sheet(workbook, worksheet, `${config.title}내역`);
      XLSX.writeFile(workbook, `${config.title}_${safeFilePart(saved.customname || saved.customcode)}_${safeFilePart(dateText(saved.receptdate))}_${safeFilePart(saved.receiptno)}.xlsx`);
    } finally { setExporting(false); }
  }, [mode, saved, config]);

  const actionsRef = useRef({});
  actionsRef.current = { runSearch, startNew, save, requestDelete, exportDocument };
  const invoke = useCallback((name) => actionsRef.current[name]?.(), []);
  useEffect(() => {
    if (!registerPageRibbon) return undefined;
    registerPageRibbon(
      <Group className={classes.commandRibbon} justify="flex-start" wrap="nowrap" gap={2}>
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconSearch size={15} />} onClick={() => invoke('runSearch')} loading={loading}>조회</Button>
        <span className={classes.ribbonSeparator} />
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconPlus size={15} />} onClick={() => invoke('startNew')} disabled={saving}>추가</Button>
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconCopy size={15} />} disabled>복사</Button>
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconDeviceFloppy size={15} />} onClick={() => invoke('save')} loading={saving} disabled={saving || (mode === 'new' ? !lines.length : !managerChanged || Boolean(saved?.edit_lock))}>저장</Button>
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconTrash size={15} />} onClick={() => invoke('requestDelete')} disabled={saving || (mode === 'new' ? !checked.length : !saved)}>삭제</Button>
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconFileSpreadsheet size={15} />} onClick={() => invoke('exportDocument')} loading={exporting} disabled={mode !== 'saved' || !(saved?.items || []).length || detailLoading}>엑셀</Button>
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconPrinter size={15} />} disabled>인쇄</Button>
      </Group>,
    );
    return () => registerPageRibbon(null);
  }, [registerPageRibbon, invoke, loading, saving, exporting, detailLoading, mode, lines.length, checked.length, saved, managerChanged]);

  // ── 화면 ────────────────────────────────────────────────────────
  const isNew = mode === 'new';
  const lockText = !isNew ? (saved?.edit_lock || '') : '';
  const allChecked = isNew && lines.length > 0 && checked.length === lines.length;

  const won = (value) => `${formatAmount(value)}원`;
  // 상세 소계 줄: '소계'는 선택 · No. 두 칸만 합쳐 가운데, 나머지는 열마다 한 칸. values = { 열 번호: 표시값 }
  const subtotalCells = (count, values) => [
    <td key="label" colSpan={2} className={own.subtotalLabel}>소계</td>,
    ...Array.from({ length: count - 2 }, (_, offset) => offset + 2).map((index) => (
      <td key={index} className={index in values ? own.num : undefined}>{values[index] ?? ''}</td>
    )),
  ];

  // 목록 소계 (이 쪽에 보이는 전표 합계 · 매출등록 목록과 같은 줄)
  const listTotals = receipts.reduce((sum, row) => ({
    total_qty: sum.total_qty + Number(row.total_qty || 0), total_weight: sum.total_weight + Number(row.total_weight || 0),
    supply_amount: sum.supply_amount + Number(row.supply_amount || 0), vat_amount: sum.vat_amount + Number(row.vat_amount || 0),
    total_amount: sum.total_amount + Number(row.total_amount || 0),
  }), { total_qty: 0, total_weight: 0, supply_amount: 0, vat_amount: 0, total_amount: 0 });
  // 목록 소계 수량: 수량단위별로 '10EA, 2B/D' (매입 기본 · 상세 소계와 같은 표기)
  const listQtyByUnit = new Map();
  receipts.forEach((row) => Object.entries(row.qty_by_unit || {}).forEach(([unit, qty]) => listQtyByUnit.set(unit, (listQtyByUnit.get(unit) || 0) + Number(qty || 0))));
  const listQtyText = [...listQtyByUnit.entries()].map(([unit, qty]) => `${formatNumber(qty)}${unit}`).join(', ');

  const listPanel = (
    <Paper className={`${sharedClasses.panel} ${classes.topReceiptPanel}`} withBorder data-resize-scope>
      <Group className={classes.topReceiptToolbar} justify="space-between" wrap="nowrap">
        <Group gap={8}><Text className={classes.sectionTitle} fw={700}>{config.listTitle}</Text><Badge color="gray" variant="light">{total.toLocaleString()}건</Badge></Group>
      </Group>
      <Box ref={listTableRef} className={classes.topReceiptTable}>
        <Table className={classes.receiptFinderTable} stickyHeader highlightOnHover withTableBorder withColumnBorders data-resize-table="list"
          style={{ width: '100%', minWidth: listResize.tableWidth, tableLayout: 'fixed' }}>
          <colgroup>{listResize.cols}</colgroup>
          <Table.Thead><Table.Tr>{LIST_COLUMNS.map(([key, label], index) => <Table.Th key={key} className={own.resizableTh}>{label}{listResize.handle(index)}</Table.Th>)}</Table.Tr></Table.Thead>
          <Table.Tbody>
            {receipts.map((row) => (
              <Table.Tr key={row.receiptno} className={`${classes.receiptFinderRow} ${saved?.receiptno === row.receiptno ? classes.receiptFinderRowActive : ''}`}
                onClick={() => { void openReturn(row.receiptno); }}>
                <Table.Td>{dateText(row.receptdate)}</Table.Td>
                <Table.Td title={row.receiptno}>{row.receiptno}</Table.Td>
                <Table.Td title={row.customname || ''}>{row.customname}</Table.Td>
                <Table.Td title={row.orgreceiptno}>{row.orgreceiptno}</Table.Td>
                <Table.Td title={row.first_item || ''}>{row.first_item}{row.line_count > 1 ? ` 외 ${row.line_count - 1}건` : ''}</Table.Td>
                <Table.Td ta="right">{formatNumber(row.total_qty)}</Table.Td>
                <Table.Td ta="right">{formatNumber(row.total_weight)}</Table.Td>
                <Table.Td ta="right">{formatAmount(row.supply_amount)}</Table.Td>
                <Table.Td ta="right">{formatAmount(row.vat_amount)}</Table.Td>
                <Table.Td ta="right" className={classes.receiptFinderAmount}>{formatAmount(row.total_amount)}</Table.Td>
                <Table.Td>{dateTimeText(row.created_at)}</Table.Td>
                <Table.Td title={row.created_by || ''}>{row.created_by}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
        {!receipts.length && <Box className={classes.topReceiptEmptyMessage}>{loading ? '조회 중입니다.' : `조회된 ${config.title} 전표가 없습니다.`}</Box>}
      </Box>
      <Box className={classes.topReceiptBottom}>
        {!!receipts.length && <Box ref={subtotalRef} className={classes.topReceiptSubtotalViewport}>
          <Table className={`${classes.receiptFinderTable} ${classes.receiptSubtotalTable}`} withTableBorder withColumnBorders data-resize-table="list"
            style={{ width: '100%', minWidth: listResize.tableWidth, tableLayout: 'fixed' }}>
            <colgroup>{listResize.cols}</colgroup>
            <Table.Tbody><Table.Tr>
            {LIST_COLUMNS.map(([key], index) => {
              const numeric = key in listTotals;
              return <Table.Td key={key} className={`${classes.topReceiptSubtotalCell} ${own.listSubtotalCell} ${numeric ? classes.topReceiptSubtotalNumber : ''} ${index === 0 ? own.subtotalLabel : ''}`}>
                {index === 0 ? '소계' : numeric ? (key === 'total_qty' ? (listQtyText || formatNumber(listTotals[key])) : key === 'total_weight' ? `${formatNumber(listTotals[key])}KG` : `${formatAmount(listTotals[key])}원`) : ''}
              </Table.Td>;
            })}
          </Table.Tr></Table.Tbody>
          </Table>
        </Box>}
        <Box className={classes.topReceiptHorizontalScroll} aria-label={`${config.listTitle} 가로 스크롤`}
          onScroll={(event) => {
            const left = event.currentTarget.scrollLeft;
            for (const element of [listTableRef.current, subtotalRef.current]) { if (element) element.scrollLeft = left; }
          }}>
          <Box className={classes.topReceiptHorizontalContent} style={{ width: `max(100%, ${listResize.tableWidth}px)` }} />
        </Box>
      </Box>
      <Group className={classes.topReceiptPagination} justify="space-between">
        <Group className={classes.topReceiptPageSize} gap="xs">
          <Select aria-label="페이지당 표시 건수" data={PAGE_SIZE_OPTIONS} value={String(pageSize)} w={100} size="xs"
            onChange={(value) => { if (value) { setPageSize(Number(value)); setPage(1); } }} />
        </Group>
        <Pagination size="sm" total={Math.max(1, Math.ceil(total / pageSize))} value={page} onChange={setPage} withEdges color="red" disabled={loading || !total} />
      </Group>
    </Paper>
  );

  // 저장된 반품의 담당자 수정 (금액 · 재고와 무관). 월마감 · 삭제 승인 대기 중이면 막는다
  const managerEditable = mode === 'saved' && !lockText;
  const saveManager = async () => {
    const receiptno = saved?.receiptno;
    const next = (header.manager || '').trim();
    if (!managerEditable || !receiptno || next === (saved?.manager || '').trim()) return;
    setSaving(true);
    try {
      await axios.patch(`${config.api}/receipts/${encodeURIComponent(receiptno)}/manager`, { manager: next }, authConfig());
      setSaved((current) => (current?.receiptno === receiptno ? { ...current, manager: next } : current));
      setHeader((current) => ({ ...current, manager: next }));
      setReceipts((current) => current.map((row) => (row.receiptno === receiptno ? { ...row, manager: next } : row)));
      notifications.show({ title: '담당자 변경 완료', message: `${receiptno} 담당자를 바꿨습니다 (${next || '없음'}).`, color: 'teal' });
    } catch (error) {
      setHeader((current) => ({ ...current, manager: saved?.manager || '' }));
      notifications.show({ title: '담당자를 바꾸지 못했습니다', message: apiErrorMessage(error, '잠시 후 다시 시도해 주세요.'), color: 'red' });
    } finally {
      setSaving(false);
    }
  };
  saveManagerRef.current = saveManager;

  const headerFields = (
    <Box className={classes.sharedReceiptFields} style={{ gridTemplateColumns: '130px minmax(110px, 150px) 100px minmax(90px, 140px)' }}>
      <Box className={classes.sharedReceiptField}>
        <Text size="xs" fw={700} mb={4}>반품일자 <span className={codeClasses.required}>*</span></Text>
        <ErpDateInput type="date" aria-label="반품일자" value={header.receptdate || ''} disabled={!isNew || saving}
          onChange={(event) => { const { value } = event.currentTarget; setHeader((current) => ({ ...current, receptdate: value })); }} />
      </Box>
      <Box className={classes.sharedReceiptField}>
        <Text size="xs" fw={700} mb={4}>{config.party}</Text>
        <TextInput aria-label={config.party} value={header.customname} readOnly disabled title={header.customname || undefined} />
      </Box>
      <Box className={classes.sharedReceiptField}>
        <Text size="xs" fw={700} mb={4}>{config.orgDate}</Text>
        <TextInput aria-label={config.orgDate} value={header.orgreceptdate} readOnly disabled />
      </Box>
      <Box className={classes.sharedReceiptField}>
        <Text size="xs" fw={700} mb={4}>담당자</Text>
        {/* 저장한 뒤에도 담당자만 고칠 수 있다 → [저장]으로 반영 (매입등록과 같은 방식) */}
        <TextInput aria-label="담당자" value={header.manager} maxLength={100}
          disabled={saving || (!isNew && !managerEditable)}
          onChange={(event) => { const { value } = event.currentTarget; setHeader((current) => ({ ...current, manager: value })); }} />
      </Box>
    </Box>
  );

  const newTable = (
    <table className={own.linesTable} data-resize-table="new" style={{ width: '100%', minWidth: newResize.tableWidth, height: lines.length ? '100%' : undefined }}>
      <colgroup>{newResize.cols}</colgroup>
      <thead>
        <tr>
          <th rowSpan={2} className={own.center}><input type="checkbox" className={own.checkbox} aria-label="전체 선택" checked={allChecked} disabled={!lines.length}
            onChange={(event) => setChecked(event.currentTarget.checked ? lines.map((line) => line.lineno) : [])} /></th>
          {['No.', '품명', '강종', '표면', '두께', '폭', '길이'].map((label, offset) => <th key={label} rowSpan={2}>{label}{newResize.handle(1 + offset)}</th>)}
          <th colSpan={2} className={own.group}>{config.orgQty}</th>
          <th colSpan={2} className={own.group}>반품 가능</th>
          <th colSpan={2} className={own.group}>반품할 양 *</th>
          {['단가', '공급가(예상)', '부가세', '합계', '창고', '단가기준', ...(showOrgCols ? ['원전표번호', '원순번'] : []), '비고']
            .map((label, offset) => <th key={label} rowSpan={2}>{label}{newResize.handle(14 + offset)}</th>)}
        </tr>
        <tr>{['수량', '중량', '수량', '중량', '수량', '중량'].map((label, offset) => <th key={offset}>{label}{newResize.handle(8 + offset)}</th>)}</tr>
      </thead>
      <tbody>
        {computed.map(({ line, error, supply, vat }, index) => {
          const { qty: maxQty, weight: maxWeight } = returnableOf(line);
          return (
            <tr key={line.lineno} className={checked.includes(line.lineno) ? own.selected : ''} title={error || undefined}>
              <td className={own.center}><input type="checkbox" className={own.checkbox} aria-label={`${line.lineno}행 선택`} checked={checked.includes(line.lineno)}
                onChange={(event) => { const on = event.currentTarget.checked; setChecked((current) => (on ? [...current, line.lineno] : current.filter((no) => no !== line.lineno))); }} /></td>
              <td className={own.center}>{index + 1}</td>
              <td title={line.itemname}>{line.itemname}{line.productname ? <span className={own.muted}> · {line.productname}</span> : null}</td>
              <td>{line.materialname}</td><td>{line.surfacename}</td>
              <td className={own.num}>{specCell(line.thickness)}</td><td className={own.num}>{specCell(line.width)}</td><td className={own.num}>{specCell(line.length)}</td>
              <td className={own.num}>{formatNumber(line.qty)}</td><td className={own.num}>{formatNumber(line.weight)}</td>
              <td className={own.num}>{formatNumber(maxQty)}</td><td className={own.num}>{formatNumber(maxWeight)}</td>
              <td className={own.inputCol}><input className={`${own.cellInput} ${error ? own.invalid : ''}`} inputMode="decimal" aria-label={`${line.lineno}행 반품 수량`}
                value={line.input_qty} disabled={saving} onChange={(event) => changeLine(line.lineno, 'input_qty', event.currentTarget.value)} /></td>
              <td className={own.inputCol}><input className={`${own.cellInput} ${error ? own.invalid : ''}`} inputMode="decimal" aria-label={`${line.lineno}행 반품 중량`}
                value={line.input_weight} disabled={saving} onChange={(event) => changeLine(line.lineno, 'input_weight', event.currentTarget.value)} /></td>
              <td className={own.num}>{formatAmount(line.unitprice)}</td>
              <td className={own.num}>{error ? '' : formatAmount(supply)}</td>
              <td className={own.num}>{error ? '' : formatAmount(vat)}</td>
              <td className={own.num}>{error ? '' : formatAmount(supply + vat)}</td>
              <td title={line.warehousecodename}>{line.warehousecodename}</td>
              <td>{line.unit_name || line.unit}</td>
              {showOrgCols && <><td title={header.orgreceiptno}>{header.orgreceiptno}</td><td className={own.center}>{line.lineno}</td></>}
              <td className={own.inputCol}><input className={`${own.cellInput} ${own.text}`} aria-label={`${line.lineno}행 비고`} maxLength={500}
                value={line.input_description} disabled={saving} onChange={(event) => changeLine(line.lineno, 'input_description', event.currentTarget.value)} /></td>
            </tr>
          );
        })}
        {lines.length > 0 && <tr className={own.fillRow} aria-hidden="true"><td colSpan={21 + orgColCount} /></tr>}
      </tbody>
      {lines.length > 0 && <tfoot><tr>{subtotalCells(21 + orgColCount, {
        12: totals.qtyText || formatNumber(totals.qty), 13: `${formatNumber(totals.weight)}KG`,
        15: won(totals.supply), 16: won(totals.vat), 17: won(totals.supply + totals.vat),
      })}</tr></tfoot>}
    </table>
  );

  const savedTable = (
    <table className={own.linesTable} data-resize-table="saved" style={{ width: '100%', minWidth: savedResize.tableWidth, height: (saved?.items || []).length ? '100%' : undefined }}>
      <colgroup>{savedResize.cols}</colgroup>
      <thead><tr>
        <th className={own.center}><input type="checkbox" className={own.checkbox} aria-label="전체 선택" disabled /></th>
        {['No.', '품명', '강종', '표면', '두께', '폭', '길이', '반품 수량', '반품 중량', '단가', '공급가', '부가세', '합계금액'].map((label, offset) => <th key={label}>{label}{savedResize.handle(1 + offset)}</th>)}
        <th title={kind === 'inbound' ? '반품으로 재고에서 차감된 원가 (매입 기타비용 배부액 포함)' : '반품으로 원래 재고에 되돌아온 원가 (매출 때 빠진 원가 기준)'}>반품원가{savedResize.handle(14)}</th>
        {['창고', '단가기준', ...(showOrgCols ? ['원전표번호', '원순번'] : []), '비고'].map((label, offset) => <th key={label}>{label}{savedResize.handle(15 + offset)}</th>)}
      </tr></thead>
      <tbody>
        {(saved?.items || []).map((item) => (
          <tr key={item.lineno} className={own.savedRow}>
            <td className={own.center}><input type="checkbox" className={own.checkbox} aria-label={`${item.lineno}행 선택`} disabled /></td><td className={own.center}>{item.lineno}</td>
            <td title={item.itemname}>{item.itemname}{item.productname ? <span className={own.muted}> · {item.productname}</span> : null}</td>
            <td>{item.materialname}</td><td>{item.surfacename}</td>
            <td className={own.num}>{specCell(item.thickness)}</td><td className={own.num}>{specCell(item.width)}</td><td className={own.num}>{specCell(item.length)}</td>
            <td className={own.num}>{formatNumber(item.qty)}</td><td className={own.num}>{formatNumber(item.weight)}</td>
            <td className={own.num}>{formatAmount(item.unitprice)}</td><td className={own.num}>{formatAmount(item.supplyamt)}</td>
            <td className={own.num}>{formatAmount(item.vat)}</td><td className={own.num}>{formatAmount(item.unitamt)}</td>
            <td className={own.num} title={Number(item.expamt) ? `그중 매입 부대비 ${formatAmount(item.expamt)}원` : undefined}>{formatAmount(item.costamt)}</td>
            <td title={item.warehousecodename}>{item.warehousecodename}</td><td>{item.unit}</td>
            {showOrgCols && <><td title={saved?.orgreceiptno}>{saved?.orgreceiptno}</td><td className={own.center}>{item.orglineno}</td></>}
            <td title={item.description || ''}>{item.description}</td>
          </tr>
        ))}
        {(saved?.items || []).length > 0 && <tr className={own.fillRow} aria-hidden="true"><td colSpan={18 + orgColCount} /></tr>}
      </tbody>
      {(saved?.items || []).length > 0 && <tfoot><tr>{subtotalCells(18 + orgColCount, {
        8: totals.qtyText || formatNumber(totals.qty), 9: `${formatNumber(totals.weight)}KG`,
        11: won(totals.supply), 12: won(totals.vat), 13: won(totals.supply + totals.vat), 14: won(totals.cost),
      })}</tr></tfoot>}
    </table>
  );

  const editorPanel = (
    <Box className={classes.workspace}>
      <Paper className={`${sharedClasses.panel} ${codeClasses.codePanel} ${classes.editorPanel}`} withBorder>
        <Group className={codeClasses.codeHeader} justify="space-between" align="center" wrap="wrap" gap="sm">
          <Group gap={9} align="center">
            <Text className={classes.sectionTitle} fw={700}>{config.detailTitle}</Text>
            {/* 매입등록처럼: 몇 행 → 전표번호 */}
            <Badge color="gray" variant="light">{(isNew ? lines.length : (saved?.items || []).length).toLocaleString()}행</Badge>
            {isNew ? <Badge color="gray" variant="light">신규</Badge> : <Badge color="gray" variant="light">{saved?.receiptno}</Badge>}
          </Group>
          {isNew
            ? <span className={own.statusText}>{config.effect}</span>
            : <Badge color={lockText ? 'orange' : 'gray'} variant="light"
              title={lockText || '저장된 반품은 담당자만 고칠 수 있습니다. 수량 · 금액을 잘못 넣었으면 삭제한 뒤 다시 등록해 주세요.'}>
              {lockText ? (saved?.edit_lock_label || '삭제 불가') : '저장됨 · 담당자 수정 가능'}
            </Badge>}
        </Group>
        {headerFields}
        <Box className={own.linesWrap}>
          {detailLoading ? <Box className={classes.receiptLoading}><Loader size="sm" color="red" /></Box>
            : isNew ? (lines.length ? newTable : <Box className={own.emptyLines}>{config.newHint}<br />{kind === 'inbound' ? '매입전표를 고르면' : '매출전표를 고르면'} 줄마다 반품 가능한 양이 채워지고, 반품할 수량 · 중량만 고치면 됩니다.</Box>)
              : savedTable}
        </Box>
        <Box className={own.linesFooter}>
          {isNew && firstError
            ? <span className={own.statusLock}>{`${firstError.line.lineno}행 ${firstError.line.itemname || ''}: ${firstError.error}`}</span>
            : <span className={own.hint} title={isNew ? '공급가 · 부가세 = 원 줄 금액 × 반품 비율 (마지막 반품은 남은 금액 전부). 저장할 때 같은 규칙으로 금액이 확정됩니다.' : undefined}>{isNew ? '금액은 미리보기 · 저장할 때 확정됩니다' : ''}</span>}
          <span>수량 <strong>{totals.qtyText || formatNumber(totals.qty)}</strong> · 중량 <strong>{formatNumber(totals.weight)}KG</strong> · 공급가 <strong>{formatAmount(totals.supply)}원</strong> · 부가세 <strong>{formatAmount(totals.vat)}원</strong> · 합계 <strong>{formatAmount(totals.supply + totals.vat)}원</strong></span>
        </Box>
      </Paper>
    </Box>
  );

  const filterSidebar = (
    <Paper component="aside" className={`${classes.receiptFilterSidebar} ${outboundClasses.outboundFilterSidebar}`} withBorder>
      <Group className={classes.receiptFilterHeader} justify="space-between" align="center">
        <Text fw={700}>조회조건</Text>
        <ActionIcon variant="subtle" color="gray" aria-label="조회조건 닫기" onClick={() => setFilterOpen(false)}><IconX size={16} /></ActionIcon>
      </Group>
      <Stack gap="sm" className={classes.receiptFilterFields}>
        <Box>
          <Text size="xs" fw={700} mb={5}>반품기간</Text>
          <Stack gap={6}>
            <ErpDateInput type="date" aria-label="반품기간 시작일" value={filterInputs.date_from}
              onChange={(event) => { const { value } = event.currentTarget; setFilterInputs((current) => ({ ...current, date_from: value })); }} />
            <ErpDateInput type="date" aria-label="반품기간 종료일" value={filterInputs.date_to}
              onChange={(event) => { const { value } = event.currentTarget; setFilterInputs((current) => ({ ...current, date_to: value })); }} />
          </Stack>
        </Box>
        {[['customer', config.party, `${config.party}코드 또는 ${config.party}명`], ['warehouse', '창고', '창고코드 또는 창고명'],
          ['receiptno', '반품전표번호', '전표번호'], ['orgreceiptno', '원전표번호', `${config.menu}전표번호`]].map(([key, label, placeholder]) => (
          <TextInput key={key} label={label} placeholder={placeholder} value={filterInputs[key]}
            onChange={(event) => { const { value } = event.currentTarget; setFilterInputs((current) => ({ ...current, [key]: value })); }}
            onKeyDown={(event) => { if (event.key === 'Enter') runSearch(); }} />
        ))}
      </Stack>
      <Box className={outboundClasses.outboundStockLookup}>
        <Text fw={700} size="sm">{config.loadLabel}</Text>
        <Text size="xs" c="dimmed">{config.lookupHint}</Text>
        <Button fullWidth color="red" leftSection={<IconFileImport size={15} />} onClick={openPicker} disabled={saving}>
          {config.loadLabel}
        </Button>
      </Box>
    </Paper>
  );

  return (
    <Box className={`${sharedClasses.pageShell} ${classes.page} ${simpleTheme.simple}`}>
      <Box component="nav" aria-label="현재 위치" className={classes.pageBreadcrumb}>
        <Group className={classes.breadcrumbTrail} gap={7}>
          <Text component="span" className={classes.breadcrumbParent}>{config.menu}</Text>
          <Text component="span" className={classes.breadcrumbChevron}>›</Text>
          <Text component="span" className={classes.breadcrumbCurrent}>{config.title}</Text>
        </Group>
        {!filterOpen && <Button className={classes.receiptFilterToggle} variant="subtle" size="xs" leftSection={<IconFilter size={15} />} onClick={() => setFilterOpen(true)}>조회조건</Button>}
      </Box>
      <Box className={`${classes.inboundWorkspace} ${!filterOpen ? classes.inboundWorkspaceExpanded : ''}`}>
        <Box className={classes.inboundPrimaryColumn}>
          {listPanel}
          {editorPanel}
        </Box>
        {filterOpen && filterSidebar}
      </Box>

      <ReturnOriginalPicker opened={pickerOpen} config={config} onClose={() => setPickerOpen(false)} onApply={applyOriginal} />
      <ConfirmDeleteModal opened={deleteOpen} onClose={() => { setDeleteOpen(false); setDeleteBlocked(''); }} onConfirm={confirmDelete} loading={saving}
        blocked={deleteBlocked} title={`${config.title} 전표를 삭제할까요?`} target={saved?.receiptno}
        message={config.kind === 'inbound' ? '반품한 재고가 원래 매입 재고로 돌아오고 미지급금이 다시 늘어나며' : '되돌렸던 재고가 다시 빠지고 미수금이 다시 늘어나며'}
        note="삭제한 반품은 복구할 수 없습니다." />
      <UnsavedConfirmModal opened={Boolean(discardAsk)} onClose={() => answerDiscard(false)} onConfirm={() => answerDiscard(true)} />
    </Box>
  );
}
