// 세금계산서 이용현황 (어드민 › 모니터링 · 모스코 전용 메뉴) - 라이선스현황과 같은 모양 · 표 중심 한 화면
// 고객사별 월 발행 건수 · 이용료 (발행 내역 기준: 발행완료만, 실패는 0원, 작성일자의 달, 부가세 별도). 이번 달은 진행 중 (서버: services/masterdata/TaxInvoiceUsage.py).
//  ① 요약 카드: 이용 고객사 · 발행 건수 · 이번 달 이용료 · 누적 이용료
//  ② 월별 요약: 이용료 · 지난달 대비 · 이용 고객사 · 정발행 · 수정발행 · 발행 실패 · 합계 건수
//  ③ 고객사별 이용료: 분기별 / 월별 탭 · 이번 달 이용료 큰 순 · 12곳씩 페이지
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { loadXLSXOrNotify } from '../../utils/excelSafe';
import { Box, Loader, Pagination, Paper, Text } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconBuildingSkyscraper, IconCalendarStats, IconCoin, IconFileInvoice } from '@tabler/icons-react';
import { CustomerPicker, DashboardHeader, KPI_PALETTE, PeriodFilter, useCustomerPicker, KpiCard, KpiGrid } from '../../components/common/DashboardKit';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import usePageReactivated from '../../components/common/usePageReactivated';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import searchClasses from '../../styles/pages/InboundSearch.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/LicenseRevenue.module.css';   // 라이선스현황과 같은 모양
import { applyExcelHeaderStyle } from '../../utils/excelHeaderStyle';
import { ColumnResizeHandle, pickerClasses, useResizableColumns } from '../../components/common/PickerModal';
import { apiErrorMessage } from '../../utils/apiError';
import { yearKST } from '../../utils/dateFormat';

// 기본 조회기간: 올해 1월 1일 ~ 12월 31일
const defaultPeriod = () => {
  const year = yearKST();
  return { date_from: `${year}-01-01`, date_to: `${year}-12-31` };
};
const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const toNumber = (value) => { const number = Number(value); return Number.isFinite(number) ? number : 0; };
const amount = (value) => Math.round(toNumber(value)).toLocaleString('ko-KR');
const won = (value) => `${amount(value)}원`;
const cases = (value) => `${amount(value)}건`;
const compact = (value) => {
  const number = toNumber(value);
  const abs = Math.abs(number);
  if (abs >= 100000000) return `${(number / 100000000).toLocaleString('ko-KR', { maximumFractionDigits: 1 })}억`;
  if (abs >= 10000) return `${Math.round(number / 10000).toLocaleString('ko-KR')}만`;
  return Math.round(number).toLocaleString('ko-KR');
};
const monthNo = (month) => Number(String(month).slice(5, 7));
const dot = (month) => String(month).replace('-', '.');

function Section({ title, sub, tools, children, className = '' }) {
  return <Paper className={`${classes.panel} ${className}`} withBorder>
    <div className={classes.panelHead}>
      <Text className={classes.panelTitle}>{title}</Text>
      {sub && <Text className={classes.panelSub}>{sub}</Text>}
      {tools}
    </div>
    <div className={classes.panelBody}>{children}</div>
  </Paper>;
}
const RANK = { key: 'rank', label: '순위', width: 52, fixed: true };
function ResizeHead({ column, cols, className = '', children, title }) {
  return <th className={`${className} ${column.fixed ? '' : pickerClasses.resizableHead}`} title={title}>
    {children}{column.fixed ? null : <ColumnResizeHandle column={column} columns={cols} />}
  </th>;
}
const ColGroup = ({ columns, cols }) => <colgroup>{columns.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: cols.widthOf(column) }} />)}</colgroup>;
const gridStyle = (cols) => ({ width: `max(100%, ${cols.tableWidth}px)`, tableLayout: 'fixed' });
const Empty = ({ loading, text = '데이터가 없습니다.' }) => <div className={classes.empty}>{loading ? <Loader size="sm" color="red" /> : text}</div>;
const zero = <span className={classes.zero}>-</span>;

const changeText = (diff) => (!diff ? <span className={classes.flat}>변동 없음</span>
  : <span className={diff > 0 ? classes.up : classes.down}>{compact(Math.abs(diff))}원 {diff > 0 ? '증가' : '감소'}</span>);

// ② 월별 요약 (월 = 열) · 이번 달은 (진행 중)
function SummaryTable({ data }) {
  const { trend } = data;
  const columns = useMemo(() => [{ key: 'label', label: '구분', width: 120 }, ...trend.map((row) => ({ key: row.month, label: `${monthNo(row.month)}월`, width: 108 })),
    { key: 'total', label: '기간 합계', width: 130 }], [trend]);
  const cols = useResizableColumns(columns);
  const sum = (key) => trend.reduce((total, row) => total + toNumber(row[key]), 0);
  const count = (value) => (toNumber(value) ? cases(value) : zero);
  const rows = [
    { label: '이용료', strong: true, cell: (row) => won(row.fee), total: won(sum('fee')) },
    { label: '월말 청구(후불)', cell: (row) => (row.bill ? won(row.bill) : zero), total: won(sum('bill')) },
    { label: '지난달 대비', cell: (row, index) => (index === 0 ? zero : changeText(toNumber(row.fee) - toNumber(trend[index - 1].fee))), total: '' },
    { label: '이용 고객사', cell: (row) => `${row.companies}곳`, total: '' },
    { label: '정발행', cell: (row) => count(row.issued), total: cases(sum('issued')) },
    { label: '수정발행', cell: (row) => count(row.canceled), total: cases(sum('canceled')) },
    { label: '발행 실패(무료)', cell: (row) => count(row.failed), total: cases(sum('failed')) },
    { label: '이용 건수', cell: (row) => count(row.count), total: cases(sum('count')) },
  ];
  return <div className={classes.summaryScroll}>
    <table className={`${classes.table} ${classes.summaryTable}`} style={gridStyle(cols)}>
      <ColGroup columns={columns} cols={cols} />
      <thead><tr>
        <ResizeHead column={columns[0]} cols={cols} className={classes.stickyCol}>구분</ResizeHead>
        {trend.map((row, index) => <ResizeHead key={row.month} column={columns[index + 1]} cols={cols} className={`${classes.num} ${row.current ? classes.estimatedHead : ''}`}>
          {monthNo(row.month)}월{row.current ? <small>(진행 중)</small> : null}
        </ResizeHead>)}
        <ResizeHead column={columns[columns.length - 1]} cols={cols} className={`${classes.num} ${classes.totalCol}`}>기간 합계</ResizeHead>
      </tr></thead>
      <tbody>{rows.map((item) => <tr key={item.label} className={item.strong ? classes.strongRow : ''}>
        <td className={classes.stickyCol}>{item.label}</td>
        {trend.map((row, index) => <td key={row.month} className={`${classes.num} ${row.current ? classes.estimatedCell : ''}`}>{item.cell(row, index)}</td>)}
        <td className={`${classes.num} ${classes.totalCol}`}>{item.total}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

// 분기 묶음 / 월 열 (라이선스현황과 같은 규칙) · 이번 달이 들어 있으면 (진행 중)
const buildQuarters = (months, current) => {
  const multiYear = new Set(months.map((month) => month.slice(0, 4))).size > 1;
  const quarters = [];
  months.forEach((month, index) => {
    const key = `${month.slice(0, 4)}-Q${Math.ceil(monthNo(month) / 3)}`;
    let quarter = quarters.find((item) => item.key === key);
    if (!quarter) {
      quarter = { key, label: `${multiYear ? `${month.slice(2, 4)}년 ` : ''}${Math.ceil(monthNo(month) / 3)}분기`, indexes: [], months: [], current: false };
      quarters.push(quarter);
    }
    quarter.indexes.push(index);
    quarter.months.push(month);
    if (month === current) quarter.current = true;
  });
  return quarters;
};
const buildMonthColumns = (months, current) => months.map((month, index) => ({
  key: month, label: `${monthNo(month)}월`, months: [month], indexes: [index], current: month === current,
}));

const PAGE_SIZE = 12;
const COMPANY_VIEWS = [{ value: 'quarter', label: '분기별' }, { value: 'month', label: '월별' }];
const STATUS_CLASS = { '이용 중': 'statusOn', '인증서 만료': 'statusOff' };
const certText = (row) => (row.cert_expires ? (row.cert_expires.startsWith('9999') ? '기한 없음' : row.cert_expires) : '-');

// ③ 고객사별 이용료: 칸 = 이용료(원), 마우스를 올리면 건수
function CompanySection({ data }) {
  const [view, setView] = useState('quarter');
  const [page, setPage] = useState(1);
  const { months, current_month: current, summary } = data;
  const columns = view === 'quarter' ? buildQuarters(months, current) : buildMonthColumns(months, current);
  const rows = data.companies;   // 서버가 이번 달 이용료 큰 순으로 준다
  const pageCount = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount);
  const pageRows = rows.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);
  const grandTotal = rows.reduce((sum, row) => sum + toNumber(row.total_fee), 0);
  const columnSum = (row, column, key) => column.indexes.reduce((sum, index) => sum + toNumber(row[key][index]), 0);
  const startRank = (safePage - 1) * PAGE_SIZE;
  const gridColumns = useMemo(() => [RANK, { key: 'name', label: '고객사', width: 170 }, { key: 'status', label: '상태', width: 92 },
    { key: 'cert', label: '인증서 만료일', width: 112 },
    ...columns.map((column) => ({ key: `${view}-${column.key}`, label: column.label, width: view === 'quarter' ? 130 : 108 })),
    { key: 'count', label: '이용 건수', width: 96 }, { key: 'bill', label: '월말 청구', width: 110 }, { key: 'total', label: '합계', width: 124 }, { key: 'share', label: '비중', width: 76 }], [columns, view]);
  const cols = useResizableColumns(gridColumns);
  const head = (index) => gridColumns[index];
  const notes = [summary.cert_soon_count ? `인증서 30일 안 만료 ${summary.cert_soon_count}곳` : '', summary.expired_count ? `인증서 만료 ${summary.expired_count}곳` : '']
    .filter(Boolean).join(' · ');

  return <Section title="고객사별 이용료" sub={`발행 준비 ${summary.ready_count}곳${notes ? ` · ${notes}` : ''} · 부가세 별도`} className={classes.companyPanel}
    tools={<div className={classes.viewTabs} role="tablist" aria-label="보기">
      {COMPANY_VIEWS.map((item) => <button key={item.value} type="button" role="tab" aria-selected={view === item.value}
        className={`${classes.viewTab} ${view === item.value ? classes.viewTabActive : ''}`} onClick={() => setView(item.value)}>{item.label}</button>)}
    </div>}>
    <div className={classes.companyBody}>
      <div className={classes.tableScroll}>
        <table className={classes.table} style={gridStyle(cols)}>
          <ColGroup columns={gridColumns} cols={cols} />
          <thead><tr>
            <ResizeHead column={head(0)} cols={cols} className={classes.rankCol}>순위</ResizeHead>
            <ResizeHead column={head(1)} cols={cols} className={classes.stickyCol}>고객사</ResizeHead>
            <ResizeHead column={head(2)} cols={cols}>상태</ResizeHead>
            <ResizeHead column={head(3)} cols={cols}>인증서 만료일</ResizeHead>
            {columns.map((column, index) => <ResizeHead key={column.key} column={head(4 + index)} cols={cols} className={`${classes.num} ${column.current ? classes.estimatedHead : ''}`}
              title={view === 'quarter' ? `${column.months.map((month) => `${monthNo(month)}월`).join(' · ')}${column.current ? ' · 진행 중인 달 포함' : ''}` : undefined}>
              {column.label}{column.current ? <small>(진행 중)</small> : null}
            </ResizeHead>)}
            <ResizeHead column={head(gridColumns.length - 4)} cols={cols} className={`${classes.num} ${classes.totalCol}`}>이용 건수</ResizeHead>
            <ResizeHead column={head(gridColumns.length - 3)} cols={cols} className={`${classes.num} ${classes.totalCol}`} title="후불로 발행해 아직 받지 않은 이용료 (충전금에서 차감한 금액 제외)">월말 청구</ResizeHead>
            <ResizeHead column={head(gridColumns.length - 2)} cols={cols} className={`${classes.num} ${classes.totalCol}`}>합계</ResizeHead>
            <ResizeHead column={head(gridColumns.length - 1)} cols={cols} className={`${classes.num} ${classes.totalCol}`}>비중</ResizeHead>
          </tr></thead>
          <tbody>{pageRows.length ? pageRows.map((row, index) => (
            <tr key={row.companyid} className={row.status === '이용 중' ? '' : classes.mutedRow}>
              <td className={classes.rankCol}>{startRank + index + 1}</td>
              <td className={classes.stickyCol} title={`${row.companyid} ${row.companyname}`}><b className={classes.nameCell}>{row.companyname}</b></td>
              <td><span className={`${classes.status} ${classes[STATUS_CLASS[row.status]] || ''}`}>{row.status}</span></td>
              <td className={`${classes.periodCell} ${row.cert_soon ? classes.down : ''}`} title={row.cert_soon ? '30일 안에 만료됩니다.' : undefined}>{certText(row)}</td>
              {columns.map((column) => {
                const fee = columnSum(row, column, 'fees');
                return <td key={column.key} className={`${classes.num} ${column.current ? classes.estimatedCell : ''}`}
                  title={fee ? cases(columnSum(row, column, 'counts')) : undefined}>{fee ? amount(fee) : zero}</td>;
              })}
              <td className={`${classes.num} ${classes.totalCol}`}>{row.total_count ? cases(row.total_count) : '-'}</td>
              <td className={`${classes.num} ${classes.totalCol}`}>{row.total_bill ? amount(row.total_bill) : '-'}</td>
              <td className={`${classes.num} ${classes.totalCol}`}>{row.total_fee ? amount(row.total_fee) : '-'}</td>
              <td className={`${classes.num} ${classes.totalCol}`}>{grandTotal && row.total_fee ? `${((row.total_fee / grandTotal) * 100).toFixed(1)}%` : '-'}</td>
            </tr>
          )) : <tr><td colSpan={columns.length + 8} className={classes.noRows}>세금계산서 발행을 준비하거나 발행한 고객사가 없습니다.</td></tr>}</tbody>
          <tfoot><tr>
            <td className={classes.rankCol} />
            <td className={classes.stickyCol}>전체 합계</td><td /><td />
            {columns.map((column) => <td key={column.key} className={classes.num}>{amount(rows.reduce((sum, row) => sum + columnSum(row, column, 'fees'), 0))}</td>)}
            <td className={`${classes.num} ${classes.totalCol}`}>{cases(rows.reduce((sum, row) => sum + toNumber(row.total_count), 0))}</td>
            <td className={`${classes.num} ${classes.totalCol}`}>{amount(rows.reduce((sum, row) => sum + toNumber(row.total_bill), 0))}</td>
            <td className={`${classes.num} ${classes.totalCol}`}>{amount(grandTotal)}</td>
            <td className={`${classes.num} ${classes.totalCol}`}>{grandTotal ? '100%' : '-'}</td>
          </tr></tfoot>
        </table>
      </div>
      <div className={classes.pager}>
        <span className={classes.pagerText}>{rows.length ? `${startRank + 1}~${Math.min(startRank + PAGE_SIZE, rows.length)}위 / 전체 ${rows.length}곳` : ''}</span>
        <Pagination size="sm" color="red" value={safePage} total={pageCount} onChange={setPage} disabled={pageCount <= 1} withEdges />
      </div>
    </div>
  </Section>;
}

export default function TaxInvoiceUsage() {
  const [inputs, setInputs] = useState(defaultPeriod);
  const [period, setPeriod] = useState(defaultPeriod);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const requestRef = useRef(0);
  const picker = useCustomerPicker('/api/tax-invoice-usage/companies');

  const load = useCallback(async (range) => {
    const requestId = ++requestRef.current;
    setLoading(true);
    try {
      const params = { date_from: range.date_from, date_to: range.date_to, companyid: range.customer?.ckey || undefined };
      const response = await axios.get('/api/tax-invoice-usage', { ...authConfig(), params });
      if (requestId === requestRef.current) setData(response.data);
    } catch (error) {
      if (requestId === requestRef.current) notifications.show({ title: '이용현황 조회 실패', message: apiErrorMessage(error, '세금계산서 이용현황을 불러오지 못했습니다.'), color: 'red' });
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  }, []);
  useEffect(() => { void load(period); }, [load, period]);
  usePageReactivated(() => { void load(period); });

  const apply = useCallback((range, customer) => {
    if (!range.date_from || !range.date_to || range.date_from > range.date_to) {
      notifications.show({ title: '조회기간 확인', message: '기간을 올바르게 입력해 주세요.', color: 'orange' });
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

  // 엑셀: 월별 요약 + 고객사별 두 시트 (화면과 같은 말)
  const exportExcel = useCallback(async () => {
    if (!data?.trend?.length) { notifications.show({ title: '엑셀 데이터 없음', message: '다운로드할 데이터가 없습니다.', color: 'orange' }); return; }
    const XLSX = await loadXLSXOrNotify();
    if (!XLSX) return;
    const workbook = XLSX.utils.book_new();
    const addSheet = (rows, name) => {
      if (!rows.length) return;
      const sheet = XLSX.utils.json_to_sheet(rows);
      applyExcelHeaderStyle(sheet, Object.keys(rows[0]).length);
      XLSX.utils.book_append_sheet(workbook, sheet, name);
    };
    const monthLabel = (month) => `${month}${month === data.current_month ? ' (진행 중)' : ''}`;
    addSheet(data.trend.map((row, index) => ({
      월: monthLabel(row.month), '이용료(원)': toNumber(row.fee), '월말 청구(원)': toNumber(row.bill),
      '지난달 대비(원)': index ? toNumber(row.fee) - toNumber(data.trend[index - 1].fee) : '',
      '이용 고객사': row.companies, 정발행: row.issued, 수정발행: row.canceled, '발행 실패(무료)': row.failed, '이용 건수': row.count,
    })), '월별 요약');
    const sheetRows = data.companies.map((row) => ({
      고객사: row.companyname, 상태: row.status, '인증서 만료일': certText(row),
      ...Object.fromEntries(data.months.map((month, index) => [`${monthLabel(month)} 이용료`, toNumber(row.fees[index])])),
      '이용 건수': row.total_count, '월말 청구(원)': toNumber(row.total_bill), '합계(원)': toNumber(row.total_fee),
    }));
    if (sheetRows.length) {
      sheetRows.push({ 고객사: '합계', ...Object.fromEntries(data.months.map((month, index) => [`${monthLabel(month)} 이용료`, data.companies.reduce((sum, row) => sum + toNumber(row.fees[index]), 0)])),
        '이용 건수': data.companies.reduce((sum, row) => sum + row.total_count, 0), '월말 청구(원)': data.companies.reduce((sum, row) => sum + toNumber(row.total_bill), 0), '합계(원)': data.companies.reduce((sum, row) => sum + toNumber(row.total_fee), 0) });
    }
    addSheet(sheetRows, '고객사별');
    XLSX.writeFile(workbook, `세금계산서이용현황_${data.month_from.replace('-', '')}_${data.month_to.replace('-', '')}.xlsx`);
  }, [data]);

  useErpPageRibbon({ onSearch: search, onExcel: data ? exportExcel : undefined, showExcel: true, useSaveColor: false });

  const s = data?.summary;
  const baseMonth = data ? `${monthNo(data.base_month || data.month_to)}월` : '';

  return (
    <Box className={`${simpleTheme.simple} ${sharedClasses.pageShell} ${searchClasses.page} ${classes.page}`}>
      <DashboardHeader parent="어드민" title="세금계산서 이용현황" note="고객사에서 받는 돈">
        <PeriodFilter value={inputs} onChange={setInputs} onSearch={() => { void search(); }} loading={loading}>
          <CustomerPicker label="고객사" picker={picker} onPick={pickCustomer} onClear={clearCustomer} onEnter={() => { void search(); }} />
        </PeriodFilter>
      </DashboardHeader>

      <div className={classes.scroll}>
        {s ? <KpiGrid count={4}>
          <KpiCard palette={KPI_PALETTE.orange} icon={IconBuildingSkyscraper} label="이용 고객사" basis={`${baseMonth} 기준`} value={String(s.companies_now)} unit="곳" />
          <KpiCard palette={KPI_PALETTE.slate} icon={IconFileInvoice} label="이용 건수" basis={`${baseMonth} 기준 · 발행 실패 제외`} value={amount(s.count_now)} unit="건" />
          <KpiCard palette={KPI_PALETTE.blue} icon={IconCoin} label={`${baseMonth} 이용료`} basis={`월말 청구 ${won(s.bill_now)} · 부가세 별도`} value={amount(s.fee_now)} />
          <KpiCard palette={KPI_PALETTE.amber} icon={IconCalendarStats} label="누적 이용료" basis={`${dot(data.month_from)} ~ ${dot(data.base_month || data.month_to)}`} value={amount(s.period_fee)} />
        </KpiGrid> : <Empty loading={loading} />}

        {data && <>
          <Section title="월별 요약">
            <SummaryTable data={data} />
          </Section>
          <CompanySection data={data} />
        </>}
      </div>
    </Box>
  );
}
