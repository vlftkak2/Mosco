import { Suspense, lazy, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { useNavigate } from 'react-router-dom';
import { loadXLSXOrNotify } from '../../utils/excelSafe';
import { Badge, Box, Button, Group, HoverCard, Loader, Paper, SegmentedControl, Text } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import {
  IconAlertTriangle, IconBulb, IconCash, IconCoins, IconCopy, IconDeviceFloppy, IconPercentage, IconReceipt, IconScale,
  IconFileSpreadsheet, IconPlus, IconSearch, IconTrash,
  IconPrinter,
} from '@tabler/icons-react';
import { CustomerPicker, DashboardHeader, HOVER_PROPS, KPI_PALETTE, KpiBreakdown, KpiCard, KpiGrid, PeriodFilter, PillNote, TrendPill, krw, krwBig, money, useCustomerPicker } from '../../components/common/DashboardKit';
import usePageReactivated from '../../components/common/usePageReactivated';
import { PageRibbonContext } from '../../components/layout/MainLayout';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import searchClasses from '../../styles/pages/InboundSearch.module.css';
import classes from '../../styles/pages/CustomerBalanceDashboard.module.css';
import { applyExcelHeaderStyle } from '../../utils/excelHeaderStyle';
import { apiErrorMessage } from '../../utils/apiError';
import { kstDate } from '../../utils/dateFormat';
import { COLOR, compact, pct, toNumber, won } from './CustomerBalanceFormat';

// 차트(recharts)는 따로 받는다 — 화면 코드와 동시에 받기 시작하고, 받기 전에는 그 칸만 불러오는 중으로 보인다
const loadCharts = () => import('./CustomerBalanceCharts');
void loadCharts().catch(() => {});
const BalanceTrend = lazy(() => loadCharts().then((module) => ({ default: module.BalanceTrend })));
const TopBars = lazy(() => loadCharts().then((module) => ({ default: module.TopBars })));
const FlowBars = lazy(() => loadCharts().then((module) => ({ default: module.FlowBars })));

// 거래처 잔액 현황 (경영 대시보드): 거래처원장과 같은 계산(서버 CustomerLedger.dashboard)을 쓴다.
// - 조회기간: 기말 = 종료일 잔액, 기초 = 시작일 전날 잔액, 수금·지급·회수율은 기간 합계. 금액은 거래처원장 합계와 같다 (선수금 · 선급금 포함)
// - 색: 미수금 = 파랑, 미지급금 = 주황 (validate_palette 통과). 경과 기간은 파랑 한 가지 색의 밝음→어두움.
// - 월말 잔액 추이는 기간의 월 (최소 6개월 · 최대 36개월, 서버가 정함).
const AGING_COLORS = { d30: '#86b6ef', d60: '#5598e7', d90: '#2a78d6', over90: '#184f95', unknown: '#b8c0cc' };

const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const toDate = (value) => `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, '0')}-${String(value.getDate()).padStart(2, '0')}`;
// 기본 조회기간
const defaultPeriod = () => {
  const now = kstDate();
  // 당월 1일 ~ 당월 말일 (매출이익요약과 같음)
  return { date_from: toDate(new Date(now.getFullYear(), now.getMonth(), 1)), date_to: toDate(new Date(now.getFullYear(), now.getMonth() + 1, 0)) };
};
const shortDate = (value) => (value ? `${String(value).slice(5, 7)}.${String(value).slice(8, 10)}` : '');
const dateText = (value) => (value ? String(value).slice(0, 10) : '');

function Panel({ title, sub, action, children, className = '' }) {
  return <Paper className={`${classes.panel} ${className}`} withBorder>
    <div className={classes.panelHead}>
      <div className={classes.panelTitleWrap}><Text className={classes.panelTitle}>{title}</Text>{sub && <Text className={classes.panelSub}>{sub}</Text>}</div>
      {action}
    </div>
    <div className={classes.panelBody}>{children}</div>
  </Paper>;
}
const Empty = ({ loading, text = '데이터가 없습니다.' }) => <div className={classes.empty}>{loading ? <Loader size="sm" color="red" /> : text}</div>;

// 미수금 경과 기간: 하나의 전체를 나눈 큰 비율 막대 (6칸 이하) + 이름 범례
// 경과 구간 마우스 올림: 그 구간에 남은 미수금의 거래처 (금액 큰 순 · 가장 오래된 매출일)
const agingBreakdown = (row, total) => ({
  title: `${row.label} 미수금`,
  rows: [
    { op: '=', label: `${toNumber(row.customer_count)}곳`, hint: total ? `전체 미수금의 ${pct((toNumber(row.amount) / total) * 100)}` : '', ...money(row.amount), strong: true },
    ...(row.customers || []).map((customer) => ({
      op: '·', label: customer.customname || customer.customcode || '',
      hint: customer.oldest ? `가장 오래된 매출 ${dateText(customer.oldest)}` : '기초잔액 (날짜 미상)',
      ...money(customer.amount),
    })),
  ],
  note: toNumber(row.customer_count) > (row.customers || []).length
    ? `외 ${toNumber(row.customer_count) - row.customers.length}곳 · 오래된 매출부터 수금된 것으로 계산`
    : '오래된 매출부터 수금된 것으로 계산 (선입선출)',
});
const AgingHover = ({ row, total, children }) => (toNumber(row.amount) > 0
  ? <HoverCard width={320} position="bottom-start" {...HOVER_PROPS}>
    <HoverCard.Target>{children}</HoverCard.Target>
    <HoverCard.Dropdown p={0}><KpiBreakdown breakdown={agingBreakdown(row, total)} palette={KPI_PALETTE.blue} /></HoverCard.Dropdown>
  </HoverCard>
  : children);

function AgingBar({ aging }) {
  const total = aging.reduce((sum, row) => sum + toNumber(row.amount), 0);
  if (!total) return <Empty text="남은 미수금이 없습니다." />;
  const parts = aging.filter((row) => toNumber(row.amount) > 0);
  return <div className={classes.aging}>
    <div className={classes.agingBar} role="img" aria-label={`미수금 경과 기간: ${parts.map((row) => `${row.label} ${won(row.amount)}`).join(', ')}`}>
      {parts.map((row) => {
        const share = (toNumber(row.amount) / total) * 100;
        return <AgingHover key={row.key} row={row} total={total}>
          <div className={classes.agingPart} style={{ width: `${share}%`, background: AGING_COLORS[row.key] || AGING_COLORS.unknown }} tabIndex={0}>
            {share >= 12 && <span className={row.key === 'd30' ? classes.agingTextDark : classes.agingText}>{pct(share, 0)}</span>}
          </div>
        </AgingHover>;
      })}
    </div>
    <div className={classes.agingLegend}>
      {aging.map((row) => <AgingHover key={row.key} row={row} total={total}>
        <div className={`${classes.agingRow} ${toNumber(row.amount) > 0 ? classes.agingRowHover : ''}`}>
          <span className={classes.swatch} style={{ background: AGING_COLORS[row.key] || AGING_COLORS.unknown }} />
          <span className={classes.agingName}>{row.label}</span>
          <span className={classes.agingAmount} title={won(row.amount)}>{krw(row.amount)}</span>
        </div>
      </AgingHover>)}
    </div>
  </div>;
}

function FlowTable({ trend, side }) {
  const isRecv = side === 'recv';
  return <div className={classes.tableScroll}><table className={classes.table}>
    <thead><tr><th>월</th><th className={classes.num}>{isRecv ? '매출' : '매입'}</th><th className={classes.num}>{isRecv ? '수금' : '지급'}</th><th className={classes.num}>{isRecv ? '월말 미수금' : '월말 미지급금'}</th></tr></thead>
    <tbody>{trend.map((row) => <tr key={row.month}>
      <td>{row.month}</td>
      <td className={classes.num} title={won(isRecv ? row.sales : row.purchase)}>{krw(isRecv ? row.sales : row.purchase)}</td>
      <td className={classes.num} title={won(isRecv ? row.receipt : row.payment)}>{krw(isRecv ? row.receipt : row.payment)}</td>
      <td className={`${classes.num} ${classes.strong}`} title={won(isRecv ? row.recv_balance : row.pay_balance)}>{krw(isRecv ? row.recv_balance : row.pay_balance)}</td>
    </tr>)}</tbody>
  </table></div>;
}

// 카드 마우스 올림: 숫자 구성 (서버 data.breakdown · summary). optional 줄은 0이면 숨긴다.
const pruneRows = (rows) => rows.filter((row) => !row.optional || Math.round(toNumber(row.raw)) !== 0);
function buildBreakdowns(data) {
  const s = data.summary;
  const b = data.breakdown || {};
  const r = (op, label, raw, extra = {}) => ({ op, label, raw, ...money(raw), ...extra });
  const period = `${String(data.date_from).slice(0, 10)} ~ ${String(data.as_of).slice(0, 10)}`;
  // 설명칸: 0원인 항목은 빼고 '7,209만원' 꼴로 짧게 (반품은 기간 매출 · 매입에서 뺀 값)
  const parts = (list) => list.filter(([, amount]) => Math.round(toNumber(amount)) !== 0)
    .map(([label, amount, minus], index) => `${index ? (minus ? ' − ' : ' + ') : (minus ? '− ' : '')}${label} ${krw(amount)}`).join('');
  const salesHint = parts([['매출 공급가', b.sales_goods], ['매출비용', b.sales_plus], ['매출반품', b.sales_return, true]]) || '매출 공급가 + 매출비용 − 매출반품';
  const purchaseHint = parts([['매입 공급가', b.purchase_goods], ['매입 기타비용', b.purchase_exp], ['운송사 등 기타비용', b.purchase_exp_other],
    ['매출비용 \'예\'', b.purchase_cost], ['가공금액', b.purchase_process], ['매입반품', b.purchase_return, true]]) || '매입 공급가 + 기타비용 + 가공금액 − 매입반품';
  const receiptRows = pruneRows([
    r('', '현금', b.r_cash, { hint: '수금 전표' }),
    r('+', '어음/수표', b.r_inst, { hint: '외상매출채권 포함', optional: true }),
    r('+', '상계', b.r_offset, { optional: true }),
    r('+', '잡손실', b.r_loss, { optional: true }),
    r('−', '잡이익', b.r_gain, { optional: true }),
    r('+', '지급 전표의 상계', b.r_cross_offset, { hint: '상계는 미수 · 미지급 양쪽에서 빠짐', optional: true }),
    r('−', '부도', b.r_dishonor, { hint: '받은 어음 부도 → 수금 되돌림', optional: true }),
  ]);
  const paymentRows = pruneRows([
    r('', '현금', b.p_cash, { hint: '지급 전표' }),
    r('+', '어음/수표', b.p_inst, { hint: '배서 · 발행 어음', optional: true }),
    r('+', '상계', b.p_offset, { optional: true }),
    r('−', '잡손실', b.p_loss, { optional: true }),
    r('+', '잡이익', b.p_gain, { optional: true }),
    r('+', '수금 전표의 상계', b.p_cross_offset, { hint: '상계는 미수 · 미지급 양쪽에서 빠짐', optional: true }),
    r('−', '부도', b.p_dishonor, { hint: '넘겨준 어음 부도 → 지급 되돌림', optional: true }),
  ]);
  const rateText = (num, den, digits = 1) => (toNumber(den) > 0 ? pct((toNumber(num) / toNumber(den)) * 100, digits) : '–');
  const change = toNumber(s.net) - toNumber(s.open_net);
  return {
    recv: { title: '미수금 계산', rows: [
      r('', '기초 미수금', s.open_receivable, { hint: '시작일 전날 잔액' }),
      r('+', '기간 매출', s.period_sales, { hint: salesHint }),
      r('−', '기간 수금', s.period_receipt, { hint: '현금 · 어음 · 상계 · 잡손실 · 부도' }),
      r('=', '기말 미수금', s.receivable, { strong: true }),
    ], facts: [
      { label: '채권 거래처', value: `${toNumber(s.receivable_customers)}곳` },
      toNumber(b.advance_amount) ? { label: `선수금 ${toNumber(b.advance_count)}곳 (별도)`, ...money(b.advance_amount) } : { label: '선수금', value: '없음' },
    ], note: `${period} · 공급가 기준 · 거래처원장 합계와 같음` },
    pay: { title: '미지급금 계산', rows: [
      r('', '기초 미지급금', s.open_payable, { hint: '시작일 전날 잔액' }),
      r('+', '기간 매입', s.period_purchase, { hint: purchaseHint }),
      r('−', '기간 지급', s.period_payment, { hint: '현금 · 어음 · 상계 · 잡이익 · 부도' }),
      r('=', '기말 미지급금', s.payable, { strong: true }),
    ], facts: [
      { label: '채무 거래처', value: `${toNumber(s.payable_customers)}곳` },
      toNumber(b.prepaid_amount) ? { label: `선급금 ${toNumber(b.prepaid_count)}곳 (별도)`, ...money(b.prepaid_amount) } : { label: '선급금', value: '없음' },
    ], note: `${period} · 공급가 기준 · 거래처원장 합계와 같음` },
    net: { title: '순잔액 계산', rows: [
      r('', '기말 미수금', s.receivable, { hint: '채권' }),
      r('−', '기말 미지급금', s.payable, { hint: '채무' }),
      r('=', '기말 순잔액', s.net, { strong: true }),
    ], facts: [
      { label: '기초 순잔액', ...money(s.open_net) },
      { label: '기간 변화', value: `${change >= 0 ? '+' : '−'}${krw(Math.abs(change))}`, exact: `${change >= 0 ? '+' : '−'}${won(Math.abs(change))}` },
    ], note: period },
    rate: { title: '회수율 계산', rows: [
      ...receiptRows,
      r('=', '기간 수금', s.period_receipt),
      r('÷', '기간 매출', s.period_sales, { hint: salesHint }),
      { op: '=', label: '기간 회수율', value: rateText(s.period_receipt, s.period_sales), exact: rateText(s.period_receipt, s.period_sales, 2), strong: true },
    ], facts: [
      { label: '매출 − 수금', ...money(toNumber(s.period_sales) - toNumber(s.period_receipt)) },
      { label: '채권 거래처', value: `${toNumber(s.receivable_customers)}곳` },
    ], note: period },
    payment: { title: '기간 지급 구성', rows: [
      ...paymentRows,
      r('=', '기간 지급', s.period_payment, { strong: true }),
    ], facts: [
      { label: '기간 매입', ...money(s.period_purchase) },
      { label: '매입 대비 지급', value: rateText(s.period_payment, s.period_purchase) },
    ], note: period },
  };
}

const KIND_COLOR = { 선수금: 'blue', 선급금: 'orange', '장기 미정리': 'gray' };

// 숫자에서 바로 읽을 수 있는 요점 문장 (모두 화면 데이터로 계산)
function buildInsights(data) {
  const { summary, top_receivable: topRecv, aging, attention, trend } = data;
  const items = [];
  const receivable = toNumber(summary.receivable);
  if (receivable > 0 && topRecv.length) {
    const top3 = topRecv.slice(0, 3).reduce((sum, row) => sum + toNumber(row.amount), 0);
    const share = (top3 / receivable) * 100;
    items.push({ tone: share >= 70 ? 'warn' : 'info', text: <>미수금의 <b>{pct(share, 0)}</b>가 상위 {Math.min(3, topRecv.length)}곳({topRecv.slice(0, 3).map((row) => row.customname).join(', ')})에 몰려 있습니다.</> });
  }
  const late = aging.filter((row) => ['d60', 'd90', 'over90'].includes(row.key)).reduce((sum, row) => sum + toNumber(row.amount), 0);
  const over90 = toNumber(aging.find((row) => row.key === 'over90')?.amount);
  if (late > 0) items.push({ tone: over90 > 0 ? 'bad' : 'warn', text: <>30일 넘게 회수되지 않은 미수금 <b>{krw(late)}</b>{over90 > 0 ? <> (그중 90일 초과 <b>{krw(over90)}</b>)</> : null} — 회수 독촉이 필요합니다.</> });
  else if (receivable > 0) items.push({ tone: 'good', text: <>미수금은 모두 <b>30일 이내</b> 매출에서 생긴 금액입니다.</> });
  const sales = toNumber(summary.period_sales);
  const receipt = toNumber(summary.period_receipt);
  if (sales || receipt) {
    const gap = receipt - sales;
    items.push({ tone: gap >= 0 ? 'good' : 'info', text: gap >= 0
      ? <>기간 중 수금이 매출보다 <b>{krw(gap)}</b> 많아 미수금이 줄었습니다.</>
      : <>기간 중 매출이 수금보다 <b>{krw(-gap)}</b> 많아 미수금이 늘었습니다.</> });
  }
  const prepaid = attention.filter((row) => row.kind === '선급금');
  if (prepaid.length) {
    const amount = prepaid.reduce((sum, row) => sum + Math.abs(toNumber(row.pay)), 0);
    items.push({ tone: 'info', text: <>선급금이 <b>{prepaid.length}곳 {krw(amount)}</b> 있습니다. 매입으로 정리됐는지 확인해 주세요.</> });
  }
  const advance = attention.filter((row) => row.kind === '선수금');
  if (advance.length) {
    const amount = advance.reduce((sum, row) => sum + Math.abs(toNumber(row.recv)), 0);
    items.push({ tone: 'info', text: <>선수금이 <b>{advance.length}곳 {krw(amount)}</b> 있습니다.</> });
  }
  const dormant = attention.filter((row) => row.kind === '장기 미정리').length;
  if (dormant) items.push({ tone: 'warn', text: <>90일 넘게 거래 없이 잔액이 남은 거래처가 <b>{dormant}곳</b> 있습니다.</> });
  if (trend.length >= 2) {
    const first = toNumber(trend[0].recv_balance);
    const last = toNumber(trend[trend.length - 1].recv_balance);
    if (first > 0) items.push({ tone: last <= first ? 'good' : 'info', text: <>{trend.length}개월 전보다 미수금이 <b>{last >= first ? '+' : '−'}{pct(Math.abs((last - first) / first) * 100, 0)}</b> {last >= first ? '늘었습니다' : '줄었습니다'}.</> });
  }
  return items;
}

export default function CustomerBalanceDashboard() {
  const ribbon = useContext(PageRibbonContext);
  const registerRibbon = ribbon?.registerPageRibbon;
  const navigate = useNavigate();
  const [inputs, setInputs] = useState(defaultPeriod);
  const [period, setPeriod] = useState(defaultPeriod);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [flowSide, setFlowSide] = useState('recv');
  const [flowView, setFlowView] = useState('chart');
  // 거래처 조건 (period.customer 가 실제 조회 조건)
  const picker = useCustomerPicker('/api/customer-balance-dashboard/customers');
  const requestRef = useRef(0);

  // 금액은 공급가 기준 (거래처원장 기본과 같음)
  const load = useCallback(async (range) => {
    const requestId = ++requestRef.current;
    setLoading(true);
    try {
      const response = await axios.get('/api/customer-balance-dashboard', { ...authConfig(), params: { date_from: range.date_from, as_of: range.date_to, ckey: range.customer?.ckey || undefined } });
      if (requestId === requestRef.current) setData(response.data);
    } catch (error) {
      if (requestId === requestRef.current) notifications.show({ title: '거래처 잔액 현황 조회 실패', message: apiErrorMessage(error, '현황을 불러오지 못했습니다.'), color: 'red' });
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  }, []);
  useEffect(() => { void load(period); }, [load, period]);
  usePageReactivated(() => { void load(period); });

  // 조회: 기간 + 거래처 (같은 조건이어도 새로 불러온다)
  const apply = useCallback((range, customer) => {
    if (!range.date_from || !range.date_to) {
      notifications.show({ title: '조회기간 확인', message: '시작일과 종료일을 입력해 주세요.', color: 'orange' });
      return;
    }
    if (range.date_from > range.date_to) {
      notifications.show({ title: '조회기간 확인', message: '시작일은 종료일보다 늦을 수 없습니다.', color: 'orange' });
      return;
    }
    setInputs({ date_from: range.date_from, date_to: range.date_to });
    setPeriod({ date_from: range.date_from, date_to: range.date_to, customer: customer || null });
  }, []);
  const search = useCallback(async () => {
    const result = await picker.resolve();
    if (result.ok) apply(inputs, result.customer);
  }, [picker, inputs, apply]);
  const pickCustomer = useCallback((item) => { picker.choose(item); apply(inputs, item); }, [picker, inputs, apply]);
  const clearCustomer = useCallback(() => {
    picker.clear();
    if (period.customer) apply(inputs, null);
    picker.inputRef.current?.focus();
  }, [picker, period.customer, inputs, apply]);

  const openLedger = useCallback((ckey) => { if (ckey) navigate(`/CustomerLedger?ckey=${encodeURIComponent(ckey)}`); }, [navigate]);

  const exportExcel = useCallback(async () => {
    if (!data) return;
    const XLSX = await loadXLSXOrNotify();
    if (!XLSX) return;
    const workbook = XLSX.utils.book_new();
    const add = (rows, name, width) => {
      const sheet = XLSX.utils.json_to_sheet(rows.length ? rows : [{ 내용: '데이터 없음' }]);
      applyExcelHeaderStyle(sheet, width);
      XLSX.utils.book_append_sheet(workbook, sheet, name);
    };
    add(data.top_receivable.map((row) => ({ 거래처코드: row.customcode, 거래처명: row.customname, 미수금: toNumber(row.amount) })), '미수금상위', 3);
    add(data.top_payable.map((row) => ({ 거래처코드: row.customcode, 거래처명: row.customname, 미지급금: toNumber(row.amount) })), '미지급금상위', 3);
    add(data.aging.map((row) => ({ 경과기간: row.label, 미수금: toNumber(row.amount) })), '미수금경과기간', 2);
    add(data.trend.map((row) => ({ 월: row.month, 매출: toNumber(row.sales), 수금: toNumber(row.receipt), 월말미수금: toNumber(row.recv_balance), 매입: toNumber(row.purchase), 지급: toNumber(row.payment), 월말미지급금: toNumber(row.pay_balance) })), '월별추이', 7);
    add(data.attention.map((row) => ({ 구분: row.kind, 거래처코드: row.customcode, 거래처명: row.customname, 내용: row.text, 미수금: toNumber(row.recv), 미지급금: toNumber(row.pay), 마지막거래: dateText(row.last) })), '주의거래처', 7);
    XLSX.writeFile(workbook, `채권채무요약${data.customer?.customname ? `_${data.customer.customname.replace(/[\\/:*?"<>|]/g, '')}` : ''}_${String(data.date_from).slice(0, 10).replaceAll('-', '')}_${String(data.as_of).slice(0, 10).replaceAll('-', '')}.xlsx`);
  }, [data]);

  const ribbonActions = useRef({});
  useLayoutEffect(() => { ribbonActions.current = { search: () => { void search(); }, excel: exportExcel }; });
  const excelDisabled = !data;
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
        <Button className={searchClasses.ribbonTool} variant="subtle" size="sm" leftSection={<IconFileSpreadsheet size={15} />} onClick={() => ribbonActions.current.excel()} disabled={excelDisabled}>엑셀</Button>
        <Button className={searchClasses.ribbonTool} variant="subtle" size="sm" leftSection={<IconPrinter size={15} />} disabled>인쇄</Button>
      </Group>,
    );
    return () => registerRibbon(null);
  }, [registerRibbon, excelDisabled]);

  // 비교 기준 = 시작일 전날 잔액 (서버 summary.open_*), 회수율 = 기간 수금 ÷ 기간 매출
  const derived = useMemo(() => {
    if (!data) return null;
    const trend = data.trend || [];
    const { summary: s } = data;
    const periodRate = toNumber(s.period_sales) > 0 ? (toNumber(s.period_receipt) / toNumber(s.period_sales)) * 100 : null;
    return {
      prevRecv: toNumber(s.open_receivable), prevPay: toNumber(s.open_payable), prevNet: toNumber(s.open_net),
      periodRate,
      periodText: `${shortDate(data.date_from)} ~ ${shortDate(data.as_of)}`,
      trendMonths: trend.length,
      peakRecv: trend.reduce((best, row) => (toNumber(row.recv_balance) > best.value ? { value: toNumber(row.recv_balance), month: row.month } : best), { value: 0, month: '' }),
      avgRate: (() => {
        const salesSum = trend.reduce((sum, row) => sum + toNumber(row.sales), 0);
        return salesSum > 0 ? (trend.reduce((sum, row) => sum + toNumber(row.receipt), 0) / salesSum) * 100 : null;
      })(),
      late: (data.aging || []).filter((row) => ['d60', 'd90', 'over90'].includes(row.key)).reduce((sum, row) => sum + toNumber(row.amount), 0),
      prepaid: (data.attention || []).filter((row) => row.kind === '선급금').length,
      insights: buildInsights(data),
      breakdowns: buildBreakdowns(data),
    };
  }, [data]);

  const summary = data?.summary;
  const net = toNumber(summary?.net);
  return (
    <Box className={`${simpleTheme.simple} ${simpleTheme.kpiColor} ${sharedClasses.pageShell} ${searchClasses.page} ${classes.page}`}>
      <DashboardHeader parent="자금" title="채권채무 분석" note="잔액은 종료일 기준 · 증감은 시작일 전날 대비">
        <PeriodFilter value={inputs} onChange={setInputs} onSearch={() => { void search(); }} loading={loading}>
          <CustomerPicker picker={picker} onPick={pickCustomer} onClear={clearCustomer} onEnter={() => { void search(); }} />
        </PeriodFilter>
      </DashboardHeader>

      <div className={classes.scroll}>
        {summary && derived ? <KpiGrid count={5}>
          <KpiCard breakdown={derived.breakdowns.recv} palette={KPI_PALETTE.blue} icon={IconCoins} label="미수금" value={krwBig(summary.receivable)}
            trend={<TrendPill mode="diff" current={summary.receivable} previous={derived.prevRecv} goodWhenUp={false} format={krwBig} unit="원" note="" emptyText="비교 없음" />}
            stats={[{ label: '채권 거래처', value: `${summary.receivable_customers}곳` }, { label: '30일 넘게 밀림', value: derived.late > 0 ? krw(derived.late) : '없음', warn: derived.late > 0 }]} />
          <KpiCard breakdown={derived.breakdowns.pay} palette={KPI_PALETTE.orange} icon={IconReceipt} label="미지급금" value={krwBig(summary.payable)}
            trend={<TrendPill mode="diff" current={summary.payable} previous={derived.prevPay} neutral format={krwBig} unit="원" note="" emptyText="비교 없음" />}
            stats={[{ label: '채무 거래처', value: `${summary.payable_customers}곳` }, { label: '선급금 거래처', value: derived.prepaid ? `${derived.prepaid}곳` : '없음', warn: derived.prepaid > 0 }]} />
          <KpiCard breakdown={derived.breakdowns.net} palette={KPI_PALETTE.slate} icon={IconScale} label="순잔액" value={krwBig(net)} negative={net < 0}
            trend={<TrendPill mode="diff" current={net} previous={derived.prevNet} format={krwBig} unit="원" note="" emptyText="비교 없음" />}
            stats={[{ label: '상태', value: net < 0 ? '채무가 더 많음' : '채권이 더 많음', warn: net < 0, good: net >= 0 }, { label: '기초', value: krw(derived.prevNet) }]} />
          <KpiCard breakdown={derived.breakdowns.rate} palette={KPI_PALETTE.green} icon={IconPercentage} label="기간 회수율" value={derived.periodRate === null ? '–' : derived.periodRate.toFixed(1)} unit={derived.periodRate === null ? '' : '%'}
            trend={derived.periodRate === null ? <PillNote>기간 매출 없음</PillNote> : null}
            stats={[{ label: '수금', value: krw(summary.period_receipt) }, { label: '매출', value: krw(summary.period_sales) }]} />
          <KpiCard breakdown={derived.breakdowns.payment} palette={KPI_PALETTE.amber} icon={IconCash} label="기간 지급" value={krwBig(summary.period_payment)}
            stats={[{ label: '매입', value: krw(summary.period_purchase) }, { label: '매입 대비 지급', value: toNumber(summary.period_purchase) > 0 ? pct((toNumber(summary.period_payment) / toNumber(summary.period_purchase)) * 100) : '–' }]} />
        </KpiGrid> : <Empty loading={loading} />}

        <div className={classes.row2_1}>
          <Panel title="월말 잔액 추이" sub={`${derived?.trendMonths || 0}개월`} className={classes.chartPanel}>
            {data && derived ? <>
              <div className={classes.monthLegend}>
                <span><i className={classes.swatch} style={{ background: COLOR.recv }} />미수금</span>
                <span><i className={classes.swatch} style={{ background: COLOR.pay }} />미지급금</span>
              </div>
              <Suspense fallback={<Empty loading />}><BalanceTrend trend={data.trend} /></Suspense>
            </> : <Empty loading={loading} />}
          </Panel>
          <Paper className={`${classes.panel} ${classes.flowPanel}`} withBorder>
            <div className={classes.flowTop}>
              <span className={classes.flowTitle}>기간 자금 흐름</span>
              {summary ? <>
                <div className={classes.flowRow}><span>수금</span><b className={classes.flowIn}>+{krw(summary.period_receipt)}</b></div>
                <div className={classes.flowRow}><span>지급</span><b className={classes.flowOut}>−{krw(summary.period_payment)}</b></div>
                <div className={`${classes.flowRow} ${classes.flowNet}`}><span>차이</span><b>{toNumber(summary.period_receipt) - toNumber(summary.period_payment) >= 0 ? '+' : '−'}{krw(Math.abs(toNumber(summary.period_receipt) - toNumber(summary.period_payment)))}</b></div>
              </> : <span className={classes.flowEmpty}>{loading ? '불러오는 중…' : '데이터가 없습니다.'}</span>}
            </div>
            <div className={classes.pointHead}><span className={classes.pointTitle}><IconBulb size={16} stroke={1.9} />한눈에 보는 요점</span></div>
            {derived ? (derived.insights.length
              ? <ol className={classes.points}>{derived.insights.map((item, index) => <li key={index} className={classes[`point_${item.tone}`]}>
                <span className={classes.pointRank}>{item.tone === 'bad' || item.tone === 'warn' ? <IconAlertTriangle size={12} stroke={2.2} /> : index + 1}</span>
                <span className={classes.pointText}>{item.text}</span>
              </li>)}</ol>
              : <Empty text="특이사항이 없습니다." />) : <Empty loading={loading} />}
          </Paper>
        </div>

        <div className={classes.row3}>
          <Panel title="미수금 상위 거래처" sub="상위 10곳">
            {data ? <Suspense fallback={<Empty loading />}><TopBars rows={data.top_receivable} total={toNumber(data.summary.receivable)} color={COLOR.recv} label="미수금" onPick={openLedger} /></Suspense> : <Empty loading={loading} />}
          </Panel>
          <Panel title="미지급금 상위 거래처" sub="상위 10곳">
            {data ? <Suspense fallback={<Empty loading />}><TopBars rows={data.top_payable} total={toNumber(data.summary.payable)} color={COLOR.pay} label="미지급금" onPick={openLedger} /></Suspense> : <Empty loading={loading} />}
          </Panel>
          <Panel title="미수금 경과 기간">
            {data ? <>
              <AgingBar aging={data.aging} />
              {data.overdue.length > 0 && <div className={classes.overdue}>
                <Text className={classes.overdueTitle}>30일 넘은 미수금 거래처</Text>
                {data.overdue.slice(0, 5).map((row) => <button key={row.ckey} type="button" className={classes.overdueRow} onClick={() => openLedger(row.ckey)} title="누르면 거래처원장">
                  <span>{row.customname}</span><b title={won(row.over30)}>{krw(row.over30)}</b>
                </button>)}
              </div>}
            </> : <Empty loading={loading} />}
          </Panel>
        </div>

        <div className={classes.row2_1}>
          <Panel title="월별 흐름" sub={`${derived?.trendMonths || 0}개월`} className={classes.chartPanel}
            action={<Group gap={8} wrap="nowrap">
              <SegmentedControl size="xs" color="red" value={flowSide} onChange={setFlowSide} data={[{ value: 'recv', label: '미수금' }, { value: 'pay', label: '미지급금' }]} />
              <SegmentedControl size="xs" value={flowView} onChange={setFlowView} data={[{ value: 'chart', label: '그래프' }, { value: 'table', label: '표' }]} />
            </Group>}>
            {data ? (flowView === 'chart' ? <Suspense fallback={<Empty loading />}><FlowBars trend={data.trend} side={flowSide} /></Suspense> : <FlowTable trend={data.trend} side={flowSide} />) : <Empty loading={loading} />}
          </Panel>
          <Panel title="주의 거래처">
            {data ? (data.attention.length
              ? <div className={classes.attention}>{data.attention.slice(0, 12).map((row) => <button key={`${row.ckey}:${row.kind}`} type="button" className={classes.attentionRow} onClick={() => openLedger(row.ckey)} title="누르면 거래처원장">
                <Badge size="sm" variant="light" color={KIND_COLOR[row.kind] || 'gray'}>{row.kind}</Badge>
                <span className={classes.attentionName}>{row.customname}</span>
                <span className={classes.attentionText}>{row.text}</span>
              </button>)}
                {data.attention.length > 12 && <Text size="xs" c="dimmed" ta="right" mt={4}>외 {data.attention.length - 12}곳 (엑셀에서 전체 확인)</Text>}
              </div>
              : <Empty text="주의할 거래처가 없습니다." />) : <Empty loading={loading} />}
          </Panel>
        </div>
      </div>
    </Box>
  );
}
