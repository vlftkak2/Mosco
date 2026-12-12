// 세금계산서 이용현황 — 사용량현황(AiCost.jsx)의 [세금계산서] 탭 (12/12: 메뉴 '세금계산서 이용현황'을 합침, 권한 AI_COST · 0060)
// 조회 조건 · 리본 · 머리글은 사용량현황이 갖고, 이 파일은 탭 안의 내용만 그린다.
// 월 발행 건수 · 이용료 (12/12: 고객사는 충전금 장부 기준 — 돈이 빠진 날의 달, 충전금현황 · 충전금관리와 같은 금액, 부가세 별도).
// 12/12 결정: 발행 요청이 접수된 뒤 실패한 건도 이용료를 받는다 → '발행 실패' 칸은 그 건수이고 이용 건수에 포함. 접수되지 않은 실패는 되돌림(안 셈).
// 모스코 · 모스코 사업장도 줄로 나온다 (12/12 결정) — 충전금을 안 쓰므로 발행 요청한 날의 달, 이용료 0원 (서버: services/masterdata/TaxInvoiceUsage.py).
//  ① 요약 카드: 이용 회사 · 발행 건수 · 이번 달 이용료 · 누적 이용료
//  ② 월별 요약: 이용료 · 지난달 대비 · 이용 회사 · 정발행 · 수정발행 · 발행 실패 · 합계 건수
//  ③ 회사별 이용료: 분기별 / 월별 탭 · 이번 달 이용료 큰 순 · 12곳씩 페이지
//  ④ 사용자별: 계산서를 발행 요청한 사람마다 정발행 · 수정발행 · 실패 · 이번 달 · 이용료 · 비중 (③ · ④ 는 [회사별 | 사용자별] 탭)
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { loadXLSXOrNotify } from '../../utils/excelSafe';
import { Loader, Pagination, Paper, Text } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconBuildingSkyscraper, IconCalendarStats, IconCoin, IconFileInvoice } from '@tabler/icons-react';
import { KPI_PALETTE, KpiCard, KpiGrid } from '../../components/common/DashboardKit';
import usePageReactivated from '../../components/common/usePageReactivated';
import classes from '../../styles/pages/LicenseRevenue.module.css';   // 라이선스현황과 같은 모양
import { applyExcelHeaderStyle } from '../../utils/excelHeaderStyle';
import { ColumnResizeHandle, pickerClasses, useResizableColumns } from '../../components/common/PickerModal';
import { apiErrorMessage } from '../../utils/apiError';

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
const Tabs = ({ items, value, onChange, label }) => <div className={classes.viewTabs} role="tablist" aria-label={label}>
  {items.map((item) => <button key={item.value} type="button" role="tab" aria-selected={value === item.value}
    className={`${classes.viewTab} ${value === item.value ? classes.viewTabActive : ''}`} onClick={() => onChange(item.value)}>{item.label}</button>)}
</div>;
// 모스코 · 모스코 사업장 줄 표시 (이용료를 받지 않음)
const PlatformTag = () => <em className={classes.userTag} title="모스코 쪽 회사 · 충전금을 쓰지 않아 이용료 0원, 발행 요청한 날의 달로 셉니다">모스코</em>;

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
    { label: '지난달 대비', cell: (row, index) => (index === 0 ? zero : changeText(toNumber(row.fee) - toNumber(trend[index - 1].fee))), total: '' },
    { label: '이용 회사', cell: (row) => `${row.companies}곳`, total: '' },
    { label: '정발행', cell: (row) => count(row.issued), total: cases(sum('issued')) },
    { label: '수정발행', cell: (row) => count(row.canceled), total: cases(sum('canceled')) },
    { label: '접수 후 실패', cell: (row) => count(row.failed), total: cases(sum('failed')) },
    { label: '이용 건수', cell: (row) => count(row.count), total: cases(sum('count')) },
    { label: '발행 처리 중', cell: (row) => count(row.pending), total: cases(sum('pending')) },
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

// ③ 회사별 이용료: 칸 = 이용료(원), 마우스를 올리면 건수. 모스코 쪽 줄은 이용료가 없어 건수를 흐리게 보인다.
function CompanySection({ data, switcher }) {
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
  const gridColumns = useMemo(() => [RANK, { key: 'name', label: '회사', width: 190 }, { key: 'status', label: '상태', width: 92 },
    { key: 'cert', label: '인증서 만료일', width: 112 },
    ...columns.map((column) => ({ key: `${view}-${column.key}`, label: column.label, width: view === 'quarter' ? 130 : 108 })),
    { key: 'count', label: '이용 건수', width: 96 }, { key: 'total', label: '합계', width: 124 }, { key: 'share', label: '비중', width: 76 }], [columns, view]);
  const cols = useResizableColumns(gridColumns);
  const head = (index) => gridColumns[index];
  const notes = [summary.cert_soon_count ? `인증서 30일 안 만료 ${summary.cert_soon_count}곳` : '', summary.expired_count ? `인증서 만료 ${summary.expired_count}곳` : '']
    .filter(Boolean).join(' · ');

  return <Section title="회사별 이용료" sub={`발행 준비 ${summary.ready_count}곳${notes ? ` · ${notes}` : ''} · 부가세 별도`} className={classes.companyPanel}
    tools={<div className={classes.toolGroup}>
      {switcher}
      <Tabs items={COMPANY_VIEWS} value={view} onChange={setView} label="보기" />
    </div>}>
    <div className={classes.companyBody}>
      <div className={classes.tableScroll}>
        <table className={classes.table} style={gridStyle(cols)}>
          <ColGroup columns={gridColumns} cols={cols} />
          <thead><tr>
            <ResizeHead column={head(0)} cols={cols} className={classes.rankCol}>순위</ResizeHead>
            <ResizeHead column={head(1)} cols={cols} className={classes.stickyCol}>회사</ResizeHead>
            <ResizeHead column={head(2)} cols={cols}>상태</ResizeHead>
            <ResizeHead column={head(3)} cols={cols}>인증서 만료일</ResizeHead>
            {columns.map((column, index) => <ResizeHead key={column.key} column={head(4 + index)} cols={cols} className={`${classes.num} ${column.current ? classes.estimatedHead : ''}`}
              title={view === 'quarter' ? `${column.months.map((month) => `${monthNo(month)}월`).join(' · ')}${column.current ? ' · 진행 중인 달 포함' : ''}` : undefined}>
              {column.label}{column.current ? <small>(진행 중)</small> : null}
            </ResizeHead>)}
            <ResizeHead column={head(gridColumns.length - 3)} cols={cols} className={`${classes.num} ${classes.totalCol}`}>이용 건수</ResizeHead>
            <ResizeHead column={head(gridColumns.length - 2)} cols={cols} className={`${classes.num} ${classes.totalCol}`}>합계</ResizeHead>
            <ResizeHead column={head(gridColumns.length - 1)} cols={cols} className={`${classes.num} ${classes.totalCol}`}>비중</ResizeHead>
          </tr></thead>
          <tbody>{pageRows.length ? pageRows.map((row, index) => (
            <tr key={row.companyid} className={row.status === '이용 중' ? '' : classes.mutedRow}>
              <td className={classes.rankCol}>{startRank + index + 1}</td>
              <td className={classes.stickyCol} title={`${row.companyid} ${row.companyname}`}>
                <span className={classes.userCell}><b className={classes.nameCell}>{row.companyname}</b>{row.platform && <PlatformTag />}</span>
              </td>
              <td><span className={`${classes.status} ${classes[STATUS_CLASS[row.status]] || ''}`}>{row.status}</span></td>
              <td className={`${classes.periodCell} ${row.cert_soon ? classes.down : ''}`} title={row.cert_soon ? '30일 안에 만료됩니다.' : undefined}>{certText(row)}</td>
              {columns.map((column) => {
                const fee = columnSum(row, column, 'fees');
                const counted = columnSum(row, column, 'counts');
                return <td key={column.key} className={`${classes.num} ${column.current ? classes.estimatedCell : ''}`}
                  title={fee || counted ? cases(counted) : undefined}>
                  {fee ? amount(fee) : row.platform && counted ? <span className={classes.zero}>{cases(counted)}</span> : zero}
                </td>;
              })}
              <td className={`${classes.num} ${classes.totalCol}`}>{row.total_count ? cases(row.total_count) : '-'}</td>
              <td className={`${classes.num} ${classes.totalCol}`}>{row.total_fee ? amount(row.total_fee) : '-'}</td>
              <td className={`${classes.num} ${classes.totalCol}`}>{grandTotal && row.total_fee ? `${((row.total_fee / grandTotal) * 100).toFixed(1)}%` : '-'}</td>
            </tr>
          )) : <tr><td colSpan={columns.length + 7} className={classes.noRows}>세금계산서 발행을 준비하거나 발행한 회사가 없습니다.</td></tr>}</tbody>
          <tfoot><tr>
            <td className={classes.rankCol} />
            <td className={classes.stickyCol}>전체 합계</td><td /><td />
            {columns.map((column) => <td key={column.key} className={classes.num}>{amount(rows.reduce((sum, row) => sum + columnSum(row, column, 'fees'), 0))}</td>)}
            <td className={`${classes.num} ${classes.totalCol}`}>{cases(rows.reduce((sum, row) => sum + toNumber(row.total_count), 0))}</td>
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

// ④ 사용자별: 계산서를 발행 요청한 사람마다 (조회 시작 ~ 기준월). 고객사 건은 충전금 장부 줄을 그 계산서의 요청자로 묶는다 → 합계 = 회사별 합계
const USER_SORTS = [{ value: 'fee', label: '이용료순' }, { value: 'count', label: '발행순' }];
function UserSection({ data, switcher }) {
  const [sort, setSort] = useState('fee');
  const [page, setPage] = useState(1);
  const rows = useMemo(() => [...(data.users || [])].sort((a, b) => (sort === 'count'
    ? b.count - a.count || b.fee - a.fee
    : b.fee - a.fee || b.count - a.count)
    || a.companyname.localeCompare(b.companyname, 'ko') || String(a.username || a.email).localeCompare(String(b.username || b.email), 'ko')), [data, sort]);
  const pageCount = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount);
  const pageRows = rows.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);
  const startRank = (safePage - 1) * PAGE_SIZE;
  const total = (key) => rows.reduce((sum, row) => sum + toNumber(row[key]), 0);
  const grandFee = total('fee');
  const grandCount = total('count');
  const maxCount = rows.reduce((max, row) => Math.max(max, toNumber(row.count)), 0);
  const baseMonth = `${monthNo(data.base_month || data.month_to)}월`;
  const inProgress = data.summary?.base_in_progress;
  const gridColumns = useMemo(() => [RANK, { key: 'name', label: '사용자', width: 190 }, { key: 'company', label: '회사', width: 170 },
    { key: 'issued', label: '정발행', width: 92 }, { key: 'canceled', label: '수정발행', width: 92 }, { key: 'failed', label: '접수 후 실패', width: 104 },
    { key: 'now', label: `${baseMonth} 이용`, width: 150 }, { key: 'count', label: '이용 건수', width: 96 },
    { key: 'fee', label: '이용료', width: 124 }, { key: 'share', label: '건수 비중', width: 120 }], [baseMonth]);
  const cols = useResizableColumns(gridColumns);
  const head = (index) => gridColumns[index];
  const countCell = (value) => (toNumber(value) ? cases(value) : zero);

  return <Section title="사용자별 이용" sub={`발행을 요청한 사람 기준 · ${dot(data.month_from)} ~ ${dot(data.base_month || data.month_to)} 합계 · 부가세 별도`}
    className={classes.companyPanel}
    tools={<div className={classes.toolGroup}>
      {switcher}
      <Tabs items={USER_SORTS} value={sort} onChange={(value) => { setSort(value); setPage(1); }} label="정렬" />
    </div>}>
    <div className={classes.companyBody}>
      <div className={classes.tableScroll}>
        <table className={classes.table} style={gridStyle(cols)}>
          <ColGroup columns={gridColumns} cols={cols} />
          <thead><tr>
            <ResizeHead column={head(0)} cols={cols} className={classes.rankCol}>순위</ResizeHead>
            <ResizeHead column={head(1)} cols={cols} className={classes.stickyCol}>사용자</ResizeHead>
            <ResizeHead column={head(2)} cols={cols}>회사</ResizeHead>
            <ResizeHead column={head(3)} cols={cols} className={classes.num}>정발행</ResizeHead>
            <ResizeHead column={head(4)} cols={cols} className={classes.num}>수정발행</ResizeHead>
            <ResizeHead column={head(5)} cols={cols} className={classes.num} title="발행 요청이 접수된 뒤 실패한 건 · 이용료 받음 (이용 건수에 포함)">접수 후 실패</ResizeHead>
            <ResizeHead column={head(6)} cols={cols} className={`${classes.num} ${inProgress ? classes.estimatedHead : ''}`}>{baseMonth} 이용{inProgress ? <small>(진행 중)</small> : null}</ResizeHead>
            <ResizeHead column={head(7)} cols={cols} className={`${classes.num} ${classes.totalCol}`}>이용 건수</ResizeHead>
            <ResizeHead column={head(8)} cols={cols} className={`${classes.num} ${classes.totalCol}`}>이용료</ResizeHead>
            <ResizeHead column={head(9)} cols={cols} className={`${classes.num} ${classes.totalCol}`}>건수 비중</ResizeHead>
          </tr></thead>
          <tbody>{pageRows.length ? pageRows.map((row, index) => {
            const sub = [row.team, row.position].filter(Boolean).join(' · ');
            const name = row.username || row.email || '요청자 기록 없음';
            const share = grandCount ? (row.count / grandCount) * 100 : 0;
            return <tr key={`${row.companyid}|${row.email}`} className={row.active ? '' : classes.mutedRow}>
              <td className={classes.rankCol}>{startRank + index + 1}</td>
              <td className={classes.stickyCol} title={`${name}${sub ? ` (${sub})` : ''}${row.email ? ` · ${row.email}` : ''}`}>
                <span className={classes.userCell}>
                  <b className={classes.nameCell}>{name}</b>
                  {sub && <small className={classes.userSub}>{sub}</small>}
                  {!row.active && <em className={classes.userTag}>{row.email ? '미사용' : '기록 없음'}</em>}
                </span>
              </td>
              <td title={`${row.companyid} ${row.companyname}`}>
                <span className={classes.userCell}><span className={classes.nameCell}>{row.companyname}</span>{row.platform && <PlatformTag />}</span>
              </td>
              <td className={classes.num}>{countCell(row.issued)}</td>
              <td className={classes.num}>{countCell(row.canceled)}</td>
              <td className={classes.num}>{toNumber(row.failed) ? <span className={classes.down}>{cases(row.failed)}</span> : zero}</td>
              <td className={`${classes.num} ${inProgress ? classes.estimatedCell : ''}`}>{row.count_now || row.fee_now
                ? (row.platform ? cases(row.count_now) : <>{won(row.fee_now)}<small className={classes.userSub}> · {cases(row.count_now)}</small></>) : zero}</td>
              <td className={`${classes.num} ${classes.totalCol}`}>{countCell(row.count)}{row.pending ? <small className={classes.userSub} title="발행을 요청했고 국세청 결과를 기다리는 건입니다. 이용 건수에 포함되어 있습니다."> · 발행 처리 중 {row.pending}</small> : null}</td>
              <td className={`${classes.num} ${classes.totalCol}`}><b>{row.platform ? <span className={classes.zero} title="모스코 쪽은 이용료를 받지 않습니다">-</span> : (toNumber(row.fee) ? amount(row.fee) : zero)}</b></td>
              <td className={`${classes.num} ${classes.totalCol}`}>
                {row.count ? <span className={classes.quotaCell} title={`전체 이용 건수의 ${share.toFixed(1)}%`}>
                  <i className={classes.quotaBar}><b style={{ width: `${maxCount ? Math.max(4, (row.count / maxCount) * 100) : 0}%` }} /></i>{share.toFixed(1)}%
                </span> : zero}
              </td>
            </tr>;
          }) : <tr><td colSpan={gridColumns.length} className={classes.noRows}>조회 기간에 세금계산서를 발행한 사용자가 없습니다.</td></tr>}</tbody>
          <tfoot><tr>
            <td className={classes.rankCol} />
            <td className={classes.stickyCol}>전체 {amount(rows.length)}명</td><td />
            <td className={classes.num}>{cases(total('issued'))}</td>
            <td className={classes.num}>{cases(total('canceled'))}</td>
            <td className={classes.num}>{cases(total('failed'))}</td>
            <td className={classes.num}>{won(total('fee_now'))} · {cases(total('count_now'))}</td>
            <td className={`${classes.num} ${classes.totalCol}`}>{cases(grandCount)}</td>
            <td className={`${classes.num} ${classes.totalCol}`}>{amount(grandFee)}</td>
            <td className={`${classes.num} ${classes.totalCol}`}>{grandCount ? '100%' : '-'}</td>
          </tr></tfoot>
        </table>
      </div>
      <div className={classes.pager}>
        <span className={classes.pagerText}>{rows.length ? `${startRank + 1}~${Math.min(startRank + PAGE_SIZE, rows.length)}위 / 전체 ${rows.length}명` : ''}</span>
        <Pagination size="sm" color="red" value={safePage} total={pageCount} onChange={setPage} disabled={pageCount <= 1} withEdges />
      </div>
    </div>
  </Section>;
}

// ③ · ④ 전환: 같은 자리에서 회사별 ↔ 사용자별 (AI 탭과 같은 방식)
const TARGETS = [{ value: 'company', label: '회사별' }, { value: 'user', label: '사용자별' }];
function UsageBreakdown({ data }) {
  const [target, setTarget] = useState('company');
  const switcher = <Tabs items={TARGETS} value={target} onChange={setTarget} label="보는 기준" />;
  return target === 'user' ? <UserSection data={data} switcher={switcher} /> : <CompanySection data={data} switcher={switcher} />;
}

// 사용량현황의 [세금계산서] 탭. period = { date_from, date_to, customer }, onLoading(bool) · onExcel(함수 | null) 로 머리글 · 리본에 알린다.
export default function TaxInvoiceUsageView({ period, onLoading, onExcel }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const requestRef = useRef(0);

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
  useEffect(() => { onLoading?.(loading); }, [loading, onLoading]);
  useEffect(() => () => { requestRef.current += 1; onLoading?.(false); }, [onLoading]);   // 탭을 바꾸면 늦게 온 응답은 버린다

  // 엑셀: 월별 요약 + 회사별 + 사용자별 (화면과 같은 말)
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
      월: monthLabel(row.month), '이용료(원)': toNumber(row.fee),
      '지난달 대비(원)': index ? toNumber(row.fee) - toNumber(data.trend[index - 1].fee) : '',
      '이용 회사': row.companies, 정발행: row.issued, 수정발행: row.canceled, '접수 후 실패': row.failed, '이용 건수': row.count, '발행 처리 중': row.pending,
    })), '월별 요약');
    const sheetRows = data.companies.map((row) => ({
      회사: row.companyname, 코드: row.companyid, 구분: row.platform ? '모스코' : '고객사', 상태: row.status, '인증서 만료일': certText(row),
      ...Object.fromEntries(data.months.map((month, index) => [`${monthLabel(month)} 이용료`, toNumber(row.fees[index])])),
      '이용 건수': row.total_count, '합계(원)': toNumber(row.total_fee),
    }));
    if (sheetRows.length) {
      sheetRows.push({ 회사: '합계', ...Object.fromEntries(data.months.map((month, index) => [`${monthLabel(month)} 이용료`, data.companies.reduce((sum, row) => sum + toNumber(row.fees[index]), 0)])),
        '이용 건수': data.companies.reduce((sum, row) => sum + row.total_count, 0), '합계(원)': data.companies.reduce((sum, row) => sum + toNumber(row.total_fee), 0) });
    }
    addSheet(sheetRows, '회사별');
    addSheet((data.users || []).map((row) => ({
      회사: row.companyname, 코드: row.companyid, 구분: row.platform ? '모스코' : '고객사', 사용자: row.username, 이메일: row.email, 부서: row.team, 직급: row.position,
      정발행: row.issued, 수정발행: row.canceled, '접수 후 실패': row.failed, '발행 처리 중': row.pending, '이용 건수': row.count,
      [`${data.base_month} 이용 건수`]: row.count_now, [`${data.base_month} 이용료(원)`]: row.fee_now, '이용료(원)': toNumber(row.fee),
    })), '사용자별');
    XLSX.writeFile(workbook, `사용량현황_세금계산서_${data.month_from.replace('-', '')}_${data.month_to.replace('-', '')}.xlsx`);
  }, [data]);
  useEffect(() => { onExcel?.(data ? exportExcel : null); }, [data, exportExcel, onExcel]);
  useEffect(() => () => onExcel?.(null), [onExcel]);

  const s = data?.summary;
  const baseMonth = data ? `${monthNo(data.base_month || data.month_to)}월` : '';

  return (
    <div className={classes.scroll}>
      {s ? <KpiGrid count={4}>
        <KpiCard palette={KPI_PALETTE.orange} icon={IconBuildingSkyscraper} label="이용 회사" basis={`${baseMonth} 기준 · 모스코 쪽 포함`} value={String(s.companies_now)} unit="곳" />
        <KpiCard palette={KPI_PALETTE.slate} icon={IconFileInvoice} label="이용 건수" basis={`${baseMonth} · 고객사는 충전금 차감일 기준`} value={amount(s.count_now)} unit="건" />
        <KpiCard palette={KPI_PALETTE.blue} icon={IconCoin} label={`${baseMonth} 이용료`} basis="충전금에서 차감 · 부가세 별도" value={amount(s.fee_now)} />
        <KpiCard palette={KPI_PALETTE.amber} icon={IconCalendarStats} label="누적 이용료" basis={`${dot(data.month_from)} ~ ${dot(data.base_month || data.month_to)}`} value={amount(s.period_fee)} />
      </KpiGrid> : <Empty loading={loading} />}

      {data && <>
        <Section title="월별 요약" sub="모스코 쪽은 이용료 없이 건수만 더합니다">
          <SummaryTable data={data} />
        </Section>
        <UsageBreakdown data={data} />
      </>}
    </div>
  );
}
