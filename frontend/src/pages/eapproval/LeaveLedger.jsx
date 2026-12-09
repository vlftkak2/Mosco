// 연차관리 (메뉴: 인사 › 연차관리, 권한 EAPPROVAL_LEAVE_LEDGER) — 직원별 연차를 급여대장과 같은 모양으로 한눈에 본다.
// 위: ‹ 2026년 연차관리 › 로 한 해씩 + 합계 요약
// 아래: 검색 · 재직구분 · 부서별 집계 / 표(사원번호 · 사원명 왼쪽 고정, 머리 누르면 정렬, 오른쪽 끝 끌면 너비 조절)
//   부여 · 소진(사용 · 결재중) · 잔여 · 사용률 · 월별 사용(1~12월)
// 연차에서 빼는 휴가(연차 · 반차 · 반반차)만, 휴가가 속한 해는 시작일 기준 (나의 휴가와 같은 규칙). 월별은 승인된 휴가를 평일 기준으로 달에 나눈 값.
// 사원명을 누르면 그 해 승인된 휴가 내역 → [승인 취소] (사유 필수, 연차가 되돌아가고 직원 문서는 반려로 바뀐다)
// 서버: backend/services/eapproval/EApproval.py (leave_ledger)
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Box, Modal, Text, Textarea } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import usePageReactivated from '../../components/common/usePageReactivated';
import { ColumnResizeHandle, pickerClasses, useResizableColumns } from '../../components/common/PickerModal';
import { apiErrorMessage } from '../../utils/apiError';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/User.module.css';
import pc from '../../styles/pages/Payroll.module.css';
import ea from '../../styles/pages/EApproval.module.css';   // 관리자 반려 창과 같은 모양
import { authConfig, kstToday } from '../payroll/payrollCommon';

const STATUS_LABELS = { ACTIVE: '재직', RETIRED: '퇴사' };
const FIXED_COLUMNS = [   // 왼쪽 고정
  { key: 'empno', label: '사원번호', width: 86 },
  { key: 'username', label: '사원명', width: 80 },
];
const INFO_COLUMNS = [
  { key: 'team', label: '부서', width: 96 },
  { key: 'position', label: '직급', width: 64 },
  { key: 'hiredate', label: '입사일', width: 92 },
  { key: 'status', label: '재직여부', width: 72, format: (v) => STATUS_LABELS[v] || '' },
];
const GRANTED = { key: 'granted', label: '부여', width: 70, days: true };
const SPENT = [   // 소진
  { key: 'used', label: '사용', width: 70, days: true },
  { key: 'pending', label: '결재중', width: 72, days: true },
];
const AFTER = [
  { key: 'remain', label: '잔여', width: 70, days: true },
  { key: 'rate', label: '사용률', width: 74, days: true },
];
const MONTH_COLUMNS = Array.from({ length: 12 }, (_, i) => ({ key: `m${i + 1}`, label: `${i + 1}월`, width: 58, days: true }));
const ALL_COLUMNS = [...FIXED_COLUMNS, ...INFO_COLUMNS, GRANTED, ...SPENT, ...AFTER, ...MONTH_COLUMNS];
const SUM_KEYS = [GRANTED, ...SPENT, AFTER[0], ...MONTH_COLUMNS].map((c) => c.key);   // 사용률은 더하지 않고 합계로 다시 계산
const DAY_KEYS = ALL_COLUMNS.filter((c) => c.days).map((c) => c.key);

const rateOf = (row) => (row.granted > 0 ? Math.round((row.used / row.granted) * 100) : 0);
const addUp = (rows) => {
  const sum = Object.fromEntries(SUM_KEYS.map((key) => [key, rows.reduce((s, row) => s + Number(row[key] || 0), 0)]));
  return { ...sum, rate: rateOf(sum) };
};
const days = (value) => Number(value || 0).toLocaleString('ko-KR', { maximumFractionDigits: 2 });
const cellText = (column, row) => (column.format ? column.format(row[column.key]) : row[column.key] ?? '');

const period = (leave) => `${leave.date_from}${leave.date_to !== leave.date_from ? ` ~ ${leave.date_to}` : ''}${leave.time_from ? ` ${leave.time_from}~${leave.time_to}` : ''}`;

// 직원 한 명의 승인된 휴가 + 승인 취소
function LeaveDocs({ person, year, onClose, onCanceled }) {
  const [items, setItems] = useState(null);
  const [target, setTarget] = useState(null);   // 취소할 휴가
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try {
      const { data } = await axios.get('/api/eapproval/leave-ledger/docs', { ...authConfig(), params: { email: person.useremail, year } });
      setItems(data.items);
    } catch (error) {
      notifications.show({ title: '휴가 내역 조회 실패', message: apiErrorMessage(error, '휴가 내역을 불러오지 못했습니다.'), color: 'red' });
      onClose();
    }
  }, [onClose, person.useremail, year]);
  useEffect(() => { void load(); }, [load]);
  const cancel = async () => {
    setBusy(true);
    try {
      await axios.post(`/api/eapproval/leave-ledger/docs/${target.docno}/cancel`, { comment: reason }, authConfig());
      notifications.show({ title: '승인 취소 완료', message: `${person.username} 님의 휴가 승인을 취소했습니다.`, color: 'teal' });
      setTarget(null);
      onCanceled();
      await load();
    } catch (error) {
      notifications.show({ title: '승인 취소 실패', message: apiErrorMessage(error, '휴가 승인을 취소하지 못했습니다.'), color: 'red' });
    } finally { setBusy(false); }
  };
  return <Modal opened onClose={() => { if (!busy) onClose(); }} centered size={target ? 420 : 600} withCloseButton={false} padding={0} radius={16} returnFocus={false}
    overlayProps={{ backgroundOpacity: 0.2 }} closeOnEscape={!busy} closeOnClickOutside={!busy} classNames={{ content: ea.pmContent }}>
    <div className={ea.pmTop}>
      <h2>{target ? '휴가 승인을 취소할까요?' : `${year}년 승인된 휴가`}</h2>
      <span className={ea.pmTarget}>{target ? `${person.username} · ${target.kind_label} ${period(target)}` : person.username}</span>
      {target && <p>{target.deduct ? `연차 ${days(target.days)}일이 되돌아가고, ` : ''}직원의 보낸문서함에 반려로 표시됩니다.</p>}
    </div>
    <div className={ea.pmBody}>
      {target ? <>
        <div className={ea.pmLabel}>취소 사유 <i>*</i></div>
        <Textarea autosize minRows={3} maxRows={6} maxLength={400} data-autofocus value={reason} aria-label="취소 사유" placeholder="예: 일정이 바뀌어 출근했습니다."
          onChange={(event) => setReason(event.currentTarget.value)} />
      </> : <div style={{ maxHeight: 360, overflow: 'auto' }}><table className={pc.grid} style={{ width: '100%' }}>
        <colgroup><col style={{ width: 84 }} /><col /><col style={{ width: 60 }} /><col style={{ width: 78 }} /><col style={{ width: 84 }} /></colgroup>
        <thead><tr><th>휴가 종류</th><th>기간</th><th>일수</th><th>연차 차감</th><th>처리</th></tr></thead>
        <tbody>
          {(items || []).map((leave) => <tr key={leave.docno} title={leave.docno}>
            <td className={pc.center}>{leave.kind_label}</td><td className={pc.center}>{period(leave)}</td><td className={pc.num}>{days(leave.days)}</td>
            <td className={pc.center}>{leave.deduct ? '차감' : '-'}</td>
            <td className={pc.center}><button type="button" className={pc.linkBtn} onClick={() => { setReason(''); setTarget(leave); }}>승인 취소</button></td>
          </tr>)}
          {!items?.length && <tr><td colSpan={5} className={pc.emptyCell}>{items ? '승인된 휴가가 없습니다.' : '조회 중...'}</td></tr>}
        </tbody>
      </table></div>}
    </div>
    <div className={ea.pmActions}>
      <button type="button" className={ea.pmCancel} style={target ? undefined : { gridColumn: '1 / -1' }} onClick={() => (target ? setTarget(null) : onClose())} disabled={busy}>{target ? '돌아가기' : '닫기'}</button>
      {target && <button type="button" className={ea.pmConfirm} onClick={cancel} disabled={busy || !reason.trim()}>{busy && <span className={ea.pmSpinner} aria-hidden="true" />}승인 취소</button>}
    </div>
  </Modal>;
}

export default function LeaveLedger() {
  const thisYear = Number(kstToday().slice(0, 4));
  const [year, setYear] = useState(thisYear);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [status, setStatus] = useState('');   // '' 전체 · ACTIVE 재직 · RETIRED 퇴사
  const [byTeam, setByTeam] = useState(false);
  const [sort, setSort] = useState({ key: '', dir: 1 });
  const [person, setPerson] = useState(null);   // 휴가 내역을 연 직원
  const closePerson = useCallback(() => setPerson(null), []);
  const seq = useRef(0);

  const load = useCallback(async (targetYear) => {
    const my = ++seq.current;
    setLoading(true);
    try {
      const { data: result } = await axios.get('/api/eapproval/leave-ledger', { ...authConfig(), params: { year: targetYear } });
      if (my === seq.current) setData(result);
    } catch (error) {
      if (my === seq.current) notifications.show({ title: '연차관리 조회 실패', message: apiErrorMessage(error, '연차관리를 불러오지 못했습니다.'), color: 'red' });
    } finally { if (my === seq.current) setLoading(false); }
  }, []);
  const yearRef = useRef(year);
  yearRef.current = year;
  const reload = useCallback(() => { void load(yearRef.current); }, [load]);
  useEffect(() => { void load(thisYear); }, [load]); // eslint-disable-line react-hooks/exhaustive-deps
  usePageReactivated(reload);
  const changeYear = (value) => {
    const next = Number(value);
    if (!next || next < 2000 || next > 2100) return;
    setYear(next);
    void load(next);
  };
  const yearOptions = useMemo(() => {
    const list = Array.from({ length: 8 }, (_, i) => thisYear + 1 - i);
    return list.includes(year) ? list : [...list, year].sort((a, b) => b - a);
  }, [thisYear, year]);
  const title = `${year}년 연차관리`;

  const items = useMemo(() => (data?.items || []).map((row) => ({ ...row, rate: rateOf(row) })), [data]);
  const cols = useResizableColumns(ALL_COLUMNS);
  // 재직구분 · 검색 · 정렬
  const rows = useMemo(() => {
    const q = keyword.trim().toLowerCase();
    const found = items.filter((r) => (!status || r.status === status)
      && (!q || [r.username, r.empno, r.team, r.position].some((v) => String(v || '').toLowerCase().includes(q))));
    if (!sort.key) return found;
    const numeric = DAY_KEYS.includes(sort.key);
    return [...found].sort((a, b) => (numeric ? (Number(a[sort.key] || 0) - Number(b[sort.key] || 0))
      : String(a[sort.key] ?? '').localeCompare(String(b[sort.key] ?? ''), 'ko', { numeric: true })) * sort.dir);
  }, [items, keyword, status, sort]);
  const total = useMemo(() => addUp(rows), [rows]);
  const unregistered = rows.filter((r) => !r.registered).length;

  // 줄: 직원 줄 (+ 부서별 집계면 부서마다 소계)
  const lines = useMemo(() => {
    if (!byTeam) return rows.map((row) => ({ type: 'row', row }));
    const groups = new Map();
    rows.forEach((row) => { const key = row.team || '부서 미지정'; if (!groups.has(key)) groups.set(key, []); groups.get(key).push(row); });
    return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b, 'ko')).flatMap(([team, list]) => [
      ...list.map((row) => ({ type: 'row', row })),
      { type: 'sub', key: team, label: `${team} 소계`, count: list.length, row: addUp(list) },
    ]);
  }, [byTeam, rows]);

  const fixedColumns = FIXED_COLUMNS;
  const leftColumns = [...FIXED_COLUMNS, ...INFO_COLUMNS, GRANTED];
  const columns = ALL_COLUMNS;
  const tableWidth = columns.reduce((s, c) => s + cols.widthOf(c), 0);
  const stickyLeft = (i) => fixedColumns.slice(0, i).reduce((s, c) => s + cols.widthOf(c), 0);

  const toggleSort = (column) => {
    setSort((cur) => (cur.key !== column.key ? { key: column.key, dir: 1 } : cur.dir === 1 ? { key: column.key, dir: -1 } : { key: '', dir: 1 }));
  };

  // 엑셀 라이브러리는 [엑셀]을 누를 때 받는다 (급여대장과 같음)
  const exportExcel = async () => {
    if (!rows.length) return;
    let XLSX;
    try {
      const mod = await import('xlsx-js-style');
      XLSX = mod.default || mod;
    } catch {
      notifications.show({ title: '엑셀 저장 실패', message: '엑셀 기능을 불러오지 못했습니다. 네트워크를 확인한 뒤 다시 시도해 주세요.', color: 'red' });
      return;
    }
    const textCols = [...FIXED_COLUMNS, ...INFO_COLUMNS];
    const dayCols = [GRANTED, ...SPENT, ...AFTER, ...MONTH_COLUMNS];
    const groupOf = (c) => (SPENT.includes(c) ? '소진' : MONTH_COLUMNS.includes(c) ? '월별 사용' : '');
    const header1 = [...textCols.map((c) => c.label), ...dayCols.map((c) => groupOf(c) || c.label)];
    const header2 = [...textCols.map(() => ''), ...dayCols.map((c) => (groupOf(c) ? c.label : ''))];
    // 화면과 같게: 연차 미등록이면 부여 '미등록', 잔여 · 사용률은 빈칸
    const values = (row, person = false) => dayCols.map((c) => (person && !row.registered
      ? (c.key === 'granted' ? '미등록' : c.key === 'remain' || c.key === 'rate' ? '' : Number(row[c.key] || 0))
      : Number(row[c.key] || 0)));
    const blankText = textCols.map(() => '');
    const body = lines.map((line) => (line.type === 'sub'
      ? [`${line.label} (${line.count}명)`, ...blankText.slice(1), ...values(line.row)]
      : [...textCols.map((c) => cellText(c, line.row)), ...values(line.row, true)]));
    const sheet = XLSX.utils.aoa_to_sheet([[title], [], header1, header2, ...body, [`합계 (${rows.length}명)`, ...blankText.slice(1), ...values(total)]]);
    const dayStart = textCols.length;
    const rateCol = dayStart + dayCols.indexOf(AFTER[1]);
    Object.keys(sheet).forEach((ref) => {
      if (ref.startsWith('!')) return;
      const { r, c } = XLSX.utils.decode_cell(ref);
      if (r === 0) sheet[ref].s = { font: { bold: true, sz: 14 } };
      else if (r === 2 || r === 3) sheet[ref].s = { font: { bold: true }, fill: { fgColor: { rgb: 'F3F4F6' } }, alignment: { horizontal: 'center' } };
      else if (c >= dayStart && typeof sheet[ref].v === 'number') sheet[ref].z = c === rateCol ? '0"%"' : 'General';   // '#,##0.##' 는 엑셀에서 15. 처럼 점이 붙는다
    });
    sheet['!cols'] = header1.map((_, i) => ({ wch: i < dayStart ? 11 : 8 }));
    // 머리칸 병합: 묶음(소진 · 월별 사용)은 가로로, 나머지는 두 줄을 세로로
    const merges = [];
    header1.forEach((label, c) => {
      const group = header2[c] !== '';
      if (!group) merges.push({ s: { r: 2, c }, e: { r: 3, c } });
      else if (c === 0 || header1[c - 1] !== label || header2[c - 1] === '') {
        let end = c;
        while (end + 1 < header1.length && header1[end + 1] === label && header2[end + 1] !== '') end += 1;
        if (end > c) merges.push({ s: { r: 2, c }, e: { r: 2, c: end } });
      }
    });
    sheet['!merges'] = merges;
    const book = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(book, sheet, '연차관리');
    XLSX.writeFile(book, `연차관리_${year}.xlsx`);
  };

  useErpPageRibbon({ onSearch: reload, onExcel: rows.length ? exportExcel : undefined, showExcel: true });

  const head = (column, extra = {}) => {
    const fixedIndex = fixedColumns.findIndex((c) => c.key === column.key);
    const mark = sort.key === column.key ? (sort.dir === 1 ? ' ▲' : ' ▼') : '';
    return <th key={column.key} {...extra} onClick={() => toggleSort(column)} title="눌러서 정렬"
      className={`${pickerClasses.resizableHead} ${extra.className || ''} ${fixedIndex >= 0 ? pc.stickyCol : ''} ${pc.sortable}`}
      style={fixedIndex >= 0 ? { left: stickyLeft(fixedIndex), zIndex: 4 } : undefined}>
      {column.label}<span className={pc.sortMark}>{mark}</span><ColumnResizeHandle column={column} columns={cols} />
    </th>;
  };
  const fixedCell = (column, i, content, className = '') => <td key={column.key} className={`${pc.stickyCol} ${className}`} style={{ left: stickyLeft(i) }}>{content}</td>;
  // 날수 칸: 0 은 '-', 결재중은 주황, 잔여가 모자라면 빨강, 연차 미등록이면 부여 칸에 '미등록'
  const dayCells = (row, person = false) => [GRANTED, ...SPENT, ...AFTER, ...MONTH_COLUMNS].map((c) => {
    const value = Number(row[c.key] || 0);
    if (person && !row.registered) {   // 연차 미등록: 부여는 '미등록', 잔여 · 사용률은 기준이 없어 '-'
      if (c.key === 'granted') return <td key={c.key} className={`${pc.num} ${pc.lgMuted}`} title="휴가설정에서 이 직원의 연차 발생 일수를 등록해 주세요.">미등록</td>;
      if (c.key === 'remain' || c.key === 'rate') return <td key={c.key} className={`${pc.num} ${pc.lgMuted}`}>-</td>;
    }
    if (c.key === 'rate') return <td key={c.key} className={pc.num}>{value}%</td>;
    const cls = c.key === 'pending' && value ? pc.lgPending : c.key === 'remain' && value < 0 ? pc.closedText : c.key === 'remain' ? pc.lgStrong : '';
    return <td key={c.key} className={`${pc.num} ${cls}`}>{value || c.key === 'remain' ? days(value) : '-'}</td>;
  });

  return <Box className={`${simpleTheme.simple} ${simpleTheme.noIcons} ${sharedClasses.pageShell} ${classes.page}`}>
    <Box component="nav" className={classes.breadcrumb}>
      <Text component="span" className={classes.breadcrumbParent}>인사</Text>
      <Text component="span" className={classes.breadcrumbChevron}>›</Text>
      <Text component="span" className={classes.breadcrumbCurrent}>연차관리</Text>
    </Box>

    <section className={pc.monthCard}>
      <div className={pc.monthTop}>
        <div className={pc.monthNav}>
          <button type="button" className={pc.navBtn} onClick={() => changeYear(year - 1)} aria-label="이전 해">‹</button>
          <label className={pc.monthPick}>
            <span>{title}</span>
            <select value={year} onChange={(event) => changeYear(event.currentTarget.value)} aria-label="귀속년도">
              {yearOptions.map((y) => <option key={y} value={y}>{y}년</option>)}
            </select>
          </label>
          <button type="button" className={pc.navBtn} onClick={() => changeYear(year + 1)} aria-label="다음 해">›</button>
        </div>
      </div>
      <dl className={pc.kpis}>
        <div><dt>인원</dt><dd>{rows.length}<small>명</small>{unregistered > 0 && <em>연차 미등록 {unregistered}명</em>}</dd></div>
        <div><dt>부여 합계</dt><dd>{days(total.granted)}<small>일</small></dd></div>
        <div><dt>사용 합계</dt><dd>{days(total.used)}<small>일</small>{total.pending > 0 && <em className={pc.lgPending}>결재중 {days(total.pending)}일</em>}</dd></div>
        <div><dt>잔여 합계</dt><dd>{days(total.remain)}<small>일</small></dd></div>
        <div className={pc.kpiNet}><dt>평균 사용률</dt><dd>{total.rate}<small>%</small></dd></div>
      </dl>
    </section>

    <div className={pc.ledgerPane}>
      <div className={pc.ledgerHead}>
        <input className={`${pc.filterInput} ${pc.search}`} placeholder="이름 · 사원번호 · 부서 · 직급 검색" value={keyword} onChange={(event) => setKeyword(event.currentTarget.value)} aria-label="검색" />
        <select className={pc.filterInput} value={status} onChange={(event) => setStatus(event.currentTarget.value)} aria-label="재직구분">
          <option value="">재직구분 전체</option>
          <option value="ACTIVE">재직</option>
          <option value="RETIRED">퇴사</option>
        </select>
        <label className={pc.check}><input type="checkbox" checked={byTeam} onChange={(event) => setByTeam(event.currentTarget.checked)} />부서별 집계</label>
        <span className={pc.lgHint} title="연차·반차·반반차를 휴가 시작일 기준으로 집계하며, 월별 사용에는 승인된 휴가만 반영됩니다.">연차·반차·반반차를 휴가 시작일 기준으로 집계하며, 월별 사용에는 승인된 휴가만 반영됩니다.</span>
      </div>
      <div className={`${pc.gridWrap} ${pc.fadeIn}`} key={`year:${year}`}>
        <table className={`${pc.grid} ${pc.ledgerGrid}`} style={{ width: `max(100%, ${tableWidth}px)` }}>
          <colgroup>{columns.map((c) => <col key={c.key} data-column-key={c.key} style={{ width: cols.widthOf(c) }} />)}</colgroup>
          <thead>
            <tr>
              {leftColumns.map((c) => head(c, { rowSpan: 2 }))}
              <th colSpan={SPENT.length} className={pc.groupDed}>소진</th>
              {AFTER.map((c) => head(c, { rowSpan: 2 }))}
              <th colSpan={MONTH_COLUMNS.length} className={pc.groupPay}>월별 사용</th>
            </tr>
            <tr>
              {SPENT.map((c) => head(c, { className: pc.groupDed }))}
              {MONTH_COLUMNS.map((c) => head(c, { className: pc.groupPay }))}
            </tr>
          </thead>
          <tbody>
            {lines.map((line) => (line.type === 'sub'
              ? <tr key={`sub:${line.key}`} className={pc.subtotal}>
                {fixedColumns.map((c, i) => fixedCell(c, i, i === 0 ? line.label : `${line.count}명`, i ? pc.center : pc.nowrapCell))}
                <td colSpan={INFO_COLUMNS.length} />{dayCells(line.row)}
              </tr>
              : <tr key={line.row.useremail} className={line.row.status === 'RETIRED' ? `${pc.faded} ${pc.lgRetired}` : ''} title={line.row.status === 'RETIRED' ? `퇴사일 ${line.row.retiredate}` : undefined}>
                {fixedColumns.map((c, i) => fixedCell(c, i, c.key === 'username' ? <button type="button" className={pc.linkBtn} title="승인된 휴가 보기 · 승인 취소" onClick={() => setPerson(line.row)}>{line.row.username}</button> : line.row[c.key], pc.center))}
                {INFO_COLUMNS.map((c) => <td key={c.key} className={pc.center} title={String(cellText(c, line.row))}>{cellText(c, line.row)}</td>)}
                {dayCells(line.row, true)}
              </tr>))}
            {!rows.length && <tr><td colSpan={columns.length} className={pc.emptyCell}>
              {loading ? '조회 중...' : keyword || status ? '검색 결과가 없습니다.' : `${year}년에 재직한 직원이 없습니다.`}
            </td></tr>}
          </tbody>
          {rows.length > 0 && <tfoot><tr>
            {fixedColumns.map((c, i) => fixedCell(c, i, i === 0 ? '합계' : `${rows.length}명`, i ? pc.center : pc.nowrapCell))}
            <td colSpan={INFO_COLUMNS.length} />{dayCells(total)}
          </tr></tfoot>}
        </table>
      </div>
    </div>
    {person && <LeaveDocs person={person} year={year} onClose={closePerson} onCanceled={reload} />}
  </Box>;
}
