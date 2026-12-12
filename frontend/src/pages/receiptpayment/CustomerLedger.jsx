import { memo, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react';
import axios from 'axios';
import { useLocation } from 'react-router-dom';
import { loadXLSXOrNotify } from '../../utils/excelSafe';
import { ActionIcon, Badge, Box, Button, Checkbox, Group, Loader, Paper, Stack, Text, TextInput } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconCopy, IconDeviceFloppy, IconFileSpreadsheet, IconFilter, IconPlus, IconSearch, IconTrash, IconX, IconPrinter } from '@tabler/icons-react';
import ErpDateInput from '../../components/common/ErpDateInput';
import usePageReactivated from '../../components/common/usePageReactivated';
import { ColumnResizeHandle, useResizableColumns } from '../../components/common/PickerModal';
import { PageRibbonContext } from '../../components/layout/MainLayout';
import searchClasses from '../../styles/pages/InboundSearch.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/CustomerLedger.module.css';
import { applyExcelHeaderStyle } from '../../utils/excelHeaderStyle';
import { apiErrorMessage } from '../../utils/apiError';
import { kstDate } from '../../utils/dateFormat';
import useProgressiveCount from '../../utils/useProgressiveCount';

// 거래처원장: 위 = 거래처별 잔액(미수금 / 미지급금), 아래 = 고른 거래처의 원장(이월 → 전표별 잔액 누계).
// 원장 계산 규칙은 backend/services/receiptpayment/CustomerLedger.py 설명 참고.

const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const toNumber = (value) => {
  const number = Number(value);
  return Number.isFinite(number) ? number : 0;
};
const won = (value) => Math.round(toNumber(value)).toLocaleString('ko-KR');
const blankZero = (value) => (Math.round(toNumber(value)) === 0 ? '' : won(value));
const dateText = (value) => (value ? String(value).slice(0, 10) : '');
const localDate = (date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
// 기본 조회기간: 당월 1일 ~ 당월 말일 (매입등록 조회조건과 같음)
const makeDefaultFilters = () => {
  const today = kstDate();
  return {
    date_from: localDate(new Date(today.getFullYear(), today.getMonth(), 1)),
    date_to: localDate(new Date(today.getFullYear(), today.getMonth() + 1, 0)),
    keyword: '', balance_only: false, with_vat: true,   // 12/12: 잔액은 합계금액(부가세 포함) 기준, 매출 · 매입은 공급가 · 부가세를 나눠 보여 준다
  };
};
const errorMessage = (error, fallback) => apiErrorMessage(error, fallback);

const BALANCE_COLUMNS = [
  { key: 'customcode', label: '거래처코드', width: 105 },
  { key: 'customname', label: '거래처명', width: 170 },
  { key: 'recv_open', label: '기초', width: 105, group: 'recv' },
  { key: 'sales_supply', label: '공급가', width: 105, group: 'recv' },
  { key: 'sales_vat', label: '부가세', width: 105, group: 'recv' },
  { key: 'receipt', label: '수금', width: 115, group: 'recv' },
  { key: 'recv_close', label: '기말 미수금', width: 115, group: 'recv', balance: true },
  { key: 'pay_open', label: '기초', width: 105, group: 'pay' },
  { key: 'purchase_supply', label: '공급가', width: 105, group: 'pay' },
  { key: 'purchase_vat', label: '부가세', width: 105, group: 'pay' },
  { key: 'payment', label: '지급', width: 115, group: 'pay' },
  { key: 'pay_close', label: '기말 미지급금', width: 120, group: 'pay', balance: true },
];
// 머리글: [기초] [매출: 공급가 · 부가세] [수금] [기말] — 미지급금도 같은 모양 (수금 · 지급은 나누지 않음, 12/12)
const BALANCE_GROUPS = [['recv_open'], ['매출', 'sales'], ['receipt'], ['recv_close'], ['pay_open'], ['매입', 'purchase'], ['payment'], ['pay_close']];
const LEDGER_COLUMNS = [
  { key: 'entrydate', label: '일자', width: 96 },
  { key: 'kindname', label: '구분', width: 62 },
  { key: 'docno', label: '전표번호', width: 150 },
  { key: 'summary', label: '적요', width: 240 },
  { key: 'sales_supply', label: '공급가', width: 105, group: 'recv' },
  { key: 'sales_vat', label: '부가세', width: 105, group: 'recv' },
  { key: 'receipt', label: '수금', width: 115, group: 'recv' },
  { key: 'recv_balance', label: '미수잔액', width: 115, group: 'recv', balance: true },
  { key: 'purchase_supply', label: '공급가', width: 105, group: 'pay' },
  { key: 'purchase_vat', label: '부가세', width: 105, group: 'pay' },
  { key: 'payment', label: '지급', width: 115, group: 'pay' },
  { key: 'pay_balance', label: '미지급잔액', width: 115, group: 'pay', balance: true },
  { key: 'einvoice', label: '전자', width: 50 },
  { key: 'description', label: '비고', width: 150 },
];
// 12/12 매출 · 매입만 공급가 · 부가세 나눠 보기 (잔액은 그대로 합계금액). 수금 · 지급은 금액 하나 (서버 CustomerLedger.get_ledger)
const SUM_KEYS = ['sales_supply', 'sales_vat', 'receipt', 'purchase_supply', 'purchase_vat', 'payment'];
const MONEY_COLUMNS = LEDGER_COLUMNS.slice(4, 12);
const isSplit = (column) => column.key.endsWith('_supply') || column.key.endsWith('_vat');
// [label, group, 한 칸짜리 열 key] — key 가 있으면 두 줄을 차지하는 한 칸, 없으면 공급가 · 부가세 두 칸
const LEDGER_GROUPS = [['매출', 'recv'], ['수금', 'recv', 'receipt'], ['미수잔액', 'recv', 'recv_balance'], ['매입', 'pay'], ['지급', 'pay', 'payment'], ['미지급잔액', 'pay', 'pay_balance']];
const sumKeys = (rows) => Object.fromEntries(SUM_KEYS.map((key) => [key, rows.reduce((total, row) => total + toNumber(row[key]), 0)]));
// 여러 달을 조회하면 달이 바뀔 때마다 월계(그 달 합계 · 달 말 잔액)와 누계(조회 시작부터 합계) 줄을 넣는다
const withMonthRows = (lines) => {
  const months = new Set(lines.map((line) => dateText(line.entrydate).slice(0, 7)));
  if (months.size < 2) return lines.map((line) => ({ type: 'line', line }));
  const out = [];
  let monthRows = [];
  const all = [];
  const close = () => {
    if (!monthRows.length) return;
    const last = monthRows[monthRows.length - 1];
    const month = dateText(last.entrydate).slice(0, 7);
    out.push({ type: 'month', label: `${month} 월계`, sums: sumKeys(monthRows), recv: last.recv_balance, pay: last.pay_balance });
    out.push({ type: 'cumulative', label: `${month} 누계`, sums: sumKeys(all) });
    monthRows = [];
  };
  lines.forEach((line) => {
    if (monthRows.length && dateText(monthRows[0].entrydate).slice(0, 7) !== dateText(line.entrydate).slice(0, 7)) close();
    monthRows.push(line);
    all.push(line);
    out.push({ type: 'line', line });
  });
  close();
  return out;
};
const groupClass = (column) => (column.group === 'recv' ? classes.recvCol : column.group === 'pay' ? classes.payCol : '');
const moneyCell = (column, value) => {
  const negative = toNumber(value) < 0;
  return { className: [classes.num, groupClass(column), column.balance ? classes.balance : '', negative ? classes.negative : ''].filter(Boolean).join(' '), text: column.balance ? `${won(value)}${column.unit ? '원' : ''}` : blankZero(value) };
};

const BalanceTable = memo(function BalanceTable({ items, totals, selectedKey, onSelect, columns }) {
  // 거래처가 수천 곳이면 앞부분부터 바로 그리고 나머지는 이어서 그린다 (합계 줄은 서버 합계 그대로)
  const renderCount = useProgressiveCount(items);
  return <table className={classes.table} style={{ width: `max(100%, ${columns.tableWidth}px)` }} aria-label="거래처별 잔액">
    <colgroup>{BALANCE_COLUMNS.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: columns.widthOf(column) }} />)}</colgroup>
    <thead>
      <tr>
        <th rowSpan={3}>거래처코드<ColumnResizeHandle column={BALANCE_COLUMNS[0]} columns={columns} /></th>
        <th rowSpan={3}>거래처명<ColumnResizeHandle column={BALANCE_COLUMNS[1]} columns={columns} /></th>
        <th colSpan={5} className={classes.groupRecv}>미수금</th>
        <th colSpan={5} className={classes.groupPay}>미지급금</th>
      </tr>
      <tr>{BALANCE_GROUPS.map(([label, prefix], index) => {
        const group = index < 4 ? 'recv' : 'pay';
        const groupClassName = group === 'recv' ? classes.groupRecv : classes.groupPay;
        if (prefix) return <th key={label} colSpan={2} className={groupClassName}>{label}</th>;
        const column = BALANCE_COLUMNS.find((c) => c.key === label);
        return <th key={label} rowSpan={2} className={groupClassName}>{column.label}<ColumnResizeHandle column={column} columns={columns} /></th>;
      })}</tr>
      <tr>{BALANCE_COLUMNS.filter(isSplit).map((column) => (
        <th key={column.key} className={`${column.group === 'recv' ? classes.groupRecv : classes.groupPay} ${classes.keepLine}`}>
          {column.label}<ColumnResizeHandle column={column} columns={columns} />
        </th>))}</tr>
    </thead>
    <tbody>
      {(renderCount < items.length ? items.slice(0, renderCount) : items).map((item) => <tr key={item.ckey} className={`${classes.clickable} ${item.ckey === selectedKey ? classes.selected : ''}`} onClick={() => onSelect(item.ckey)}
        tabIndex={0} onKeyDown={(event) => { if (event.key === 'Enter') onSelect(item.ckey); }}>
        <td title={item.customcode}>{item.customcode}</td>
        <td title={item.customname}>{item.customname}</td>
        {BALANCE_COLUMNS.slice(2).map((column) => { const cell = moneyCell(column, item[column.key]); return <td key={column.key} className={cell.className}>{cell.text}</td>; })}
      </tr>)}
      {!items.length && <tr><td colSpan={BALANCE_COLUMNS.length}><div className={classes.empty}><strong>조회된 거래처가 없습니다</strong><span>기간을 바꾸거나 [조회]를 눌러 주세요.</span></div></td></tr>}
    </tbody>
    {items.length > 0 && <tfoot><tr>
      <td colSpan={2} className={classes.center}>합계 ({items.length.toLocaleString()}곳)</td>
      {BALANCE_COLUMNS.slice(2).map((column) => { const cell = moneyCell({ ...column, balance: true, unit: true }, totals[column.key]); return <td key={column.key} className={cell.className}>{cell.text}</td>; })}
    </tr></tfoot>}
  </table>;
});

// 이월 줄 설명: 거래처관리 기초잔액이 있으면 금액을 그대로 보여준다 (이월 금액이 어디서 왔는지 알 수 있게)
const carryText = (ledger) => {
  const baseRecv = toNumber(ledger.opening.base_recv);
  const basePay = toNumber(ledger.opening.base_pay);
  const parts = [];
  // 날짜는 시스템 시작일을 정했을 때만 붙인다 (기초잔액이 그 날짜 기준이므로)
  const baseLabel = ledger.ledgerstartdate ? `시스템 시작일 ${dateText(ledger.ledgerstartdate)} 기준 기초잔액` : '기초잔액(거래처관리)';
  if (baseRecv || basePay) parts.push(`${baseLabel} 미수 ${won(baseRecv)} · 미지급 ${won(basePay)}`);
  const priorRecv = toNumber(ledger.opening.recv) - baseRecv;
  const priorPay = toNumber(ledger.opening.pay) - basePay;
  if (priorRecv || priorPay) parts.push(`이전 거래 미수 ${won(priorRecv)} · 미지급 ${won(priorPay)}`);
  return parts.length ? parts.join(' + ') : '이월 잔액 없음';
};

const LedgerTable = memo(function LedgerTable({ ledger, columns }) {
  if (!ledger) return <div className={classes.empty}><strong>거래처를 선택해 주세요</strong><span>위 목록에서 거래처를 누르면 원장이 나옵니다.</span></div>;
  const groupTh = (group) => (group === 'recv' ? classes.groupRecv : group === 'pay' ? classes.groupPay : undefined);
  const money = (column, value) => { const cell = moneyCell(column, value); return <td key={column.key} className={cell.className}>{cell.text}</td>; };
  // 월계 · 누계 · 기간 합계 줄은 금액 뒤에 '원'
  const sumCells = (sums, balances) => MONEY_COLUMNS.map((column) => (column.balance
    ? (balances ? money({ ...column, unit: true }, balances[column.key]) : <td key={column.key} className={groupClass(column)} />)
    : money({ ...column, balance: true, unit: true }, sums[column.key])));
  return <table className={classes.table} style={{ width: `max(100%, ${columns.tableWidth}px)` }} aria-label="거래처원장">
    <colgroup>{LEDGER_COLUMNS.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: columns.widthOf(column) }} />)}</colgroup>
    <thead>
      <tr>
        {LEDGER_COLUMNS.slice(0, 4).map((column) => <th key={column.key} rowSpan={2}>{column.label}<ColumnResizeHandle column={column} columns={columns} /></th>)}
        {LEDGER_GROUPS.map(([label, group, singleKey]) => (singleKey
          ? <th key={label} rowSpan={2} className={groupTh(group)}>{label}<ColumnResizeHandle column={LEDGER_COLUMNS.find((c) => c.key === singleKey)} columns={columns} /></th>
          : <th key={label} colSpan={2} className={groupTh(group)}>{label}</th>))}
        {LEDGER_COLUMNS.slice(12).map((column) => <th key={column.key} rowSpan={2}>{column.label}<ColumnResizeHandle column={column} columns={columns} /></th>)}
      </tr>
      <tr>{MONEY_COLUMNS.filter(isSplit).map((column) => <th key={column.key} className={`${groupTh(column.group)} ${classes.keepLine}`}>
        {column.label}<ColumnResizeHandle column={column} columns={columns} />
      </th>)}</tr>
    </thead>
    <tbody>
      <tr className={classes.carry}>
        <td />
        <td className={classes.center}>이월</td>
        <td />
        <td title={carryText(ledger)}>{carryText(ledger)}</td>
        {MONEY_COLUMNS.map((column) => (column.balance ? money(column, ledger.opening[column.group]) : <td key={column.key} className={groupClass(column)} />))}
        <td /><td />
      </tr>
      {withMonthRows(ledger.lines).map((row, index) => (row.type === 'line'
        ? <tr key={`${row.line.kind}:${row.line.docno}:${index}`}>
          <td className={classes.center}>{dateText(row.line.entrydate)}</td>
          <td className={classes.center}><span className={`${classes.kind} ${classes[`kind${({ COST: 'PURCHASE', PURCHASE_RETURN: 'PURCHASE', SALES_RETURN: 'SALES' })[row.line.kind] || row.line.kind}`] || ''}`}>{row.line.kindname}</span></td>
          <td title={row.line.docno}>{row.line.docno}</td>
          <td title={row.line.summary}>{row.line.summary}</td>
          {MONEY_COLUMNS.map((column) => money(column, row.line[column.key]))}
          <td className={classes.center} title={row.line.einvoice ? '발행완료된 세금계산서에 들어 있는 매출' : ''}>{row.line.einvoice ? '전자' : ''}</td>
          <td title={row.line.description || ''}>{row.line.description || ''}</td>
        </tr>
        : <tr key={`${row.type}:${row.label}`} className={classes.subtotal}>
          <td colSpan={4} className={classes.center}>{row.label}</td>
          {sumCells(row.sums, row.type === 'month' ? { recv_balance: row.recv, pay_balance: row.pay } : null)}
          <td /><td />
        </tr>))}
      {!ledger.lines.length && <tr><td colSpan={LEDGER_COLUMNS.length} className={classes.center} style={{ height: 70, color: 'var(--dk-tx-8290a5, #8290a5)' }}>기간 안에 거래가 없습니다.</td></tr>}
    </tbody>
    <tfoot><tr>
      <td colSpan={4} className={classes.center}>기간 합계 · 기말 잔액</td>
      {sumCells(ledger.totals, { recv_balance: ledger.closing.recv, pay_balance: ledger.closing.pay })}
      <td /><td />
    </tr></tfoot>
  </table>;
});

const FilterSidebar = memo(function FilterSidebar({ filterInputs, setFilterInputs, onSearch, onClose, startDate }) {
  const onKeyDown = (event) => { if (event.key === 'Enter') onSearch(); };
  return <Paper component="aside" className={searchClasses.filterSidebar} withBorder>
    <Group className={searchClasses.filterHeader} justify="space-between" align="center"><Text fw={700}>조회조건</Text>
      <ActionIcon variant="subtle" color="gray" aria-label="조회조건 닫기" onClick={onClose}><IconX size={16} /></ActionIcon></Group>
    <Stack gap="sm" className={searchClasses.filterFields}>
      <Box><Text size="xs" fw={700} mb={5}>조회 기간</Text><Stack gap={6}>
        <ErpDateInput aria-label="조회 시작일" type="date" value={filterInputs.date_from} onChange={(event) => { const { value } = event.currentTarget; setFilterInputs((current) => ({ ...current, date_from: value })); }} />
        <ErpDateInput aria-label="조회 종료일" type="date" value={filterInputs.date_to} onChange={(event) => { const { value } = event.currentTarget; setFilterInputs((current) => ({ ...current, date_to: value })); }} />
      </Stack></Box>
      <TextInput label="거래처" placeholder="거래처코드 또는 거래처명" value={filterInputs.keyword} onKeyDown={onKeyDown}
        onChange={(event) => { const { value } = event.currentTarget; setFilterInputs((current) => ({ ...current, keyword: value })); }} />
      {/* 매입현황 '비용 포함'과 같은 체크 목록. 금액 기준 선택은 12/12 없앰 — 잔액은 합계금액, 매출 · 매입은 공급가 · 부가세를 나눠 보여 준다 */}
      <Box>
        <Text className={searchClasses.filterGroupLabel}>표시 옵션</Text>
        <Box className={searchClasses.costCheckList}>
          <label className={`${searchClasses.costCheckRow} ${filterInputs.balance_only ? searchClasses.costCheckRowOn : ''}`} title="기말 미수금 또는 미지급금이 남은 거래처만 보기">
            <Checkbox size="xs" color="red" checked={filterInputs.balance_only}
              onChange={(event) => { const { checked } = event.currentTarget; setFilterInputs((current) => ({ ...current, balance_only: checked })); }} />
            <span className={searchClasses.costCheckLabel}>잔액이 남은 거래처만</span>
          </label>
        </Box>
      </Box>
    </Stack>
    <div className={classes.startBox}>
      {/* 시스템 시작일 = 회사정보에서 정한 값 (바꾸는 곳은 회사정보 한 곳뿐 · 월마감 검사) */}
      <div className={classes.startHead}><span>시스템 시작일</span></div>
      <div className={classes.startValue}>{startDate ? dateText(startDate) : '지정 안 됨 (첫 거래부터)'}</div>
      <p>이전 잔액은 거래처관리의 기초 미수금·미지급금으로 봅니다. 변경은 회사정보에서 합니다.</p>
    </div>
  </Paper>;
});

export default function CustomerLedger() {
  const ribbon = useContext(PageRibbonContext);
  const registerRibbon = ribbon?.registerPageRibbon;

  const [filterInputs, setFilterInputs] = useState(makeDefaultFilters);
  const [filters, setFilters] = useState(makeDefaultFilters);
  const [filterOpen, setFilterOpen] = useState(true);
  const [balances, setBalances] = useState({ items: [], totals: {}, ledgerstartdate: null });
  // 거래처 잔액 현황에서 거래처를 눌러 들어오면 (?ckey=) 그 거래처 원장을 바로 연다
  const location = useLocation();
  const [selectedKey, setSelectedKey] = useState(() => new URLSearchParams(location.search).get('ckey') || '');
  const [ledger, setLedger] = useState(null);
  const [loadingBalances, setLoadingBalances] = useState(false);
  const [loadingLedger, setLoadingLedger] = useState(false);
  const [exporting, setExporting] = useState(false);
  const balanceRequestRef = useRef(0);
  const ledgerRequestRef = useRef(0);
  const balanceColumns = useResizableColumns(BALANCE_COLUMNS);
  const ledgerColumns = useResizableColumns(LEDGER_COLUMNS);

  const loadBalances = useCallback(async (requestFilters) => {
    const requestId = ++balanceRequestRef.current;
    setLoadingBalances(true);
    try {
      const { data } = await axios.get('/api/customer-ledger/balances', { ...authConfig(), params: {
        date_from: requestFilters.date_from, date_to: requestFilters.date_to,
        keyword: requestFilters.keyword || undefined, balance_only: requestFilters.balance_only || undefined,
        with_vat: Boolean(requestFilters.with_vat),
      } });
      if (requestId !== balanceRequestRef.current) return;
      setBalances({ items: data.items || [], totals: data.totals || {}, ledgerstartdate: data.ledgerstartdate || null });
    } catch (error) {
      if (requestId === balanceRequestRef.current) notifications.show({ title: '거래처별 잔액 조회 실패', message: errorMessage(error, '거래처별 잔액을 불러오지 못했습니다.'), color: 'red' });
    } finally {
      if (requestId === balanceRequestRef.current) setLoadingBalances(false);
    }
  }, []);

  const loadLedger = useCallback(async (ckey, requestFilters) => {
    const requestId = ++ledgerRequestRef.current;
    if (!ckey) { setLedger(null); setLoadingLedger(false); return; }
    setLoadingLedger(true);
    try {
      const { data } = await axios.get('/api/customer-ledger/ledger', { ...authConfig(), params: { ckey, date_from: requestFilters.date_from, date_to: requestFilters.date_to, with_vat: Boolean(requestFilters.with_vat) } });
      if (requestId !== ledgerRequestRef.current) return;
      setLedger({ ...data, date_from: requestFilters.date_from });
    } catch (error) {
      if (requestId === ledgerRequestRef.current) notifications.show({ title: '거래처원장 조회 실패', message: errorMessage(error, '거래처원장을 불러오지 못했습니다.'), color: 'red' });
    } finally {
      if (requestId === ledgerRequestRef.current) setLoadingLedger(false);
    }
  }, []);

  useEffect(() => { void loadBalances(filters); }, [loadBalances, filters]);
  useEffect(() => { void loadLedger(selectedKey, filters); }, [loadLedger, selectedKey, filters]);
  // 탭에 돌아오면 같은 조건으로 다시 계산한다 (다른 화면에서 전표가 바뀌었을 수 있음)
  usePageReactivated(() => { void loadBalances(filters); void loadLedger(selectedKey, filters); });

  const runSearch = useCallback(() => {
    if (!filterInputs.date_from || !filterInputs.date_to) {
      notifications.show({ title: '조회 기간 확인', message: '조회 시작일과 종료일을 입력해 주세요.', color: 'orange' });
      return;
    }
    if (filterInputs.date_from > filterInputs.date_to) {
      notifications.show({ title: '조회 기간 확인', message: '시작일은 종료일보다 늦을 수 없습니다.', color: 'orange' });
      return;
    }
    setFilters({ ...filterInputs, keyword: filterInputs.keyword.trim() });
  }, [filterInputs]);

  const selectCustomer = useCallback((ckey) => setSelectedKey(ckey), []);
  const selectedItem = balances.items.find((item) => item.ckey === selectedKey);

  const exportExcel = useCallback(async () => {
    if (!balances.items.length || exporting) return;
    setExporting(true);
    try {
      const XLSX = await loadXLSXOrNotify();
      if (!XLSX) return;
      const workbook = XLSX.utils.book_new();
      const balanceRows = balances.items.map((item) => ({
        거래처코드: item.customcode, 거래처명: item.customname,
        '기초 미수금': toNumber(item.recv_open), '매출 공급가': toNumber(item.sales_supply), '매출 부가세': toNumber(item.sales_vat),
        수금: toNumber(item.receipt), '기말 미수금': toNumber(item.recv_close),
        '기초 미지급금': toNumber(item.pay_open), '매입 공급가': toNumber(item.purchase_supply), '매입 부가세': toNumber(item.purchase_vat),
        지급: toNumber(item.payment), '기말 미지급금': toNumber(item.pay_close),
      }));
      const balanceSheet = XLSX.utils.json_to_sheet(balanceRows);
      applyExcelHeaderStyle(balanceSheet, 12);
      XLSX.utils.book_append_sheet(workbook, balanceSheet, '거래처별잔액');
      if (ledger) {
        const excelRow = (base, values = {}, recv = '', pay = '') => ({
          ...base,
          '매출 공급가': values.sales_supply ?? '', '매출 부가세': values.sales_vat ?? '', 수금: values.receipt ?? '',
          미수잔액: recv,
          '매입 공급가': values.purchase_supply ?? '', '매입 부가세': values.purchase_vat ?? '', 지급: values.payment ?? '',
          미지급잔액: pay,
        });
        const asNumbers = (row) => Object.fromEntries(SUM_KEYS.map((key) => [key, toNumber(row[key])]));
        const ledgerRows = [
          { ...excelRow({ 일자: filters.date_from, 구분: '이월', 전표번호: '', 적요: '' }, {}, toNumber(ledger.opening.recv), toNumber(ledger.opening.pay)), 전자: '', 비고: '' },
          ...withMonthRows(ledger.lines).map((row) => (row.type === 'line'
            ? { ...excelRow({ 일자: dateText(row.line.entrydate), 구분: row.line.kindname, 전표번호: row.line.docno, 적요: row.line.summary }, asNumbers(row.line),
              toNumber(row.line.recv_balance), toNumber(row.line.pay_balance)), 전자: row.line.einvoice ? '전자' : '', 비고: row.line.description || '' }
            : { ...excelRow({ 일자: '', 구분: '', 전표번호: '', 적요: row.label }, row.sums,
              row.type === 'month' ? toNumber(row.recv) : '', row.type === 'month' ? toNumber(row.pay) : ''), 전자: '', 비고: '' })),
          { ...excelRow({ 일자: '', 구분: '', 전표번호: '', 적요: '기간 합계 · 기말 잔액' }, asNumbers(ledger.totals), toNumber(ledger.closing.recv), toNumber(ledger.closing.pay)),
            전자: '', 비고: '' },
        ];
        const ledgerSheet = XLSX.utils.json_to_sheet(ledgerRows);
        applyExcelHeaderStyle(ledgerSheet, 14);
        XLSX.utils.book_append_sheet(workbook, ledgerSheet, '거래처원장');
      }
      const name = ledger ? `_${String(ledger.customer.customname || '').replace(/[\\/:*?"<>|]+/g, '_').slice(0, 40)}` : '';
      XLSX.writeFile(workbook, `거래처원장${name}_${filters.date_from.replaceAll('-', '')}_${filters.date_to.replaceAll('-', '')}.xlsx`);
    } catch {
      notifications.show({ title: '엑셀 다운로드 실패', message: '거래처원장을 파일로 저장하지 못했습니다.', color: 'red' });
    } finally {
      setExporting(false);
    }
  }, [balances.items, exporting, ledger, filters]);

  // 리본: 최신 핸들러는 ref 로 호출 (조회 중 표시 때문에 레이아웃 전체를 다시 그리지 않게)
  const ribbonActions = useRef({});
  useLayoutEffect(() => { ribbonActions.current = { search: runSearch, excel: exportExcel }; });
  const excelDisabled = balances.items.length === 0;
  useEffect(() => {
    if (!registerRibbon) return undefined;
    registerRibbon(
      <Group className={searchClasses.commandRibbon} justify="flex-start" wrap="nowrap" gap={2}>
        <Button className={searchClasses.ribbonTool} variant="subtle" size="sm" leftSection={<IconSearch size={15} />} onClick={() => ribbonActions.current.search()}>조회</Button>
        <span className={searchClasses.ribbonSeparator} />
        <Button className={searchClasses.ribbonTool} variant="subtle" size="sm" leftSection={<IconPlus size={15} />} disabled>추가</Button>
        <Button className={searchClasses.ribbonTool} variant="subtle" size="sm" leftSection={<IconCopy size={15} />} disabled>복사</Button>
        <Button className={searchClasses.ribbonTool} variant="subtle" size="sm" leftSection={<IconDeviceFloppy size={15} />} disabled>저장</Button>
        <Button className={searchClasses.ribbonTool} variant="subtle" size="sm" leftSection={<IconTrash size={15} />} disabled>삭제</Button>
        <Button className={searchClasses.ribbonTool} variant="subtle" size="sm" leftSection={<IconFileSpreadsheet size={15} />}
          onClick={() => ribbonActions.current.excel()} loading={exporting} disabled={excelDisabled}>엑셀</Button>
        <Button className={searchClasses.ribbonTool} variant="subtle" size="sm" leftSection={<IconPrinter size={15} />} disabled>인쇄</Button>
      </Group>,
    );
    return () => registerRibbon(null);
  }, [registerRibbon, exporting, excelDisabled]);

  return (
    <Box className={`${simpleTheme.simple} ${searchClasses.page}`}>
      <Box component="nav" aria-label="현재 위치" className={searchClasses.pageBreadcrumb}>
        <Group className={searchClasses.breadcrumbTrail} gap={7}>
          <Text component="span" className={searchClasses.breadcrumbParent}>자금</Text>
          <Text component="span" className={searchClasses.breadcrumbChevron}>›</Text>
          <Text component="span" className={searchClasses.breadcrumbCurrent}>거래처원장</Text>
        </Group>
        {!filterOpen && <Button className={searchClasses.filterToggle} variant="subtle" size="xs" leftSection={<IconFilter size={15} />} onClick={() => setFilterOpen(true)}>조회조건</Button>}
      </Box>

      <Box className={searchClasses.inboundWorkspace}>
        <div className={classes.mainColumn}>
          <Paper className={`${classes.panel} ${classes.balancePanel}`} withBorder>
            <div className={classes.toolbar}>
              <div className={classes.toolbarTitle}>
                <Text className={searchClasses.sectionTitle} fw={700}>거래처별 잔액</Text>
                <Badge color="gray" variant="light">{balances.items.length.toLocaleString()}곳</Badge>
                <Text size="xs" c="dimmed">합계금액 기준 (부가세 포함)</Text>
              </div>
              <div className={classes.closingChips}>
                <span className={`${classes.chip} ${classes.chipRecv}`}>미수금 합계<b>{won(balances.totals.recv_close)}원</b></span>
                <span className={`${classes.chip} ${classes.chipPay}`}>미지급금 합계<b>{won(balances.totals.pay_close)}원</b></span>
              </div>
            </div>
            <div className={classes.tableWrap}>
              {loadingBalances && <Loader className={classes.loader} size="sm" color="red" />}
              <BalanceTable items={balances.items} totals={balances.totals} selectedKey={selectedKey} onSelect={selectCustomer} columns={balanceColumns} />
            </div>
          </Paper>

          <Paper className={`${classes.panel} ${classes.ledgerPanel}`} withBorder>
            <div className={classes.toolbar}>
              <div className={classes.toolbarTitle}>
                <Text className={searchClasses.sectionTitle} fw={700}>거래처원장</Text>
                {(ledger?.customer?.customname || selectedItem?.customname) && <Badge color="red" variant="light">{ledger?.customer?.customname || selectedItem?.customname}</Badge>}
                {ledger && <span className={classes.toolbarHint}>{ledger.lines.length.toLocaleString()}건</span>}
              </div>
              {ledger && <div className={classes.closingChips}>
                <span className={`${classes.chip} ${classes.chipRecv}`}>기말 미수금<b>{won(ledger.closing.recv)}원</b></span>
                <span className={`${classes.chip} ${classes.chipPay}`}>기말 미지급금<b>{won(ledger.closing.pay)}원</b></span>
              </div>}
            </div>
            <div className={classes.tableWrap}>
              {loadingLedger && <Loader className={classes.loader} size="sm" color="red" />}
              <LedgerTable ledger={ledger} columns={ledgerColumns} />
            </div>
          </Paper>
        </div>

        {filterOpen && <FilterSidebar filterInputs={filterInputs} setFilterInputs={setFilterInputs} onSearch={runSearch} onClose={() => setFilterOpen(false)}
          startDate={balances.ledgerstartdate ? dateText(balances.ledgerstartdate) : ''} />}
      </Box>
    </Box>
  );
}
