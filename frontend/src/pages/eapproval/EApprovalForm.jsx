// 결재설정 · 휴가설정 (메뉴권한: 결재설정 = EAPPROVAL_FORM · CONTROL_MANAGEMENT, 휴가설정 = EAPPROVAL_LEAVE_SETTING) — 양식 사용 여부 · 양식별 기본 결재선(고정) · 휴가 시간 · 직원별 연차 발생 일수
// 결재설정의 [결재 · 통제] 탭 = 위 승인 통제(메뉴권한 '승인 통제' · 통제 대상 · 금액 조건 · 여신 · 대상별 결재선) · 아래 전자결재 양식 — 전자결재 결재선과
// 통제 결재선을 한 메뉴에서 관리한다. 탭마다 권한이 따로라, 한쪽 권한만 있으면 그 탭만 보인다.
// 양식 추가 · 입력칸 수정은 양식관리 화면 (EApprovalFormManage.jsx)
// 서버: backend/services/eapproval/EApproval.py (admin_settings · save_admin), 통제: backend/services/control/Approval.py
import { memo, useCallback, useContext, useEffect, useEffectEvent, useMemo, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import axios from 'axios';
import { Box, Group, Loader, Modal, NumberInput, Pagination, Paper, Select, Switch, Text, TextInput, Textarea } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconBan, IconUserCheck } from '@tabler/icons-react';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import ErpDateInput from '../../components/common/ErpDateInput';
import { ColumnResizeHandle, pickerClasses, useResizableColumns } from '../../components/common/PickerModal';
import usePageReactivated from '../../components/common/usePageReactivated';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/InboundRegister.module.css';
import own from '../../styles/pages/ControlManagement.module.css';
import ea from '../../styles/pages/EApproval.module.css';
import { apiErrorMessage } from '../../utils/apiError';
import { yearKST } from '../../utils/dateFormat';
import { MenuAccessContext } from '../../components/layout/MainLayout';
import { ControlSettingsTab } from '../system/ControlManagement';

const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const errorText = (error, fallback = '처리하지 못했습니다.') => apiErrorMessage(error, fallback);
const num = (value) => (value === null || value === undefined ? '-' : Number(value).toLocaleString('ko-KR', { maximumFractionDigits: 2 }));
const THIS_YEAR = yearKST();
// 시간 고르기: 30분 단위 (06:00 ~ 23:30)
const TIME_OPTIONS = Array.from({ length: 36 }, (_, i) => { const m = 360 + i * 30; return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`; });
const toMin = (t) => { const [h, m] = String(t || '0:0').split(':').map(Number); return h * 60 + m; };
const fromMin = (m) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
const duration = (slot) => {
  const d = toMin(slot.to) - toMin(slot.from);
  return `${Math.floor(d / 60) ? `${Math.floor(d / 60)}시간` : ''}${d % 60 ? ` ${d % 60}분` : ''}`.trim();
};
// 겹치는 시간대 번호
const overlaps = (slots) => {
  const bad = new Set();
  slots.forEach((a, i) => slots.forEach((b, j) => { if (i < j && toMin(a.from) < toMin(b.to) && toMin(b.from) < toMin(a.to)) { bad.add(i); bad.add(j); } }));
  return bad;
};
// 다음 시간대: 마지막 시간대 끝부터 2시간
const nextSlot = (slots) => {
  const start = slots.length ? Math.min(toMin(slots[slots.length - 1].to), 21 * 60) : 9 * 60;
  return { from: fromMin(start), to: fromMin(Math.min(start + 120, 23 * 60 + 30)) };
};
// 시간 막대: 07:00 ~ 21:00 위에 시간대를 그린다
const BAR_START = 7 * 60;
const BAR_END = 21 * 60;
const barPos = (t) => Math.max(0, Math.min(100, ((toMin(t) - BAR_START) / (BAR_END - BAR_START)) * 100));
function TimeBar({ slots, kind }) {
  return <div className={ea.timeBarWrap} aria-hidden="true">
    <div className={ea.timeBar}>
      {[9, 12, 15, 18].map((h) => <span key={h} className={ea.timeTick} style={{ left: `${barPos(`${h}:00`)}%` }} />)}
      {slots.map((s, i) => (toMin(s.from) < toMin(s.to) ? <span key={i} className={`${ea.timeBlock} ${ea[`timeBlock_${kind}`]}`}
        style={{ left: `${barPos(s.from)}%`, width: `${barPos(s.to) - barPos(s.from)}%` }} title={`${s.from} ~ ${s.to}`}>{kind === 'QUARTER' ? i + 1 : ''}</span> : null))}
    </div>
    <div className={ea.timeScale}>{[9, 12, 15, 18].map((h) => <span key={h} style={{ left: `${barPos(`${h}:00`)}%` }}>{h}시</span>)}</div>
  </div>;
}
const TIME_ROWS = [['HALF_AM', '오전반차', '0.5일'], ['HALF_PM', '오후반차', '0.5일'], ['QUARTER', '반반차', '0.25일']];

const kstTime = (value) => {
  if (!value) return '';
  const d = new Date(value);
  const p = Object.fromEntries(new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
    .formatToParts(d).map((x) => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day} ${p.hour === '24' ? '00' : p.hour}:${p.minute}`;
};

// 칸 너비를 끌어서 바꾸는 표 (머리글 오른쪽 끝 손잡이 · 두 번 누르면 원래대로)
const alignOf = (column) => (column.align === 'right' ? own.num : column.align === 'center' ? own.center : '');
function GridTable({ columns, className, children }) {
  const cols = useResizableColumns(columns);
  return <table className={className} style={{ width: `max(100%, ${cols.tableWidth}px)`, maxWidth: 'none' }}>
    <colgroup>{columns.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: cols.widthOf(column) }} />)}</colgroup>
    <thead><tr>{columns.map((column) => <th key={column.key} className={`${pickerClasses.resizableHead} ${alignOf(column)}`}>
      {column.label}<ColumnResizeHandle column={column} columns={cols} />
    </th>)}</tr></thead>
    <tbody>{children}</tbody>
  </table>;
}
const FORM_COLUMNS = [
  { key: 'form', label: '양식', width: 150, minWidth: 100 },
  { key: 'use', label: '사용', width: 100, minWidth: 70 },
  { key: 'line', label: '결재선 (순서대로 결재)', width: 780, minWidth: 240 },
];
const LEAVE_COLUMNS = [
  { key: 'name', label: '이름', width: 120, minWidth: 80 },
  { key: 'team', label: '부서 · 직급', width: 220, minWidth: 100 },
  { key: 'hire', label: '입사일', width: 120, minWidth: 90, align: 'center' },
  { key: 'granted', label: '발생(일)', width: 110, minWidth: 90, align: 'right' },
  { key: 'used', label: '사용', width: 90, minWidth: 60, align: 'right' },
  { key: 'pending', label: '진행중', width: 90, minWidth: 60, align: 'right' },
  { key: 'remain', label: '잔여', width: 90, minWidth: 60, align: 'right' },
];
const PENDING_COLUMNS = [
  { key: 'state', label: '상태', width: 92, minWidth: 70, align: 'center' },
  { key: 'docno', label: '문서번호', width: 124, minWidth: 90 },
  { key: 'form', label: '양식', width: 70, minWidth: 56, align: 'center' },
  { key: 'writer', label: '신청자', width: 84, minWidth: 64, align: 'center' },
  { key: 'title', label: '제목', width: 220, minWidth: 100 },
  { key: 'line', label: '결재선', width: 240, minWidth: 120 },
  { key: 'submitted', label: '신청일시', width: 136, minWidth: 100, align: 'center' },
  { key: 'change', label: '결재자 변경', width: 104, minWidth: 90, align: 'center' },
  { key: 'reject', label: '반려', width: 76, minWidth: 64, align: 'center' },
];

// ── 진행 문서: 결재중 문서 · 결재할 수 없는 결재자(사용 중지 · 권한 없음) → 결재자 변경 · 관리자 반려 ──
const PENDING_HINT = {
  blocked: '현재 결재자가 사용중지 상태이거나 전자결재 권한이 없어 결재가 진행되지 않는 문서입니다.',
  warn: '현재는 진행 중이지만, 다음 단계 결재자가 사용중지 상태이거나 전자결재 권한이 없어 해당 단계에서 멈출 문서입니다.',
};
const PENDING_FORMS = [{ value: '', label: '전체 양식' }, { value: 'LEAVE', label: '휴가신청서' }, { value: 'TRIP', label: '출장신청서' }, { value: 'REPORT', label: '업무보고서' }];
const PAGE_SIZE = 30;
// 진행 문서 두 갈래: 전자결재 문서 / 통제 승인요청 — 서버가 같은 모양으로 돌려줘 표 · 결재자 변경 · 관리자 반려 창을 같이 쓴다
const relabel = (columns, labels, widths = {}) => columns.map((column) => (labels[column.key] || widths[column.key]
  ? { ...column, label: labels[column.key] || column.label, ...(widths[column.key] ? { width: widths[column.key] } : {}) } : column));
const PENDING_KINDS = {
  doc: {
    url: '/api/eapproval/admin/pending', filterKey: 'formcode', filterOptions: PENDING_FORMS, filterLabel: '양식',
    changeUrl: (no) => `/api/eapproval/admin/docs/${no}/approver`, rejectUrl: (no) => `/api/eapproval/admin/docs/${no}/reject`,
    rejectBody: (reason) => ({ comment: reason }), event: 'eapproval-changed', columns: PENDING_COLUMNS,
    head: '결재자가 사용중지되었거나 전자결재 권한이 없어 멈춘 문서는 결재자를 변경하거나 반려할 수 있습니다.',
    search: '문서번호, 제목, 신청자 검색', unit: '문서', empty: '진행 중인 문서가 없습니다.', emptySearched: '조건에 맞는 문서가 없습니다.',
    hint: PENDING_HINT, changeHint: '이 문서에만 적용되며 양식의 기본 결재선은 그대로입니다.',
    rejectTitle: '문서를 반려할까요?', rejectText: <>결재가 종료되며, 신청자는 보낸문서함에서<br />다시 작성할 수 있습니다.</>,
  },
  control: {
    url: '/api/control/admin/pending', filterKey: 'target', filterLabel: '구분',
    filterOptions: [{ value: '', label: '전체 구분' }, { value: 'CUSTOMER', label: '거래처' }, { value: 'INBOUND', label: '매입' }, { value: 'INBOUND_RETURN', label: '매입반품' },
      { value: 'OUTBOUND', label: '매출' }, { value: 'OUTBOUND_RETURN', label: '매출반품' }, { value: 'RECEIPT_PAYMENT', label: '수금/지급' }],
    changeUrl: (no) => `/api/control/requests/${no}/change-approver`, rejectUrl: (no) => `/api/control/requests/${no}/force-reject`,
    rejectBody: (reason) => ({ reason }), event: 'approval-changed',
    columns: relabel(PENDING_COLUMNS, { docno: '요청번호', form: '구분', title: '내용' }, { form: 120, title: 200 }),
    head: '결재자 계정이 사용중지되어 진행이 멈춘 통제 요청은 결재자를 변경하거나 반려할 수 있습니다.',
    search: '요청번호, 거래처, 요청자 검색', unit: '요청', empty: '진행 중인 통제 요청이 없습니다.', emptySearched: '조건에 맞는 통제 요청이 없습니다.',
    hint: { blocked: '현재 결재자가 사용중지 상태여서 결재가 진행되지 않는 요청입니다.', warn: '현재는 진행 중이지만, 다음 단계 결재자가 사용중지 상태여서 해당 단계에서 멈출 요청입니다.' },
    changeHint: '이 요청에만 적용되며 통제 결재선은 그대로입니다.',
    rejectTitle: '요청을 반려할까요?', rejectText: <>요청이 종료되며 저장되지 않습니다.<br />요청자는 보낸문서함에서 결과를 확인할 수 있습니다.</>,
  },
};
function PendingTab({ reloadKey, kind = 'doc' }) {
  const cfg = PENDING_KINDS[kind] || PENDING_KINDS.doc;
  const me = String(localStorage.getItem('user_email') || '').toLowerCase();
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState(false);
  const [filters, setFilters] = useState({ date_from: '', date_to: '', formcode: '', q: '' });   // 입력 중
  const [query, setQuery] = useState(filters);                                                  // 조회한 조건
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [change, setChange] = useState(null);   // { doc, step, approver }
  const [reject, setReject] = useState(null);   // { doc, reason }
  const seq = useRef(0);   // 늦게 도착한 이전 조회 결과는 버린다
  const load = useCallback(async (targetPage, cond) => {
    const mySeq = ++seq.current;
    setLoading(true);
    try {
      const params = { page: targetPage, page_size: PAGE_SIZE, q: cond.q.trim(), [cfg.filterKey]: cond.formcode };
      if (cond.date_from) params.date_from = cond.date_from;
      if (cond.date_to) params.date_to = cond.date_to;
      const { data: result } = await axios.get(cfg.url, { ...authConfig(), params });
      if (mySeq !== seq.current) return;
      setData(result);
      setPage(targetPage);
    } catch (error) {
      if (mySeq === seq.current) notifications.show({ title: '진행 문서 조회 실패', message: errorText(error), color: 'red' });
    } finally { if (mySeq === seq.current) setLoading(false); }
  }, [cfg]);
  const runLoad = useEffectEvent((targetPage) => { void load(targetPage, query); });
  useEffect(() => { runLoad(1); }, [reloadKey, query]);
  const reload = () => load(page, query);

  // 결재자 변경 창: 단계를 정해서 열거나(결재선의 이름 클릭), 문제 있는 단계 → 지금 차례 순으로 미리 고른다
  const openChange = (doc, step) => {
    const target = step || doc.steps.find((x) => x.status === 'WAIT' && x.problem)?.step || doc.current_step;
    setChange({ doc, step: target, approver: null });
  };
  const saveChange = async () => {
    if (!change?.step || !change?.approver) return;
    setBusy(true);
    try {
      await axios.post(cfg.changeUrl(encodeURIComponent(change.doc.docno)), { step: change.step, approver: change.approver }, authConfig());
      notifications.show({ title: '결재자 변경 완료', message: `${change.doc.docno} 문서의 결재자를 변경했습니다.`, color: 'teal' });
      setChange(null);
      window.dispatchEvent(new Event(cfg.event));
      await reload();
    } catch (error) {
      notifications.show({ title: '결재자 변경 실패', message: errorText(error), color: 'red' });
    } finally { setBusy(false); }
  };
  const saveReject = async () => {
    if (!reject?.reason?.trim()) return;
    setBusy(true);
    try {
      await axios.post(cfg.rejectUrl(encodeURIComponent(reject.doc.docno)), cfg.rejectBody(reject.reason), authConfig());
      notifications.show({ title: '반려 완료', message: `${reject.doc.docno} 문서를 반려했습니다.`, color: 'teal' });
      setReject(null);
      window.dispatchEvent(new Event(cfg.event));
      await reload();
    } catch (error) {
      notifications.show({ title: '반려 실패', message: errorText(error), color: 'red' });
    } finally { setBusy(false); }
  };

  if (!data) return <div className={own.empty}><Loader size="sm" color="red" /></div>;
  const rows = data.docs;
  const searched = Boolean(query.q.trim() || query.formcode || query.date_from || query.date_to);
  const changeDoc = change?.doc;
  const taken = changeDoc ? changeDoc.steps.filter((x) => (x.status === 'WAIT' && x.step !== change.step) || x.status === 'APPROVED').map((x) => x.approver) : [];
  // 새 결재자: 신청자 · 이미 남은 단계 결재자 · 이미 승인한 결재자 · 관리자 본인은 고를 수 없다 (서버도 같은 규칙)
  const approverOptions = (data.approvers || []).filter((x) => x.email !== changeDoc?.writer && x.email !== me && !taken.includes(x.email))
    .map((x) => ({ value: x.email, label: `${x.name}${x.team ? ` · ${x.team}` : ''}${x.position ? ` ${x.position}` : ''}` }));
  const modalProps = { centered: true, size: 420, withCloseButton: false, padding: 0, radius: 16, returnFocus: false, overlayProps: { backgroundOpacity: 0.2 },
    closeOnEscape: !busy, closeOnClickOutside: !busy, classNames: { content: ea.pmContent } };

  return <section className={own.block}>
    <div className={own.blockHead}><h3>{kind === 'control' ? '진행 중인 통제 요청' : '진행 중인 문서'}</h3>
      <span>{cfg.head}</span></div>
    {/* 조회 조건: 신청일 · 양식 · 문서번호 / 제목 / 신청자 (Enter) */}
    <div className={ea.pendingBar}>
      <div className={own.period}>
        <ErpDateInput aria-label="신청일 시작" value={filters.date_from} onChange={(event) => { const next = { ...filters, date_from: event.currentTarget.value }; setFilters(next); setQuery(next); }} />
        <span>~</span>
        <ErpDateInput aria-label="신청일 끝" value={filters.date_to} onChange={(event) => { const next = { ...filters, date_to: event.currentTarget.value }; setFilters(next); setQuery(next); }} />
      </div>
      <Select className={own.smallSelect} data={cfg.filterOptions} value={filters.formcode} allowDeselect={false} aria-label={cfg.filterLabel} comboboxProps={{ width: 150, position: 'bottom-start' }}
        onChange={(value) => { const next = { ...filters, formcode: value || '' }; setFilters(next); setQuery(next); }} />
      <TextInput className={ea.pendingSearch} placeholder={cfg.search} value={filters.q}
        onChange={(event) => { const value = event.currentTarget.value; setFilters((current) => ({ ...current, q: value })); }}
        onKeyDown={(event) => { if (event.key === 'Enter') setQuery({ ...filters }); }} />
      {loading && <Loader size={12} color="red" />}
      {data.blocked_total > 0 && <span className={ea.pendingAlert}>결재가 멈춘 {cfg.unit} {data.blocked_total}건 · 빨간색 이름을 클릭하면 결재자를 변경할 수 있습니다.</span>}
    </div>
    <div className={own.tableWrap} style={{ maxWidth: 1180 }}>
      <GridTable columns={cfg.columns} className={own.table}>
          {rows.map((doc) => <tr key={doc.docno} className={doc.blocked ? ea.stuckRow : ''}>
            <td className={own.center}>{doc.blocked ? <span className={`${own.pill} ${own.no}`} title={cfg.hint.blocked}>결재 멈춤</span>
              : doc.warn ? <span className={`${own.pill} ${own.wait}`} title={cfg.hint.warn}>멈춤 예정</span> : <span className={`${own.pill} ${own.muted}`}>정상</span>}</td>
            <td className={own.mono}>{doc.docno}</td>
            <td className={own.center}>{doc.formname.replace(/신청서$/, '').replace(/보고서$/, '보고')}</td>
            <td className={own.center}>{doc.writer_name}</td>
            <td className={own.ellipsis} title={doc.title}>{doc.title}</td>
            <td className={own.ellipsis}>
              {doc.steps.map((x, i) => <span key={x.step}>{i > 0 && <i className={ea.lineMiniSep}>›</i>}
                {x.problem
                  ? <button type="button" className={`${ea.lineMini} ${ea.lineMiniBad}`} title={`${x.step}차 ${x.name} · ${x.problem}${(doc.writer || '').toLowerCase() === me ? '' : ' · 클릭하여 결재자 변경'}`}
                    onClick={() => { if ((doc.writer || '').toLowerCase() !== me) openChange(doc, x.step); }}>{x.name}</button>
                  : <span className={`${ea.lineMini} ${x.status === 'APPROVED' ? ea.lineMiniOk : ''} ${x.step === doc.current_step ? ea.lineMiniNow : ''}`} title={`${x.step}차 ${x.name}`}>{x.name}</span>}
              </span>)}
            </td>
            <td className={`${own.mono} ${own.center}`}>{kstTime(doc.submitted_at)}</td>
            {/* 본인이 올린 건은 결재자 변경 · 관리자 반려 X (서버도 막음 — 회수하거나 다른 관리자에게) */}
            <td className={own.center}>
              {(doc.writer || '').toLowerCase() === me ? <span className={own.cellNone} title="본인이 신청한 건은 다른 관리자가 처리할 수 있습니다">본인</span>
                : <button type="button" className={`${ea.rowBtn} ${doc.blocked ? ea.rowBtnPrimary : ''}`} onClick={() => openChange(doc)}>변경</button>}
            </td>
            <td className={own.center}>
              {(doc.writer || '').toLowerCase() === me ? <span className={own.cellNone}>—</span>
                : <button type="button" className={`${ea.rowBtn} ${ea.rowBtnDanger}`} onClick={() => setReject({ doc, reason: '' })}>반려</button>}
            </td>
          </tr>)}
          {!rows.length && <tr><td colSpan={cfg.columns.length} className={own.center} style={{ height: 110, color: 'var(--dk-tx-9aa3af, #9aa3af)' }}>
            {searched ? cfg.emptySearched : cfg.empty}</td></tr>}
      </GridTable>
    </div>
    {data.total > PAGE_SIZE && <div className={own.pager} style={{ maxWidth: 1180 }}>
      <Pagination size="sm" color="red" total={Math.ceil(data.total / PAGE_SIZE)} value={page} onChange={(next) => load(next, query)} />
    </div>}

    {/* 결재자 변경 (매입등록 확인 창과 같은 모양) */}
    <Modal opened={Boolean(change)} onClose={() => { if (!busy) setChange(null); }} {...modalProps}>
      {changeDoc && <>
        <div className={ea.pmTop}>
          <span className={ea.pmIcon} aria-hidden="true"><IconUserCheck size={24} stroke={1.8} /></span>
          <h2>결재자를 변경할까요?</h2>
          <span className={ea.pmTarget} title={changeDoc.title}>{changeDoc.docno}</span>
          <p>{changeDoc.title}</p>
        </div>
        <div className={ea.pmBody}>
          <div className={ea.pmLabel}>변경할 단계</div>
          <div className={ea.pmSteps} role="radiogroup" aria-label="변경할 단계">
            {changeDoc.steps.map((x) => {
              const done = x.status !== 'WAIT';
              return <button key={x.step} type="button" role="radio" aria-checked={change.step === x.step} disabled={done}
                className={`${ea.pmStep} ${change.step === x.step ? ea.pmStepOn : ''} ${x.problem ? ea.pmStepBad : ''}`}
                onClick={() => setChange((c) => ({ ...c, step: x.step, approver: null }))}>
                <em>{x.step}차</em><b>{x.name}</b>
                <span>{done ? '승인' : x.problem || (x.step === changeDoc.current_step ? '결재 차례' : '대기')}</span>
              </button>;
            })}
          </div>
          <div className={ea.pmLabel}>새 결재자</div>
          <Select classNames={{ input: ea.pmSelectInput, option: ea.pmSelectOption }} data={approverOptions} value={change.approver} searchable placeholder="직원 이름 검색" nothingFoundMessage="선택할 수 있는 직원이 없습니다"
            comboboxProps={{ withinPortal: true, zIndex: 400 }} onChange={(value) => setChange((c) => ({ ...c, approver: value }))} />
          <p className={ea.pmHint}>{cfg.changeHint}</p>
        </div>
        <div className={ea.pmActions}>
          <button type="button" className={ea.pmCancel} onClick={() => setChange(null)} disabled={busy}>취소</button>
          <button type="button" className={ea.pmConfirm} onClick={saveChange} disabled={busy || !change.step || !change.approver}>
            {busy && <span className={ea.pmSpinner} aria-hidden="true" />}변경
          </button>
        </div>
      </>}
    </Modal>

    {/* 관리자 반려 */}
    <Modal opened={Boolean(reject)} onClose={() => { if (!busy) setReject(null); }} {...modalProps}>
      {reject && <>
        <div className={ea.pmTop}>
          <span className={ea.pmIcon} aria-hidden="true"><IconBan size={24} stroke={1.8} /></span>
          <h2>{cfg.rejectTitle}</h2>
          <span className={ea.pmTarget} title={reject.doc.title}>{reject.doc.docno}</span>
          <p>{cfg.rejectText}</p>
        </div>
        <div className={ea.pmBody}>
          <div className={ea.pmLabel}>반려 사유 <i>*</i></div>
          <Textarea autosize minRows={3} maxRows={6} maxLength={400} data-autofocus value={reject.reason} placeholder="예: 결재자 퇴사로 결재를 진행할 수 없습니다. 다시 신청해 주세요."
            onChange={(event) => { const value = event.currentTarget.value; setReject((r) => ({ ...r, reason: value })); }} />
        </div>
        <div className={ea.pmActions}>
          <button type="button" className={ea.pmCancel} onClick={() => setReject(null)} disabled={busy}>취소</button>
          <button type="button" className={ea.pmConfirm} onClick={saveReject} disabled={busy || !reject.reason.trim()}>
            {busy && <span className={ea.pmSpinner} aria-hidden="true" />}반려
          </button>
        </div>
      </>}
    </Modal>
  </section>;
}

// 한 화면을 두 메뉴로 나눠 쓴다 (탭 → 메뉴 분리). 저장은 보고 있는 탭 부분만 보내므로 두 메뉴가 서로의 설정을 덮어쓰지 않는다.
//  결재 › 결재설정 (/EApprovalForm): [결재 · 통제] (승인 통제 위 · 전자결재 양식 아래 — 양식은 계속 늘어난다) / [진행 문서]
//  인사 › 휴가설정 (/LeaveSetting):  휴가 시간 / 연차 관리
const FORM_SCREENS = {
  approval: { group: '결재', title: '결재설정', tabs: [['lines', '결재 · 통제'], ['pending', '진행 문서']] },
  leave: { group: '인사', title: '휴가설정', tabs: [['times', '휴가 시간'], ['leave', '연차 관리']] },
};
// 예전 탭 주소(?tab=forms · ?tab=control)는 [결재 · 통제] 탭으로
const TAB_ALIAS = { forms: 'lines', control: 'lines' };
const formsKey = (forms) => JSON.stringify((forms || []).map((f) => [f.formcode, Boolean(f.useyn), f.line]));

export default function EApprovalForm({ screen = 'approval' }) {
  const base = FORM_SCREENS[screen] || FORM_SCREENS.approval;
  // 권한 (화면마다 — 0028): 결재설정 = 전자결재(EAPPROVAL_FORM: 양식 · 결재선 · [진행 문서]) · 승인 통제(CONTROL_MANAGEMENT),
  //  휴가설정 = EAPPROVAL_LEAVE_SETTING. 결재설정은 한쪽 권한만 있으면 그 구역만 보인다.
  const access = useContext(MenuAccessContext);
  const master = access.companyid === '001' && access.authority === 'MASTER';
  const canForm = master || (access.menuids || []).includes(screen === 'leave' ? 'EAPPROVAL_LEAVE_SETTING' : 'EAPPROVAL_FORM');
  const canControl = screen === 'approval' && (master || (access.menuids || []).includes('CONTROL_MANAGEMENT'));
  const view = useMemo(() => ({
    ...base, tabs: base.tabs.filter(([key]) => (key === 'lines' || key === 'pending' ? canForm || canControl : canForm)),
  }), [base, canControl, canForm]);
  const location = useLocation();
  const [tab, setTab] = useState(() => {
    const raw = new URLSearchParams(location.search).get('tab');
    const wanted = TAB_ALIAS[raw] || raw;
    return view.tabs.some(([key]) => key === wanted) ? wanted : view.tabs[0]?.[0];
  });
  const [controlKey, setControlKey] = useState(0);
  const controlSaveRef = useRef(null);
  const controlDirtyRef = useRef(false);
  const [pendingKey, setPendingKey] = useState(0);
  const [pendingKind, setPendingKind] = useState(() => (canForm ? 'doc' : 'control'));   // 진행 문서: 전자결재 / 통제 승인
  const [year, setYear] = useState(THIS_YEAR);
  const [data, setData] = useState(null);
  const [formsBase, setFormsBase] = useState('');   // 마지막으로 읽거나 저장한 양식 · 결재선 (바뀐 구역만 저장하려고)
  const [saving, setSaving] = useState(false);
  const load = useCallback(async (targetYear) => {
    try {
      const { data: result } = await axios.get('/api/eapproval/admin', { ...authConfig(), params: { year: targetYear } });
      setData(result);
      setFormsBase(formsKey(result.forms));
    } catch (error) {
      notifications.show({ title: '설정 조회 실패', message: errorText(error), color: 'red' });
    }
  }, []);
  // 양식·결재선 권한(EAPPROVAL_FORM)이 없으면(통제 설정만) 전자결재 설정은 읽지 않는다
  const runLoad = useEffectEvent((y) => { if (canForm) void load(y); });
  useEffect(() => { runLoad(year); }, [year]);
  usePageReactivated(() => { if (canForm) void load(year); });
  const formsDirty = Boolean(data) && formsKey(data.forms) !== formsBase;

  // 위 [저장]: [결재 · 통제] = 바뀐 구역만 (승인 통제 · 전자결재 양식 — 저장 경로가 달라 구역별로 결과를 알린다)
  const save = useCallback(async () => {
    if (saving || tab === 'pending') return;
    if (tab === 'lines') {
      const doForms = canForm && data && formsDirty;
      const doControl = canControl && controlDirtyRef.current;
      if (!doForms && !doControl) {
        notifications.show({ title: '변경 사항 없음', message: '저장할 변경 내용이 없습니다.', color: 'gray' });
        return;
      }
      setSaving(true);
      try {
        if (doControl) await controlSaveRef.current?.();   // 승인 통제: 그 구역이 저장하고 결과를 알린다
        if (doForms) {
          try {
            const { data: result } = await axios.put('/api/eapproval/admin',
              { forms: data.forms.map((f) => ({ formcode: f.formcode, useyn: f.useyn, line: f.line })) }, authConfig());
            setData(result);
            setFormsBase(formsKey(result.forms));
            notifications.show({ title: '저장 완료', message: '전자결재 양식의 사용 여부와 결재선을 저장했습니다.', color: 'teal' });
          } catch (error) {
            notifications.show({ title: '저장 실패', message: errorText(error), color: 'red', autoClose: 9000 });
          }
        }
      } finally { setSaving(false); }
      return;
    }
    if (!data) return;
    setSaving(true);
    try {
      const body = tab === 'times' ? { times: data.leave_times }
        : { year, leaves: data.users.filter((u) => !u.site).map((u) => ({ email: u.email, granted: u.granted ?? '' })) };   // 사업장 계정은 소속 사업장에서
      const { data: result } = await axios.put('/api/eapproval/admin', body, authConfig());
      setData(result);
      notifications.show({ title: '저장 완료', message: tab === 'times' ? '휴가 시간대를 저장했습니다.' : `${year}년 연차를 저장했습니다.`, color: 'teal' });
    } catch (error) {
      notifications.show({ title: '저장 실패', message: errorText(error), color: 'red' });
    } finally { setSaving(false); }
  }, [canControl, canForm, data, formsDirty, saving, tab, year]);
  const saveRef = useRef(save);
  useEffect(() => { saveRef.current = save; }, [save]);
  useErpPageRibbon({ onSearch: () => { if (canForm) void load(year); setPendingKey((v) => v + 1); setControlKey((v) => v + 1); }, onSave: () => saveRef.current?.() });

  // 탭 전환: 한 번 연 탭은 그대로 두고 숨기기만 한다 (매번 다시 그리면 시간 고르기 · 연차 입력칸이 많아 버벅인다)
  const [opened, setOpened] = useState(() => new Set([tab]));
  const selectTab = (key) => {
    setTab(key);
    setOpened((current) => (current.has(key) ? current : new Set(current).add(key)));
  };
  // 첫 조회가 끝나면 쉬는 시간에 나머지 탭도 미리 그려 둔다 (첫 전환도 바로). 진행 문서는 열 때 조회하므로 미리 그리지 않는다.
  const hasData = Boolean(data);
  useEffect(() => {
    if (!hasData) return undefined;
    const prepare = () => setOpened((current) => {
      const next = new Set(current);
      view.tabs.forEach(([key]) => { if (key !== 'pending') next.add(key); });
      return next.size === current.size ? current : next;
    });
    if (typeof window.requestIdleCallback === 'function') {
      const id = window.requestIdleCallback(prepare, { timeout: 1500 });
      return () => window.cancelIdleCallback(id);
    }
    const id = window.setTimeout(prepare, 200);
    return () => window.clearTimeout(id);
  }, [hasData, view]);
  const pane = (key, node) => (opened.has(key) ? <div key={key} hidden={tab !== key}>{node}</div> : null);

  return <Box className={`${sharedClasses.pageShell} ${classes.page} ${simpleTheme.simple} ${own.page}`}>
    <Box component="nav" aria-label="현재 위치" className={classes.pageBreadcrumb}>
      <Group className={classes.breadcrumbTrail} gap={7}>
        <Text component="span" className={classes.breadcrumbParent}>{view.group}</Text>
        <Text component="span" className={classes.breadcrumbChevron}>›</Text>
        <Text component="span" className={classes.breadcrumbCurrent}>{view.title}</Text>
      </Group>
    </Box>
    <div className={own.tabs} role="tablist">
      {view.tabs.map(([key, label]) => <button key={key} type="button" role="tab" aria-selected={tab === key}
        className={`${own.tab} ${tab === key ? own.tabOn : ''}`} onClick={() => selectTab(key)}>{label}</button>)}
    </div>
    <div className={own.body}>
      {screen === 'approval' && opened.has('lines') && <div style={{ display: tab === 'lines' ? 'flex' : 'none', flex: '1 1 0', minHeight: 0, flexDirection: 'column' }}>
        <Paper className={`${sharedClasses.panel} ${own.sheet}`} withBorder>
          {/* 승인 통제 (승인 통제 권한): 대상별 등록 · 수정 · 삭제 · 금액 조건 · 결재선, 여신 통제 */}
          {canControl && <ControlSettingsTab bare reloadKey={controlKey} saveRef={controlSaveRef}
            onDirty={(dirty) => { controlDirtyRef.current = dirty; }} />}
          {/* 전자결재 양식 (양식·결재선 권한): 양식관리에서 계속 늘어나므로 아래에 */}
          {canForm && <div style={canControl ? { borderTop: '1px solid var(--dk-ln-e4e7eb, #e4e7eb)', paddingTop: 22 } : undefined}>
            {!data ? <div className={own.empty}><Loader size="sm" color="red" /></div>
              : <FormsSection forms={data.forms} users={data.users} setData={setData} dirty={formsDirty} />}
          </div>}
        </Paper>
      </div>}
      {screen === 'approval' ? ((canForm || canControl) && opened.has('pending') && <div style={{ display: tab === 'pending' ? 'flex' : 'none', flex: '1 1 0', minHeight: 0, flexDirection: 'column' }}>
        <Paper className={`${sharedClasses.panel} ${own.sheet}`} withBorder>
          {/* 전자결재 문서(양식·결재선 권한) / 통제 승인요청(승인 통제 권한) — 권한 있는 쪽만 */}
          {canForm && canControl && <div className={own.seg} role="radiogroup" aria-label="진행 문서 구분" style={{ alignSelf: 'flex-start' }}>
            {[['doc', '전자결재'], ['control', '승인통제']].map(([key, label]) => <button key={key} type="button" role="radio" aria-checked={pendingKind === key}
              className={pendingKind === key ? own.segOn : ''} onClick={() => setPendingKind(key)}>{label}</button>)}
          </div>}
          <PendingTab key={pendingKind} kind={canForm && canControl ? pendingKind : (canForm ? 'doc' : 'control')} reloadKey={pendingKey} />
        </Paper>
      </div>)
        : !data ? <div className={own.empty}><Loader size="sm" color="red" /></div> : <Paper className={`${sharedClasses.panel} ${own.sheet}`} withBorder>
          {pane('times', <TimesSection leaveTimes={data.leave_times} setData={setData} />)}
          {pane('leave', <LeaveSection users={data.users} year={year} setYear={setYear} setData={setData} />)}
        </Paper>}
    </div>
  </Box>;
}

// 각 탭은 자기 데이터가 바뀔 때만 다시 그린다 (다른 탭 입력이 이 탭을 다시 그리지 않게)
const FormsSection = memo(function FormsSection({ forms, users, setData, dirty = false }) {
  const setForm = (code, patch) => setData((current) => ({ ...current, forms: current.forms.map((f) => (f.formcode === code ? { ...f, ...patch } : f)) }));
  const nameOf = (email) => users.find((u) => u.email === email);
  const userOptions = (exclude) => users.filter((u) => !exclude.includes(u.email))
    .map((u) => ({ value: u.email, label: `${u.username}${u.team ? ` · ${u.team}` : ''}${u.position ? ` ${u.position}` : ''}` }));
  return <section className={own.block}>
    <div className={own.blockHead}><h3>전자결재 양식</h3><span>양식별 사용 여부와 결재선을 설정합니다. 양식 추가와 입력칸 수정은 결재 › 양식관리에서 할 수 있습니다.</span>
      {dirty && <span style={{ color: '#e0434b', fontWeight: 700 }}>변경됨</span>}</div>
    <div className={ea.gridScroll}><GridTable columns={FORM_COLUMNS} className={own.ruleTable}>
        {forms.map((form) => <tr key={form.formcode}>
          <th scope="row">{form.formname}
            {form.custom && <span className={ea.cfTag}>추가</span>}</th>
          <td><Switch color="red" size="sm" checked={form.useyn} className={own.switch} withThumbIndicator={false}
            onChange={(event) => setForm(form.formcode, { useyn: event.currentTarget.checked })} aria-label={`${form.formname} 사용`} /></td>
          <td>
            <div className={ea.lineEditor} style={{ padding: '8px 0' }}>
              {form.line.map((email, index) => <span key={email} style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                {index > 0 && <span className={ea.lineArrow}>→</span>}
                <span className={ea.lineChip}><em>{index + 1}차</em>{nameOf(email)?.username || email}
                  <button type="button" aria-label="결재자 제외" onClick={() => setForm(form.formcode, { line: form.line.filter((e) => e !== email) })}>×</button>
                </span>
              </span>)}
              <Select className={ea.addSelect} size="xs" placeholder={form.line.length ? '+ 다음 결재자' : '+ 1차 결재자'} searchable value={null}
                data={userOptions(form.line)} onChange={(value) => { if (value) setForm(form.formcode, { line: [...form.line, value] }); }} />
            </div>
          </td>
        </tr>)}
    </GridTable></div>
    <div className={own.blockHead}><span>신청 시점의 결재선이 문서에 적용되며 1차부터 순서대로 결재합니다. 새로 추가한 양식은 결재선을 지정하고 사용을 켠 뒤 저장하면 문서작성에 표시됩니다. 변경 사항은 상단 [저장] 버튼으로 저장합니다.</span></div>
  </section>;
});

const timeSelect = (value, onChange, label) => <Select size="xs" className={ea.timeInput} data={TIME_OPTIONS} value={value} allowDeselect={false} searchable aria-label={label}
  withCheckIcon={false} rightSection={<span />} rightSectionWidth={4} comboboxProps={{ width: 96 }} maxDropdownHeight={220}
  onChange={(next) => { if (next) onChange(next); }} />;

const TimesSection = memo(function TimesSection({ leaveTimes, setData }) {
  const setSlots = (kind, slots) => setData((current) => ({ ...current, leave_times: { ...current.leave_times, [kind]: slots } }));
  return <section className={own.block}>
    <div className={own.blockHead}><h3>휴가 시간</h3><span>반차 · 반반차를 신청할 때 쓰는 시간대입니다. 바꾼 시간대는 이후 신청부터 적용됩니다.</span></div>
    <div className={ea.timeBoard}>
      {TIME_ROWS.map(([kind, label, deduct]) => {
        const slots = leaveTimes?.[kind] || [];
        const multi = kind === 'QUARTER';
        const clash = overlaps(slots);
        return <div key={kind} className={ea.timeRow}>
          <div className={ea.timeKind}><b>{label}</b><span>{deduct} 차감</span></div>
          <div className={ea.timeSlots}>
            {slots.map((slot, index) => {
              const reversed = toMin(slot.from) >= toMin(slot.to);
              const bad = reversed || clash.has(index);
              return <div key={`${kind}-${index}`} className={`${ea.timeSlot} ${bad ? ea.timeSlotBad : ''}`}>
                {multi && <span className={ea.timeNo}>{index + 1}</span>}
                {timeSelect(slot.from, (from) => setSlots(kind, slots.map((x, i) => (i === index ? { ...x, from } : x))), `${label} 시작`)}
                <span className={ea.timeTilde}>~</span>
                {timeSelect(slot.to, (to) => setSlots(kind, slots.map((x, i) => (i === index ? { ...x, to } : x))), `${label} 종료`)}
                <span className={ea.timeLen}>{reversed ? '시간 확인' : clash.has(index) ? '겹침' : duration(slot)}</span>
                {multi && slots.length > 1 && <button type="button" className={ea.timeRemove} aria-label={`${index + 1}번 시간대 빼기`}
                  onClick={() => setSlots(kind, slots.filter((_, i) => i !== index))}>×</button>}
              </div>;
            })}
            {multi && slots.length < 8 && <button type="button" className={ea.timeAdd} onClick={() => setSlots(kind, [...slots, nextSlot(slots)])}>+ 시간대 추가</button>}
          </div>
          <TimeBar slots={slots} kind={kind} />
        </div>;
      })}
    </div>
    <div className={own.blockHead}><span>변경 사항은 상단 [저장] 버튼으로 저장합니다.</span></div>
  </section>;
});

const YEAR_OPTIONS = [THIS_YEAR - 1, THIS_YEAR, THIS_YEAR + 1].map((y) => ({ value: String(y), label: `${y}년` }));
const LeaveSection = memo(function LeaveSection({ users, year, setYear, setData }) {
  return <section className={own.block}>
    <div className={own.blockHead}><h3>연차 관리</h3>
      <Select size="xs" style={{ width: 110 }} value={String(year)} allowDeselect={false}
        data={YEAR_OPTIONS} onChange={(value) => setYear(Number(value))} />
    </div>
    <div className={own.tableWrap} style={{ maxWidth: 1080 }}>
      <GridTable columns={LEAVE_COLUMNS} className={own.table}>
          {/* 사업장 계정(다른 사업장 소속)은 결재선 후보로만 쓰고, 연차는 소속 사업장에서 관리한다 */}
          {users.filter((u) => !u.site).map((u) => <tr key={u.email}>
            <td><b>{u.username}</b></td>
            <td className={own.ellipsis}>{[u.team, u.position].filter(Boolean).join(' · ')}</td>
            <td className={`${own.mono} ${own.center}`}>{u.hiredate ? String(u.hiredate).slice(0, 10) : ''}</td>
            <td className={own.num}>
              <NumberInput className={ea.leaveInput} value={u.granted ?? ''} min={0} max={99} step={0.5} decimalScale={1} hideControls placeholder="미등록"
                onChange={(value) => setData((current) => ({ ...current, users: current.users.map((x) => (x.email === u.email ? { ...x, granted: value === '' ? null : Number(value) } : x)) }))} />
            </td>
            <td className={own.num}>{num(u.used)}</td>
            <td className={own.num}>{num(u.pending)}</td>
            <td className={own.num}><b>{u.granted === null || u.granted === undefined ? '-' : num(Math.max(u.granted - u.used - u.pending, 0))}</b></td>
          </tr>)}
      </GridTable>
    </div>
    <div className={own.blockHead}><span>사용 · 결재중은 휴가신청서(연차 · 반차)로 자동 계산됩니다. 변경 사항은 상단 [저장] 버튼으로 저장합니다.</span></div>
  </section>;
});
