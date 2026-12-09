// 전자결재 (메뉴: EAPPROVAL) — 문서작성 · 임시저장함 · 보낸문서함 · 결재함
// 양식(휴가신청서 · 출장신청서 · 업무보고서)을 작성해 신청하면 양식별 기본 결재선(결재양식관리에서 고정)대로 1차 → 2차 … 승인.
// 서버: backend/services/eapproval/EApproval.py
import { Fragment, memo, useCallback, useContext, useEffect, useEffectEvent, useRef, useState } from 'react';
import axios from 'axios';
import { useLocation, useNavigate } from 'react-router-dom';
import { Box, Group, Loader, Pagination, Paper, Select, Text, TextInput, Textarea } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import ErpDateInput from '../../components/common/ErpDateInput';
import { ColumnResizeHandle, pickerClasses, useResizableColumns } from '../../components/common/PickerModal';
import ConfirmDeleteModal from '../../components/common/ConfirmDeleteModal';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import usePageReactivated from '../../components/common/usePageReactivated';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/InboundRegister.module.css';
import own from '../../styles/pages/ControlManagement.module.css';
import ea from '../../styles/pages/EApproval.module.css';
import { apiErrorMessage } from '../../utils/apiError';
import { CustomFields, CustomRead } from './CustomFormView';
import StampGrid from './StampGrid';
import { LeaveHomeOnly } from '../../components/common/HomeSiteNote';
import { MenuAccessContext } from '../../components/layout/MainLayout';
import { ControlRequestDetail } from '../system/ControlManagement';

const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const errorText = (error, fallback = '처리하지 못했습니다.') => apiErrorMessage(error, fallback);
const KST_FORMAT = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
const kst = (value) => {
  if (!value) return '';
  const p = Object.fromEntries(KST_FORMAT.formatToParts(new Date(value)).map((part) => [part.type, part.value]));
  return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`;
};
const today = () => kst(new Date()).slice(0, 10);
const thisMonth = () => {
  const t = today();
  const [y, m] = t.split('-').map(Number);
  return { date_from: `${t.slice(0, 8)}01`, date_to: `${t.slice(0, 8)}${String(new Date(y, m, 0).getDate()).padStart(2, '0')}` };
};
const num = (value) => (value === null || value === undefined || value === '' ? '' : Number(value).toLocaleString('ko-KR', { maximumFractionDigits: 2 }));
const STATUS_CLASS = { DRAFT: own.muted, PENDING: own.wait, APPROVED: own.ok, REJECTED: own.no };
const StatusPill = ({ status, label }) => <span className={`${own.pill} ${STATUS_CLASS[status] || own.muted}`}>{label}</span>;
// 양식 거르기: 기본 양식 + 회사가 추가한 양식(사용 중인 것)은 목록 화면에서 붙인다
const FORM_OPTIONS = [{ value: '', label: '전체 양식' }, { value: 'LEAVE', label: '휴가신청서' }, { value: 'TRIP', label: '출장신청서' }, { value: 'REPORT', label: '업무보고서' }];
// 필터 드롭다운: 입력칸보다 좁아지지 않고 글자가 한 줄에 들어가게
const FILTER_DROPDOWN = { width: 150, position: 'bottom-start' };
const STATUS_OPTIONS = [{ value: '', label: '전체 상태' }, { value: 'PENDING', label: '진행중' }, { value: 'APPROVED', label: '완료' }, { value: 'REJECTED', label: '반려' }];
// 하루 안에서 시간으로 쓰는 휴가 (반차 0.5일 · 반반차 0.25일)
const PART_DAYS = { HALF_AM: 0.5, HALF_PM: 0.5, QUARTER: 0.25 };
const isPart = (kind) => kind in PART_DAYS;
const DEDUCT = ['ANNUAL', 'HALF_AM', 'HALF_PM', 'QUARTER'];
const slotLabel = (slot) => `${slot.from} ~ ${slot.to}`;

// 휴가 일수 미리보기 (서버와 같은 규칙: 반차 0.5일 · 반반차 0.25일 (평일), 그 밖은 평일 수)
const leaveDays = (kind, from, to) => {
  if (!from) return 0;
  if (isPart(kind)) { const day = new Date(`${from}T00:00:00`).getDay(); return day === 0 || day === 6 ? 0 : PART_DAYS[kind]; }
  const start = new Date(`${from}T00:00:00`);
  const end = new Date(`${(to || from)}T00:00:00`);
  if (end < start) return 0;
  let days = 0;
  for (let d = new Date(start); d <= end; d.setDate(d.getDate() + 1)) if (d.getDay() !== 0 && d.getDay() !== 6) days += 1;
  return days;
};
const emptyContent = (formcode) => ({
  LEAVE: { kind: 'ANNUAL', date_from: today(), date_to: today(), reason: '' },
  TRIP: { title: '', destination: '', date_from: today(), date_to: today(), purpose: '', companions: '', cost: '', memo: '' },
  REPORT: { title: '', report_type: 'WEEKLY', date_from: today(), date_to: today(), done: '', plan: '', issue: '' },
}[formcode] || { values: {} });   // 그 밖(추가 양식)은 입력칸 값만

// ── 연차 현황 ───────────────────────────────────────────────────────
function LeaveBox({ leave, requestDays }) {
  if (!leave) return null;
  const after = leave.granted - leave.used - leave.pending - requestDays;
  return <div>
    <span className={ea.label}>연차 현황 ({leave.year}년)</span>
    <table className={ea.leaveTable}>
      <thead><tr><th>발생</th><th>사용</th><th>진행중</th><th>잔여</th><th>신청 후 잔여</th></tr></thead>
      <tbody><tr>
        <td>{num(leave.granted)}</td><td>{num(leave.used)}</td><td>{num(leave.pending)}</td><td>{num(leave.remain)}</td>
        <td className={after < 0 ? ea.over : ea.after}>{num(after)}{after < 0 ? ' (초과)' : ''}</td>
      </tr></tbody>
    </table>
    {!leave.registered && <div className={ea.hint}>올해 연차 발생 일수가 등록되지 않았습니다. 인사 › 휴가설정 › 연차 관리에서 등록할 수 있습니다.</div>}
  </div>;
}

// ── 양식 입력 칸 ────────────────────────────────────────────────────
function DocFields({ formcode, content, set, setup }) {
  const custom = (setup?.forms || []).find((f) => f.formcode === formcode && f.custom);
  if (custom) return <CustomFields form={custom} values={content.values || {}} setValue={(key, value) => set((cur) => ({ values: { ...(cur.values || {}), [key]: value } }))} />;
  const kinds = Object.entries(setup?.leave_kinds || {}).map(([value, label]) => ({ value, label }));
  const types = Object.entries(setup?.report_types || {}).map(([value, label]) => ({ value, label: `${label} 보고` }));
  const period = (label, required = true) => <div className={ea.full}>
    <span className={ea.label}>{label} {required && <i>*</i>}</span>
    <div className={ea.period}>
      <ErpDateInput value={content.date_from || ''} onChange={(event) => set({ date_from: event.currentTarget.value, ...(isPart(content.kind) ? { date_to: event.currentTarget.value } : {}) })} />
      <span>~</span>
      <ErpDateInput value={content.date_to || ''} onChange={(event) => set({ date_to: event.currentTarget.value })} />
    </div>
  </div>;
  if (formcode === 'LEAVE') {
    const days = leaveDays(content.kind, content.date_from, content.date_to);
    const part = isPart(content.kind);
    const slots = setup?.leave_times?.[content.kind] || [];
    const slotValue = part && content.time_from ? `${content.time_from}-${content.time_to}` : null;
    // 종류를 바꾸면: 시간 휴가는 하루 + 첫 시간대, 그 밖은 시간 지움
    const pickKind = (value) => {
      if (isPart(value)) {
        const first = (setup?.leave_times?.[value] || [])[0];
        set({ kind: value, date_to: content.date_from, time_from: first?.from || '', time_to: first?.to || '' });
      } else set({ kind: value, time_from: undefined, time_to: undefined });
    };
    return <>
      <div><span className={ea.label}>대상자</span><div className={ea.static}>{setup?.me?.name}{setup?.me?.team ? ` · ${setup.me.team}` : ''}</div></div>
      <div><span className={ea.label}>휴가 종류 <i>*</i></span>
        <Select className={ea.input} data={kinds} value={content.kind} allowDeselect={false} onChange={pickKind} /></div>
      {part ? <>
        <div><span className={ea.label}>신청일 <i>*</i></span>
          <ErpDateInput value={content.date_from || ''} onChange={(event) => set({ date_from: event.currentTarget.value, date_to: event.currentTarget.value })} /></div>
        <div><span className={ea.label}>시간 <i>*</i></span>
          <Select className={ea.input} data={slots.map((slot) => ({ value: `${slot.from}-${slot.to}`, label: slotLabel(slot) }))} value={slotValue} allowDeselect={false}
            disabled={content.kind !== 'QUARTER'} placeholder="시간대 선택"
            onChange={(value) => { const [from, to] = String(value || '').split('-'); set({ time_from: from, time_to: to }); }} /></div>
      </> : period('신청기간')}
      <div className={`${ea.full} ${ea.hint}`} style={{ marginTop: -8 }}>신청일수 <b>{num(days)}일</b>{part ? ` (${setup?.leave_kinds?.[content.kind]}${content.time_from ? ` ${content.time_from} ~ ${content.time_to}` : ''})` : ' (주말 제외)'}</div>
      <div className={ea.full}><span className={ea.label}>신청사유 <i>*</i></span>
        <Textarea className={ea.input} autosize minRows={3} maxRows={8} maxLength={2000} value={content.reason || ''} onChange={(event) => set({ reason: event.currentTarget.value })} /></div>
      {DEDUCT.includes(content.kind) && <div className={ea.full}><LeaveBox leave={setup?.leave} requestDays={days} /></div>}
    </>;
  }
  if (formcode === 'TRIP') {
    return <>
      <div className={ea.full}><span className={ea.label}>제목 <i>*</i></span><TextInput className={ea.input} maxLength={100} value={content.title || ''} onChange={(event) => set({ title: event.currentTarget.value })} /></div>
      <div><span className={ea.label}>출장지 <i>*</i></span><TextInput className={ea.input} maxLength={200} value={content.destination || ''} onChange={(event) => set({ destination: event.currentTarget.value })} /></div>
      <div><span className={ea.label}>동행자</span><TextInput className={ea.input} maxLength={200} value={content.companions || ''} onChange={(event) => set({ companions: event.currentTarget.value })} /></div>
      {period('출장기간')}
      <div className={ea.full}><span className={ea.label}>출장목적 <i>*</i></span>
        <Textarea className={ea.input} autosize minRows={3} maxRows={8} maxLength={2000} value={content.purpose || ''} onChange={(event) => set({ purpose: event.currentTarget.value })} /></div>
      <div><span className={ea.label}>예상 경비 (원)</span>
        <TextInput className={ea.input} inputMode="numeric" value={content.cost ? Number(String(content.cost).replace(/,/g, '')).toLocaleString('ko-KR') : ''}
          onChange={(event) => set({ cost: event.currentTarget.value.replace(/[^0-9]/g, '') })} /></div>
      <div><span className={ea.label}>비고</span><TextInput className={ea.input} maxLength={500} value={content.memo || ''} onChange={(event) => set({ memo: event.currentTarget.value })} /></div>
    </>;
  }
  return <>
    <div className={ea.full}><span className={ea.label}>제목 <i>*</i></span><TextInput className={ea.input} maxLength={100} value={content.title || ''} onChange={(event) => set({ title: event.currentTarget.value })} /></div>
    <div><span className={ea.label}>보고 구분 <i>*</i></span><Select className={ea.input} data={types} value={content.report_type} allowDeselect={false} onChange={(value) => set({ report_type: value })} /></div>
    <div />
    {period('보고기간')}
    <div className={ea.full}><span className={ea.label}>업무 실적 <i>*</i></span>
      <Textarea className={ea.input} autosize minRows={4} maxRows={12} maxLength={4000} value={content.done || ''} onChange={(event) => set({ done: event.currentTarget.value })} /></div>
    <div className={ea.full}><span className={ea.label}>업무 계획</span>
      <Textarea className={ea.input} autosize minRows={3} maxRows={10} maxLength={4000} value={content.plan || ''} onChange={(event) => set({ plan: event.currentTarget.value })} /></div>
    <div className={ea.full}><span className={ea.label}>이슈 · 건의</span>
      <Textarea className={ea.input} autosize minRows={2} maxRows={8} maxLength={2000} value={content.issue || ''} onChange={(event) => set({ issue: event.currentTarget.value })} /></div>
  </>;
}

// 읽기 화면: 양식 내용을 항목 · 값으로
const readRows = (doc, setup) => {
  const c = doc.content || {};
  const period = c.date_from ? `${c.date_from}${c.date_to && c.date_to !== c.date_from ? ` ~ ${c.date_to}` : ''}` : '';
  if (doc.formcode === 'LEAVE') return [['휴가 종류', setup?.leave_kinds?.[c.kind] || c.kind], ['신청기간', `${period}${c.time_from ? ` ${c.time_from} ~ ${c.time_to}` : ''}`], ['신청일수', `${num(c.days)}일`], ['신청사유', c.reason]];
  if (doc.formcode === 'TRIP') return [['제목', c.title || doc.title], ['출장지', c.destination], ['출장기간', `${period}${c.days ? ` (${c.days}일)` : ''}`], ['출장목적', c.purpose], ['동행자', c.companions],
    ['예상 경비', c.cost ? `${Number(c.cost).toLocaleString('ko-KR')}원` : ''], ['비고', c.memo]];
  return [['제목', c.title || doc.title], ['보고 구분', `${setup?.report_types?.[c.report_type] || c.report_type} 보고`], ['보고기간', period], ['업무 실적', c.done], ['업무 계획', c.plan], ['이슈 · 건의', c.issue]];
};

// ── 문서작성: 양식 카드 고르기 ─────────────────────────────────────
// 분류: 전체 칩 + 분류별 칩(양식이 있는 분류만). 전체일 때는 분류 제목 아래 카드로 묶는다.
function FormCards({ forms, categories, onPick }) {
  const [filter, setFilter] = useState('');
  // 분류 순서는 양식관리 > 분류 관리에서 정한 순서. 목록에 없는 분류는 '기타'로.
  const known = new Set((categories || []).map((c) => c.code));
  const groups = [...(categories || []).map((c) => ({ name: c.name, forms: forms.filter((f) => f.category === c.code) })),
    { name: '기타', forms: forms.filter((f) => !known.has(f.category)) }].filter((g) => g.forms.length);
  const shown = filter ? groups.filter((g) => g.name === filter) : groups;
  const card = (form) => <button key={form.formcode} type="button" className={ea.pickCard} onClick={() => onPick(form.formcode)}>
    <span className={ea.pickTop}>
      <b>{form.formname}</b>
      {!(form.line || []).length ? <em className={ea.pickWarn}>결재선 없음</em> : form.custom ? <em>추가 양식</em> : null}
    </span>
  </button>;
  return <Paper className={`${ea.sheetPanel} ${ea.pickPanel}`} withBorder>
    <div className={ea.pickHead}>
      <h2>문서작성</h2>
      <p>작성할 결재 양식을 선택해 주세요.</p>
    </div>
    {groups.length > 1 && <div className={ea.pickFilters} role="tablist">
      {[{ name: '', count: forms.length }, ...groups.map((g) => ({ name: g.name, count: g.forms.length }))].map((f) => <button key={f.name || 'all'} type="button" role="tab"
        aria-selected={filter === f.name} className={`${ea.formChip} ${filter === f.name ? ea.formChipOn : ''}`} onClick={() => setFilter(f.name)}>
        {f.name || '전체'} <span>{f.count}</span></button>)}
    </div>}
    {shown.map((group) => <section key={group.name} className={ea.pickGroup}>
      {groups.length > 1 && <h3 className={ea.pickGroupHead}>{group.name}<span>{group.forms.length}</span></h3>}
      <div className={ea.pickGrid}>{group.forms.map(card)}</div>
    </section>)}
  </Paper>;
}

// ── 신규작성 (임시저장 문서 고치기 포함) ───────────────────────────────
//  새 문서: 양식 카드를 고르면 작성 화면 → [뒤로가기]로 카드 목록 (작성 중이면 확인)
//  다시 작성 · 임시저장 문서: 그 양식으로 바로 연다
function WriteTab({ setup, draft, onSaved, onBack }) {
  const forms = setup?.forms || [];
  const [formcode, setFormcode] = useState(draft?.formcode || null);   // null 이면 양식 카드 고르기
  const [content, setContent] = useState(() => ({ ...emptyContent(draft?.formcode || 'LEAVE'), ...(draft?.content || {}) }));
  const [touched, setTouched] = useState(false);
  const [leaveAsk, setLeaveAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const docno = draft?.docno || null;
  const form = forms.find((item) => item.formcode === formcode);
  // patch: 바꿀 값 또는 (현재 내용 → 바꿀 값) 함수 (추가 양식 입력칸처럼 이전 값에 이어 붙일 때)
  const set = useCallback((patch) => { setTouched(true); setContent((current) => ({ ...current, ...(typeof patch === 'function' ? patch(current) : patch) })); }, []);
  const pick = (code) => { setFormcode(code); setContent(emptyContent(code)); setTouched(false); };
  // 뒤로가기: 임시저장 문서는 임시저장함 목록, 새 문서는 양식 카드 (쓰던 내용이 있으면 확인)
  const goBack = () => {
    if (onBack) { onBack(); return; }
    if (touched) { setLeaveAsk(true); return; }
    setFormcode(null);
  };

  const send = async (kind) => {
    setBusy(true);
    try {
      const { data } = await axios.post(`/api/eapproval/docs/${kind}`, { formcode, content, docno }, authConfig());
      notifications.show({ title: kind === 'submit' ? '신청 완료' : '임시저장 완료', message: `${data.docno} 문서를 ${kind === 'submit' ? '신청' : '임시저장'}했습니다.`, color: 'teal' });
      window.dispatchEvent(new Event('eapproval-changed'));
      onSaved?.(kind, data.docno);
    } catch (error) {
      notifications.show({ title: kind === 'submit' ? '신청 실패' : '임시저장 실패', message: errorText(error), color: 'red' });
    } finally { setBusy(false); }
  };
  const remove = async () => {
    setBusy(true);
    try {
      await axios.delete(`/api/eapproval/docs/${encodeURIComponent(docno)}`, authConfig());
      setDeleteOpen(false);
      notifications.show({ title: '삭제 완료', message: `${docno} 문서를 삭제했습니다.`, color: 'teal' });
      onSaved?.('delete', docno);
    } catch (error) {
      notifications.show({ title: '삭제 실패', message: errorText(error), color: 'red' });
    } finally { setBusy(false); }
  };

  if (!forms.length) return <Paper className={ea.sheetPanel} withBorder><div className={ea.empty}>사용할 수 있는 양식이 없습니다. 관리자에게 결재설정에서 양식 사용과 결재선 지정을 요청해 주세요.</div></Paper>;
  if (!formcode || !form) return <FormCards forms={forms} categories={setup?.categories} onPick={pick} />;
  // 다른 사업장에 들어가 있으면 휴가신청서는 쓰지 않고 소속 사업장으로 전환 (연차 · 휴가는 소속 사업장 한 곳에서 관리)
  if (formcode === 'LEAVE' && setup?.home?.at_site) return <Paper className={ea.sheetPanel} withBorder>
    <button type="button" className={ea.backLink} onClick={goBack}>{onBack ? '‹ 임시저장함' : '‹ 양식 선택'}</button>
    <LeaveHomeOnly home={setup.home} />
  </Paper>;
  return <div className={ea.writeWrap}>
    <Paper className={ea.sheetPanel} withBorder>
      <button type="button" className={ea.backLink} onClick={goBack}>{onBack ? '‹ 임시저장함' : '‹ 양식 선택'}</button>
      <div className={ea.docHead}>
        <div>
          <h2 className={ea.docTitle}>{form?.formname || ''}</h2>
          <div className={ea.docMeta}>{docno ? `${docno} · 임시저장` : '새 문서'} · {setup?.me?.name}</div>
        </div>
      </div>
      <div className={ea.fieldGrid}><DocFields formcode={formcode} content={content} set={set} setup={setup} /></div>
    </Paper>
    <Paper className={ea.sidePanel} withBorder>
      <div className={ea.actionsRow}>
        <button type="button" className={ea.btnMain} disabled={busy || !(form?.line || []).length} onClick={() => send('submit')}>신청</button>
        <button type="button" className={ea.btnSub} disabled={busy} onClick={() => send('draft')}>임시저장</button>
      </div>
      {docno && <button type="button" className={ea.btnGhost} disabled={busy} onClick={() => setDeleteOpen(true)}>임시저장 문서 삭제</button>}
      <div>
        <div className={ea.sideTitle}>결재선</div>
        {(form?.line || []).length ? <div className={ea.lineList} style={{ marginTop: 8 }}>
          {form.line.map((s) => <div key={s.step} className={ea.lineItem}>
            <span className={ea.lineStep}>{s.step}</span>
            <div className={ea.lineWho}><b>{s.name}</b><span>{[s.team, s.position].filter(Boolean).join(' · ') || s.approver}</span></div>
          </div>)}
        </div> : <div className={ea.warn} style={{ marginTop: 8 }}>결재선이 지정되지 않아 신청할 수 없습니다. 관리자에게 요청해 주세요.</div>}
      </div>
      <div>
        <div className={ea.sideTitle}>신청 안내</div>
        <ul className={ea.guide} style={{ marginTop: 6 }}>
          <li>결재선은 회사에서 양식별로 지정한 순서에 따라 진행됩니다.</li>
          <li>첫 결재 전까지는 보낸문서함에서 회수할 수 있습니다.</li>
          <li>결재자 중 한 명이라도 반려하면 결재가 종료됩니다.</li>
          {formcode === 'LEAVE' && <li>연차 · 반차(0.5일) · 반반차(0.25일)는 연차에서 차감됩니다. 주말은 제외됩니다.</li>}
        </ul>
      </div>
    </Paper>
    <ConfirmDeleteModal opened={deleteOpen} onClose={() => setDeleteOpen(false)} onConfirm={remove} loading={busy}
      title="임시저장 문서를 삭제할까요?" target={docno} message="작성한 내용이 모두 삭제되며" note="삭제한 문서는 복구할 수 없습니다." />
    <ConfirmDeleteModal opened={leaveAsk} onClose={() => setLeaveAsk(false)} onConfirm={() => { setLeaveAsk(false); setTouched(false); setFormcode(null); }}
      showIcon={false} title="작성 중인 내용이 있습니다" target={form?.formname} message="양식 선택으로 돌아가면 입력한 내용이 사라집니다." note="내용을 유지하려면 먼저 임시저장해 주세요." confirmLabel="돌아가기" />
  </div>;
}

// ── 문서 상세 (신청내역 · 결재함) ────────────────────────────────────
function DocDetail({ docno, setup, onChanged, onRewrite, onWithdrawn }) {
  const [doc, setDoc] = useState(null);
  const [busy, setBusy] = useState(false);
  const [comment, setComment] = useState('');
  const [rejecting, setRejecting] = useState(false);
  const current = useRef(docno);
  current.current = docno;
  const load = useCallback(async () => {
    if (!docno) return;
    try {
      const { data } = await axios.get(`/api/eapproval/docs/${encodeURIComponent(docno)}`, authConfig());
      if (current.current === docno) setDoc(data);
    } catch (error) {
      notifications.show({ title: '문서 조회 실패', message: errorText(error), color: 'red' });
    }
  }, [docno]);
  const runLoad = useEffectEvent(() => { void load(); });
  useEffect(() => { setComment(''); setRejecting(false); runLoad(); }, [docno]);

  const act = async (kind) => {
    setBusy(true);
    try {
      const body = kind === 'withdraw' ? {} : { comment };
      await axios.post(`/api/eapproval/docs/${encodeURIComponent(docno)}/${kind}`, body, authConfig());
      notifications.show({ title: { approve: '승인 완료', reject: '반려 완료', withdraw: '회수 완료' }[kind],
        message: kind === 'withdraw' ? `${docno} 문서를 회수했습니다. 임시저장함에서 수정한 뒤 다시 신청할 수 있습니다.`
          : `${docno} 문서를 ${kind === 'approve' ? '승인' : '반려'}했습니다.`, color: 'teal' });
      window.dispatchEvent(new Event('eapproval-changed'));
      if (kind === 'withdraw' && onWithdrawn) { onWithdrawn(docno); return; }
      setComment(''); setRejecting(false);
      await load();
      onChanged?.();
    } catch (error) {
      notifications.show({ title: '결재 처리 실패', message: errorText(error), color: 'red', autoClose: 8000 });
    } finally { setBusy(false); }
  };

  if (!docno) return <div className={own.empty}>목록에서 문서를 선택해 주세요.</div>;
  const view = doc?.docno === docno ? doc : null;
  if (!view) return <div className={own.detail}><div className={own.loadingRow}><Loader size="xs" color="red" /></div></div>;
  // 결재가 끝난 문서: 마지막으로 처리한 단계 (승인 = 마지막 단계, 반려 = 반려한 단계)
  const decided = view.status === 'APPROVED' || view.status === 'REJECTED'
    ? [...view.steps].reverse().find((x) => x.status === view.status && x.acted_at) : null;
  return <div key={view.docno} className={`${own.detail} ${own.detailFade}`}>
    {/* 머리: 통제 요청 상세와 같은 배치 — [양식 · 상태 ······ 번호] / 누가 · 언제 / 결재선 */}
    <div className={own.detailHead}>
      <div className={own.detailTitle}><span className={own.kind}>{view.formname}</span><StatusPill status={view.status} label={view.status_label} /></div>
      <span className={own.reqNo}>{view.docno}</span>
    </div>
    <div className={own.metaLine}>
      <span><b>{view.writer_name}</b>{view.writer_team ? ` (${view.writer_team})` : ''} 신청 · {kst(view.submitted_at) || '-'}</span>
      {decided && <span><b>{decided.acted_name || decided.name}</b> {decided.status !== 'REJECTED' ? '승인' : decided.comment?.startsWith('[승인 취소') ? '승인 취소' : '반려'} · {kst(decided.acted_at)}</span>}
    </div>
    <StampGrid writer={{ name: view.writer_name, team: view.writer_team }} steps={view.steps} currentStep={view.current_step} status={view.status} submittedAt={view.submitted_at} />
    {view.content?._form ? <CustomRead content={view.content} /> : <div className={ea.readGrid}>
      {readRows(view, setup).map(([label, value]) => <Fragment key={label}><div>{label}</div><div>{value || '-'}</div></Fragment>)}
    </div>}
    {/* 결재 의견 · 반려 사유만 따로 (신청자 본인 단계 자동 승인 문구는 빼고) */}
    {view.steps.filter((x) => x.comment && x.comment !== '신청자 본인 단계').map((x) => <div key={x.step} className={`${ea.opinion} ${x.status === 'REJECTED' ? ea.opinionNo : ''}`}>
      {/* 관리자 반려 · 승인 취소(연차관리): "[관리자 반려 · 이름] 사유" */}
      {/^\[(관리자 반려|승인 취소)/.test(x.comment) ? <><b>{x.comment.slice(1).split(/ · |\]/)[0]}</b><span>{x.comment.slice(1, x.comment.indexOf(']')).split(' · ').slice(1).join(' · ')}</span><p>{x.comment.slice(x.comment.indexOf(']') + 1).trim()}</p></>
        : <><b>{x.status === 'REJECTED' ? '반려 사유' : '결재 의견'}</b><span>{x.step}차 {x.name}</span><p>{x.comment}</p></>}
    </div>)}
    {view.my_wait_step && <div className={ea.waitNote}>
      <b>{view.my_wait_step}차 결재 대기</b>
      <span>{(view.steps.find((x) => x.step === view.current_step) || {}).name || '앞 결재자'}님의 {view.current_step}차 결재가 완료되면 결재할 수 있습니다.</span>
    </div>}
    {(view.can_approve || view.can_withdraw || (onRewrite && view.status === 'REJECTED' && view.writer === localStorage.getItem('user_email'))) && <div className={own.actions}>
      {view.can_approve && (rejecting ? <>
        <Textarea className={own.reasonInput} placeholder="반려 사유를 입력해 주세요 (필수)" autosize minRows={2} maxLength={500} data-autofocus value={comment} onChange={(event) => setComment(event.currentTarget.value)} />
        <Group gap={6} justify="flex-end">
          <button type="button" className={`${own.btn} ${own.gray}`} disabled={busy} onClick={() => setRejecting(false)}>취소</button>
          <button type="button" className={`${own.btn} ${own.navy}`} disabled={busy || !comment.trim()} onClick={() => act('reject')}>반려</button>
        </Group>
      </> : <>
        <TextInput className={own.reasonInput} placeholder="결재 의견 (선택)" maxLength={500} value={comment} onChange={(event) => setComment(event.currentTarget.value)} />
        <Group gap={6} justify="flex-end">
          <button type="button" className={`${own.btn} ${own.navy}`} disabled={busy} onClick={() => setRejecting(true)}>반려</button>
          <button type="button" className={`${own.btn} ${own.red}`} disabled={busy} onClick={() => act('approve')}>승인</button>
        </Group>
      </>)}
      {view.can_withdraw && <Group gap={6} justify="flex-end"><button type="button" className={`${own.btn} ${own.gray}`} disabled={busy} onClick={() => act('withdraw')}>회수</button></Group>}
      {onRewrite && view.status === 'REJECTED' && view.writer === localStorage.getItem('user_email') && <Group gap={6} justify="flex-end">
        <button type="button" className={`${own.btn} ${own.red}`} onClick={() => onRewrite?.(view)}>다시 작성</button>
      </Group>}
    </div>}
  </div>;
}

// ── 목록 (임시저장함 · 신청내역 · 결재함) ─────────────────────────────
// 목록 칸 (key · 이름 · 기본 너비 · 정렬) — 너비는 끌어서 바꾼다
const COL = {
  status: { key: 'status', label: '상태', width: 72, minWidth: 60, align: 'center' },
  turn: { key: 'turn', label: '내 결재', width: 80, minWidth: 64, align: 'center' },
  docno: { key: 'docno', label: '문서번호', width: 120, minWidth: 90 },
  form: { key: 'form', label: '양식', width: 76, minWidth: 60, align: 'center' },
  title: { key: 'title', label: '제목', width: 200, minWidth: 120 },
  progress: { key: 'progress', label: '결재 진행', width: 80, minWidth: 64, align: 'center' },
  writer: { key: 'writer', label: '신청자', width: 84, minWidth: 64, align: 'center' },
  saved: { key: 'saved', label: '저장일시', width: 136, minWidth: 100, align: 'center' },
  submitted: { key: 'submitted', label: '신청일시', width: 136, minWidth: 100, align: 'center' },
};
const COLUMN_DEFS = {
  drafts: [COL.docno, COL.form, COL.writer, COL.title, COL.saved],
  mine: [COL.status, COL.docno, COL.form, COL.writer, COL.title, COL.progress, COL.submitted],
  todo: [COL.turn, COL.docno, COL.form, COL.writer, COL.title, COL.progress, COL.submitted],
  done: [COL.status, COL.docno, COL.form, COL.writer, COL.title, COL.submitted],
};
const shortForm = (name) => String(name || '').replace(/신청서$|보고서$/, (m) => (m === '보고서' ? '보고' : ''));
const listTime = (value) => (value ? kst(value) : '');   // 2026-11-28 10:41
const DocRow = memo(function DocRow({ row, box, selected, onSelect }) {
  // 결재 진행: 진행중 · 지금 결재할 사람 / 완료 / 반려
  const progress = row.status === 'PENDING' ? '진행중' : row.status === 'APPROVED' ? '완료' : row.status === 'REJECTED' ? '반려' : '';
  return <tr className={`${own.clickRow} ${selected ? own.selected : ''}`} onClick={() => onSelect(row)} tabIndex={0} onKeyDown={(event) => { if (event.key === 'Enter') onSelect(row); }}>
    {box === 'todo' && <td className={own.center}>{row.my_step === row.current_step
      ? <span className={`${own.pill} ${own.no}`}>내 차례</span>
      : <span className={`${own.pill} ${own.muted}`} title={`${row.my_step}차 · 앞 결재 대기`}>{row.my_step}차 대기</span>}</td>}
    {box !== 'drafts' && box !== 'todo' && <td className={own.center}><StatusPill status={row.status} label={row.status_label} /></td>}
    <td className={`${own.mono} ${own.ellipsis}`}>{row.docno}</td>
    <td className={own.center} title={row.formname}>{shortForm(row.formname)}</td>
    <td className={`${own.center} ${own.ellipsis}`}>{row.writer_name}</td>
    <td className={own.ellipsis} title={row.title}>{row.title || '(제목 없음)'}</td>
    {(box === 'mine' || box === 'todo') && <td className={own.center}>{row.status === 'DRAFT' ? '' : progress}</td>}
    <td className={`${own.mono} ${own.center}`}>{listTime(box === 'drafts' ? (row.updatedat || row.createdat) : row.submitted_at)}</td>
  </tr>;
});

function ListTab({ box: initialBox, setup, reloadKey, onOpenDraft, onRewrite, onWithdrawn, initialDoc }) {
  const [box, setBox] = useState(initialBox);
  const [filters, setFilters] = useState(() => ({ ...thisMonth(), status: '', formcode: '', q: '' }));
  const [query, setQuery] = useState(filters);
  const [result, setResult] = useState({ items: [], total: 0 });
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState(initialDoc || null);
  const requestId = useRef(0);
  const load = useCallback(async (nextPage, nextQuery, nextBox) => {
    const id = ++requestId.current;
    setLoading(true);
    try {
      const params = { box: nextBox, page: nextPage, page_size: 30, ...(nextBox === 'todo' ? { formcode: nextQuery.formcode, q: nextQuery.q } : nextQuery) };
      const { data } = await axios.get('/api/eapproval/docs', { ...authConfig(), params });
      if (id !== requestId.current) return;
      setResult(data); setPage(nextPage);
    } catch (error) {
      if (id === requestId.current) notifications.show({ title: '목록 조회 실패', message: errorText(error), color: 'red' });
    } finally { if (id === requestId.current) setLoading(false); }
  }, []);
  const runLoad = useEffectEvent((p, qy, b) => { void load(p, qy, b); });
  useEffect(() => { runLoad(1, query, box); }, [query, box, reloadKey]);
  const refresh = useEffectEvent(() => { void load(page, query, box); });
  usePageReactivated(() => { void load(page, query, box); });
  useEffect(() => {
    const onChanged = () => refresh();
    window.addEventListener('eapproval-changed', onChanged);
    return () => window.removeEventListener('eapproval-changed', onChanged);
  }, []);
  const select = useCallback((row) => { if (box === 'drafts') onOpenDraft?.(row.docno); else setSelected(row); }, [box, onOpenDraft]);
  // 머리글 오른쪽 끝을 끌어 칸 너비 조절 (두 번 누르면 원래대로)
  const columns = COLUMN_DEFS[box];
  const resizable = useResizableColumns(columns);

  return <div className={box === 'drafts' ? '' : own.split} style={box === 'drafts' ? { display: 'flex', flex: '1 1 0', minHeight: 0 } : undefined}>
    <Paper className={`${sharedClasses.panel} ${own.listPanel}`} withBorder style={box === 'drafts' ? { flex: 1 } : undefined}>
      <div className={own.filterRow}>
        {(initialBox === 'todo' || initialBox === 'done') && <div className={own.seg} role="radiogroup" aria-label="결재함 구분" style={{ marginRight: 4 }}>
          <button type="button" role="radio" aria-checked={box === 'todo'} className={box === 'todo' ? own.segOn : ''} onClick={() => { setBox('todo'); setSelected(null); }}>결재 대기</button>
          <button type="button" role="radio" aria-checked={box === 'done'} className={box === 'done' ? own.segOn : ''} onClick={() => { setBox('done'); setSelected(null); }}>결재 완료</button>
        </div>}
        {box !== 'todo' && <div className={own.period}>
          <ErpDateInput aria-label="시작일" value={filters.date_from} onChange={(event) => { const next = { ...filters, date_from: event.currentTarget.value }; setFilters(next); if (next.date_from) setQuery(next); }} />
          <span>~</span>
          <ErpDateInput aria-label="종료일" value={filters.date_to} onChange={(event) => { const next = { ...filters, date_to: event.currentTarget.value }; setFilters(next); if (next.date_to) setQuery(next); }} />
        </div>}
        {(box === 'mine' || box === 'done') && <Select className={own.smallSelect} data={STATUS_OPTIONS} value={filters.status} allowDeselect={false} aria-label="상태" comboboxProps={FILTER_DROPDOWN}
          onChange={(value) => { const next = { ...filters, status: value || '' }; setFilters(next); setQuery(next); }} />}
        <Select className={own.smallSelect} data={[...FORM_OPTIONS, ...(setup?.forms || []).filter((f) => f.custom).map((f) => ({ value: f.formcode, label: f.formname }))]} value={filters.formcode} allowDeselect={false} aria-label="양식" comboboxProps={FILTER_DROPDOWN}
          onChange={(value) => { const next = { ...filters, formcode: value || '' }; setFilters(next); setQuery(next); }} />
        <TextInput className={own.search} placeholder="문서번호, 제목, 신청자 검색" value={filters.q}
          onChange={(event) => { const value = event.currentTarget.value; setFilters((current) => ({ ...current, q: value })); }}
          onKeyDown={(event) => { if (event.key === 'Enter') setQuery({ ...filters }); }} />
        {loading && <Loader size={12} color="red" />}
      </div>
      <div className={own.listScroll}>
        <table className={own.table} style={{ width: `max(100%, ${resizable.tableWidth}px)` }}>
          <colgroup>{columns.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: resizable.widthOf(column) }} />)}</colgroup>
          <thead><tr>{columns.map((column) => <th key={column.key} className={`${pickerClasses.resizableHead} ${column.align === 'center' ? own.center : ''}`}>
            {column.label}<ColumnResizeHandle column={column} columns={resizable} />
          </th>)}</tr></thead>
          <tbody>
            {result.items.map((row) => <DocRow key={row.docno} row={row} box={box} selected={selected?.docno === row.docno} onSelect={select} />)}
            {!result.items.length && <tr><td colSpan={columns.length} className={own.center} style={{ height: 120, color: 'var(--dk-tx-9aa3af, #9aa3af)' }}>
              {loading ? '불러오는 중…' : { drafts: '임시저장한 문서가 없습니다.', mine: '신청한 문서가 없습니다.', todo: '결재할 문서가 없습니다.', done: '결재한 문서가 없습니다.' }[box]}
            </td></tr>}
          </tbody>
        </table>
      </div>
      {result.total > 30 && <div className={own.pager}><Pagination size="sm" color="red" total={Math.ceil(result.total / 30)} value={page} onChange={(next) => load(next, query, box)} /></div>}
    </Paper>
    {box !== 'drafts' && <Paper className={`${sharedClasses.panel} ${own.detailPanel}`} withBorder>
      <DocDetail docno={selected?.docno} setup={setup} onRewrite={onRewrite} onWithdrawn={onWithdrawn} />   {/* 처리하면 'eapproval-changed' 로 목록도 새로고침 */}
    </Paper>}
  </div>;
}

// 결재 문서 메뉴 4개 = 이 화면을 고정 탭으로 하나씩 연다 (예전 화면 안 탭 → 메뉴로 분리, 메뉴마다 따로 열려 쓰던 내용이 섞이지 않음).
// 다른 메뉴로 넘어가는 흐름(신청 → 보낸문서함, 임시저장 · 회수 → 임시저장함, 다시 작성 → 문서작성)은 그 메뉴 화면으로 이동한다.
// 목록은 저장 · 처리 때 'eapproval-changed' 로, 탭으로 돌아올 때 usePageReactivated 로 다시 읽는다.
export const EAPPROVAL_BOXES = {
  write: { path: '/EApproval', label: '문서작성' },
  drafts: { path: '/EApprovalDrafts', label: '임시저장함' },
  mine: { path: '/EApprovalMine', label: '보낸문서함' },
  inbox: { path: '/EApprovalInbox', label: '결재대기함' },
  done: { path: '/EApprovalDone', label: '결재완료함' },
};

// ── 결재함 · 보낸문서함: 결재 문서 + 통제 승인요청 한 목록 (서버: services/eapproval/ApprovalBox.py) ──
//  결재대기함(todo) · 결재완료함(done): 메뉴 · 권한이 따로 (0036) — 내가 결재선에 있는 것만 (회사 전체 통제 관리는 결재설정 › 진행 문서)
//  보낸문서함: 내가 신청한 문서 · 내가 요청한 통제 건
//  오른쪽 상세는 고른 줄의 종류대로 기존 상세(문서 상세 · 통제 상세)를 그대로 쓴다. 권한은 목록 · 상세 · 결재 API 가 다시 확인한다.
const BOX_STATUS = [{ value: '', label: '전체 상태' }, { value: 'PENDING', label: '진행중' }, { value: 'APPROVED', label: '완료' },
  { value: 'REJECTED', label: '반려' }, { value: 'CANCELED', label: '회수' }];
const CONTROL_TARGETS = [['CUSTOMER', '거래처'], ['INBOUND', '매입'], ['INBOUND_RETURN', '매입반품'], ['OUTBOUND', '매출'], ['OUTBOUND_RETURN', '매출반품'], ['RECEIPT_PAYMENT', '수금/지급']];
const BOX_STATUS_CLASS = { PENDING: own.wait, PROCESSING: own.wait, APPROVED: own.ok, REJECTED: own.no, CANCELED: own.muted };
const BCOL = {
  status: { key: 'status', label: '상태', width: 70, minWidth: 60, align: 'center' },
  turn: { key: 'turn', label: '내 결재', width: 72, minWidth: 60, align: 'center' },
  no: { key: 'no', label: '번호', width: 124, minWidth: 110 },
  kind: { key: 'kind', label: '종류', width: 76, minWidth: 64, align: 'center' },
  category: { key: 'category', label: '구분', width: 104, minWidth: 80 },
  writer: { key: 'writer', label: '신청자', width: 62, minWidth: 56, align: 'center' },
  title: { key: 'title', label: '제목', width: 260, minWidth: 120 },
  progress: { key: 'progress', label: '결재 진행', width: 76, minWidth: 64, align: 'center' },
  at: { key: 'at', label: '신청일시', width: 100, minWidth: 90, align: 'center' },
};
const BOX_COLUMNS = {
  todo: [BCOL.turn, BCOL.no, BCOL.kind, BCOL.category, BCOL.writer, BCOL.title, BCOL.progress, BCOL.at],
  done: [BCOL.status, BCOL.no, BCOL.kind, BCOL.category, BCOL.writer, BCOL.title, BCOL.progress, BCOL.at],
  mine: [BCOL.status, BCOL.no, BCOL.kind, BCOL.category, BCOL.writer, BCOL.title, BCOL.progress, BCOL.at],
};
const BOX_EMPTY = { todo: '결재할 항목이 없습니다.', done: '결재한 항목이 없습니다.', mine: '신청한 항목이 없습니다.' };
const rowKey = (row) => `${row.kind}:${row.no}`;
const BOX_PAGE_SIZES = [{ value: '15', label: '15개씩' }, { value: '50', label: '50개씩' }, { value: '100', label: '100개씩' }, { value: '200', label: '200개씩' }];
// 결재 진행: 진행 중이면 지금 결재자 이름 (끝난 건은 앞 칸 상태로 충분 — 비워 둔다). 자세한 단계는 마우스를 올리면 보인다
function BoxProgress({ row }) {
  const total = row.step_total || 0;
  const pending = row.status === 'PENDING' || row.status === 'PROCESSING';
  if (!total || !pending) return null;
  if (row.stalled) return <span className={`${own.pill} ${own.no}`} title="현재 결재자의 계정을 사용할 수 없어 결재가 진행되지 않습니다">결재 멈춤</span>;
  const title = `${total}단계 중 ${row.step_done || 0}단계 완료${row.current_approver_name ? ` · 현재 ${row.current_approver_name}` : ''}`;
  return <>
    <span title={title}>{row.current_approver_name}</span>
    {row.warn && <span className={`${own.pill} ${own.wait}`} style={{ marginLeft: 6 }} title="다음 단계 결재자의 계정이 사용중지 상태여서 해당 단계에서 결재가 멈춥니다">멈춤 예정</span>}
  </>;
}
// 신청일시: 올해는 월-일 시:분, 지난해 이전은 날짜만 (칸을 좁게)
const boxTime = (value) => {
  const text = listTime(value);
  if (!text) return '';
  return text.slice(0, 4) === kst(new Date().toISOString()).slice(0, 4) ? text.slice(5) : text.slice(0, 10);
};
const BoxRow = memo(function BoxRow({ row, box, selected, onSelect }) {
  return <tr className={`${own.clickRow} ${selected ? own.selected : ''}`} onClick={() => onSelect(row)} tabIndex={0}
    onKeyDown={(event) => { if (event.key === 'Enter') onSelect(row); }}>
    {box === 'todo'
      ? <td className={own.center}>{row.my_turn ? <span className={`${own.pill} ${own.no}`}>내 차례</span>
        : <span className={`${own.pill} ${own.muted}`} title="이전 단계의 결재를 기다리고 있습니다">{row.my_step ? `${row.my_step}차 대기` : '대기'}</span>}</td>
      : <td className={own.center}><span className={`${own.pill} ${BOX_STATUS_CLASS[row.status] || own.muted}`}>{row.status_label}</span></td>}
    <td className={`${own.mono} ${own.ellipsis}`} title={row.no}>{row.no}</td>
    {/* 종류: 전자결재(EA) / 승인통제(CA) — 구분 칸은 종류를 뺀 뒤쪽만 */}
    <td className={own.center}>{row.kind === 'control' ? '승인통제' : '전자결재'}</td>
    <td className={own.ellipsis} title={row.category}>{String(row.category || '').replace(/^(승인통제|전자결재) · /, '')}</td>
    <td className={`${own.center} ${own.ellipsis}`}>{row.writer_name}</td>
    <td className={own.ellipsis} title={row.title}>{row.title}</td>
    <td className={`${own.center} ${own.ellipsis}`}><BoxProgress row={row} /></td>
    <td className={`${own.mono} ${own.center}`} title={listTime(row.at)}>{boxTime(row.at)}</td>
  </tr>;
});

function BoxTab({ box, setup, hasDoc, reloadKey, onRewrite, onWithdrawn, initial }) {
  const [filters, setFilters] = useState(() => ({ ...(initial ? { date_from: '', date_to: '' } : thisMonth()), status: '', category: '', q: '' }));
  const [query, setQuery] = useState(filters);
  const [result, setResult] = useState({ items: [], total: 0 });
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(15);   // 매입등록과 같은 15 · 50 · 100 · 200개씩
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState(initial || null);
  const requestId = useRef(0);
  const load = useCallback(async (nextPage, nextQuery, nextBox, nextSize) => {
    const id = ++requestId.current;
    setLoading(true);
    try {
      // 결재 대기는 기간 · 상태 없이 전부 (진행 중인 것만이라). 서버는 한 페이지 분량만 읽어 보낸다
      const params = { box: nextBox, page: nextPage, page_size: nextSize, category: nextQuery.category, q: nextQuery.q.trim(),
        ...(nextBox === 'todo' ? {} : { status: nextQuery.status, date_from: nextQuery.date_from || undefined, date_to: nextQuery.date_to || undefined }) };
      const { data } = await axios.get('/api/eapproval/box', { ...authConfig(), params });
      if (id !== requestId.current) return;
      setResult(data); setPage(nextPage);
      // 고른 줄의 상태가 바뀌었으면 상세도 따라가게 목록 행으로 바꿔 끼운다
      setSelected((current) => (current ? data.items.find((row) => rowKey(row) === rowKey(current)) || current : current));
    } catch (error) {
      if (id === requestId.current) notifications.show({ title: '목록 조회 실패', message: errorText(error), color: 'red' });
    } finally { if (id === requestId.current) setLoading(false); }
  }, []);
  const runLoad = useEffectEvent((p, qy, b) => { void load(p, qy, b, pageSize); });
  useEffect(() => { runLoad(1, query, box); }, [query, box, reloadKey]);
  const refresh = useEffectEvent(() => { void load(page, query, box, pageSize); });
  usePageReactivated(() => { void load(page, query, box, pageSize); });
  useEffect(() => {
    const onChanged = () => refresh();
    window.addEventListener('eapproval-changed', onChanged);   // 결재 문서 처리
    window.addEventListener('approval-changed', onChanged);    // 통제 요청 처리
    return () => { window.removeEventListener('eapproval-changed', onChanged); window.removeEventListener('approval-changed', onChanged); };
  }, []);
  const select = useCallback((row) => setSelected(row), []);
  const columns = BOX_COLUMNS[box];
  const resizable = useResizableColumns(columns);
  const categoryOptions = [{ value: '', label: '전체 구분' },
    ...(hasDoc ? [{ value: 'DOC', label: '전자결재 전체' }, ...(setup?.forms || []).map((f) => ({ value: `DOC:${f.formcode}`, label: `· ${f.formname}` }))] : []),
    { value: 'CONTROL', label: '승인통제 전체' }, ...CONTROL_TARGETS.map(([code, label]) => ({ value: `CONTROL:${code}`, label: `· ${label}` }))];
  const setFilter = (patch, apply = true) => { const next = { ...filters, ...patch }; setFilters(next); if (apply) setQuery(next); };

  return <div className={own.split}>
    <Paper className={`${sharedClasses.panel} ${own.listPanel}`} withBorder>
      <div className={own.filterRow}>
        {box !== 'todo' && <div className={own.period}>
          <ErpDateInput aria-label="시작일" value={filters.date_from} onChange={(event) => { const v = event.currentTarget.value; setFilter({ date_from: v }, Boolean(v)); }} />
          <span>~</span>
          <ErpDateInput aria-label="종료일" value={filters.date_to} onChange={(event) => { const v = event.currentTarget.value; setFilter({ date_to: v }, Boolean(v)); }} />
        </div>}
        {box !== 'todo' && <Select className={own.smallSelect} data={BOX_STATUS} value={filters.status} allowDeselect={false} aria-label="상태" comboboxProps={FILTER_DROPDOWN}
          onChange={(value) => setFilter({ status: value || '' })} />}
        <Select className={own.smallSelect} data={categoryOptions} value={filters.category} allowDeselect={false} aria-label="구분" comboboxProps={{ ...FILTER_DROPDOWN, width: 190 }}
          onChange={(value) => setFilter({ category: value || '' })} />
        <TextInput className={own.search} placeholder="번호, 제목, 거래처, 신청자 검색" value={filters.q}
          onChange={(event) => { const value = event.currentTarget.value; setFilters((current) => ({ ...current, q: value })); }}
          onKeyDown={(event) => { if (event.key === 'Enter') setQuery({ ...filters }); }} />
        {loading && <Loader size={12} color="red" />}
      </div>
      <div className={own.listScroll}>
        <table className={own.table} style={{ width: `max(100%, ${resizable.tableWidth}px)` }}>
          <colgroup>{columns.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: resizable.widthOf(column) }} />)}</colgroup>
          <thead><tr>{columns.map((column) => <th key={column.key} className={`${pickerClasses.resizableHead} ${column.align === 'center' ? own.center : ''}`}>
            {column.label}<ColumnResizeHandle column={column} columns={resizable} />
          </th>)}</tr></thead>
          <tbody>
            {result.items.map((row) => <BoxRow key={rowKey(row)} row={row} box={box} selected={selected ? rowKey(selected) === rowKey(row) : false} onSelect={select} />)}
            {!result.items.length && <tr><td colSpan={columns.length} className={own.center} style={{ height: 120, color: 'var(--dk-tx-9aa3af, #9aa3af)' }}>
              {loading ? '불러오는 중…' : BOX_EMPTY[box]}</td></tr>}
          </tbody>
        </table>
      </div>
      <div className={`${own.pager} ${own.pagerSplit}`}>
        <Select aria-label="페이지당 표시 건수" data={BOX_PAGE_SIZES} value={String(pageSize)} w={96} size="xs" allowDeselect={false} comboboxProps={FILTER_DROPDOWN}
          onChange={(value) => { if (value) { const next = Number(value); setPageSize(next); void load(1, query, box, next); } }} />
        <span className={own.pagerTotal}>총 {Number(result.total || 0).toLocaleString()}건</span>
        <Pagination size="sm" color="red" withEdges total={Math.max(1, Math.ceil((result.total || 0) / pageSize))} value={page}
          disabled={!result.total} onChange={(next) => load(next, query, box, pageSize)} />
      </div>
    </Paper>
    <Paper className={`${sharedClasses.panel} ${own.detailPanel}`} withBorder>
      {!selected ? <div className={own.empty}>목록에서 항목을 선택하면 상세 내용이 표시됩니다.</div>
        : selected.kind === 'control'
          ? <ControlRequestDetail key={`c:${selected.no}`} preview={selected.item || { requestno: selected.no }} />   /* 처리하면 'approval-changed' 로 목록도 새로고침 */
          : <DocDetail key={`d:${selected.no}`} docno={selected.no} setup={setup} onRewrite={onRewrite} onWithdrawn={onWithdrawn} />}
    </Paper>
  </div>;
}

export default function EApproval({ box = 'write' }) {
  const location = useLocation();
  const navigate = useNavigate();
  const tab = EAPPROVAL_BOXES[box] ? box : 'write';
  const access = useContext(MenuAccessContext);
  // 메뉴권한은 화면마다 (0028 · 0036): 문서작성 · 임시저장함 · 보낸문서함 · 결재대기함 · 결재완료함. 다른 화면으로 넘어가는 흐름은 그 화면 권한이 있을 때만.
  const master = access.companyid === '001' && access.authority === 'MASTER';
  const can = {
    write: master || (access.menuids || []).includes('EAPPROVAL'),
    drafts: master || (access.menuids || []).includes('EAPPROVAL_DRAFTS'),
    mine: master || (access.menuids || []).includes('EAPPROVAL_MINE'),
    inbox: master || (access.menuids || []).includes('EAPPROVAL_INBOX'),
    done: master || (access.menuids || []).includes('EAPPROVAL_DONE'),
  };
  const hasDoc = can[tab];   // 이 화면에서 결재 문서를 다루는지 (결재대기함 · 결재완료함 · 보낸문서함은 권한이 없으면 통제 건만)
  const canOpen = (key) => can[key] || ((key === 'inbox' || key === 'done') && access.control?.inbox) || (key === 'mine' && access.control?.mine);
  const withBox = tab === 'inbox' || tab === 'done' || tab === 'mine';   // 결재 문서 + 통제 한 목록
  // 다른 화면(알림 · 승인요청 안내)에서 골라 온 것: 문서 { doc } · 통제 요청 { request }
  const initialPick = location.state?.request?.requestno ? { kind: 'control', no: location.state.request.requestno, item: location.state.request }
    : location.state?.doc?.docno ? { kind: 'doc', no: location.state.doc.docno } : null;
  const [setup, setSetup] = useState(null);
  const [draft, setDraft] = useState(() => location.state?.rewrite || null);   // 문서작성에 채울 내용 (보낸문서함 → 다시 작성)
  const [editDraft, setEditDraft] = useState(null);  // 임시저장함에서 고치는 문서
  const [writeKey, setWriteKey] = useState(0);
  const [reloadKey, setReloadKey] = useState(0);
  const loadSetup = useCallback(async () => {
    try {
      const { data } = await axios.get('/api/eapproval/forms', authConfig());
      setSetup(data);
    } catch (error) {
      notifications.show({ title: '전자결재 조회 실패', message: errorText(error), color: 'red' });
      setSetup({ forms: [] });
    }
  }, []);
  // 양식 · 결재선은 전자결재 권한이 있을 때만 읽는다 (통제만 보는 직원은 부르지 않음)
  const runSetup = useEffectEvent(() => { if (hasDoc) void loadSetup(); });
  useEffect(() => { runSetup(); }, [hasDoc]);
  usePageReactivated(() => { if (hasDoc) void loadSetup(); });
  useErpPageRibbon({ onSearch: () => { setReloadKey((v) => v + 1); if (hasDoc) void loadSetup(); } });

  const goBox = (key, state) => { if (canOpen(key)) navigate(EAPPROVAL_BOXES[key].path, state ? { state } : undefined); };
  const openWrite = can.write ? (next) => goBox('write', { rewrite: next }) : undefined;
  // 임시저장 문서는 임시저장함 안에서 연다
  const openDraft = async (docno) => {
    try {
      const { data } = await axios.get(`/api/eapproval/docs/${encodeURIComponent(docno)}`, authConfig());
      setEditDraft({ docno: data.docno, formcode: data.formcode, content: data.content });
    } catch (error) {
      notifications.show({ title: '문서 조회 실패', message: errorText(error), color: 'red' });
    }
  };
  // 문서작성: 신청 → 보낸문서함, 임시저장 → 임시저장함 (작성 칸은 비운다)
  const onSaved = (kind) => {
    void loadSetup();
    setDraft(null);
    setWriteKey((v) => v + 1);
    goBox(kind === 'submit' ? 'mine' : 'drafts');
  };
  // 임시저장함에서 고치던 문서: 신청 → 보낸문서함, 저장 · 삭제 → 임시저장함 목록
  const onDraftSaved = (kind) => {
    void loadSetup();
    setEditDraft(null);
    if (kind === 'submit') goBox('mine');
  };
  // 회수 → 임시저장함 목록
  const onWithdrawn = () => { setEditDraft(null); if (tab !== 'drafts') goBox('drafts'); };

  return <Box className={`${sharedClasses.pageShell} ${classes.page} ${simpleTheme.simple} ${own.page}`}>
    <Box component="nav" aria-label="현재 위치" className={classes.pageBreadcrumb}>
      <Group className={classes.breadcrumbTrail} gap={7}>
        <Text component="span" className={classes.breadcrumbParent}>결재</Text>
        <Text component="span" className={classes.breadcrumbChevron}>›</Text>
        <Text component="span" className={classes.breadcrumbCurrent}>{EAPPROVAL_BOXES[tab].label}</Text>
        {tab === 'drafts' && editDraft && <><Text component="span" className={classes.breadcrumbChevron}>›</Text><Text component="span" className={classes.breadcrumbCurrent}>{editDraft.docno}</Text></>}
      </Group>
    </Box>
    <div className={own.body}>
      {withBox
        ? (hasDoc && !setup ? <div className={own.empty}><Loader size="sm" color="red" /></div>
          : <BoxTab key={initialPick ? `${tab}:${location.key}` : tab} box={tab === 'inbox' ? 'todo' : tab}   /* 알림 · 팝업에서 골라 오면 그 건을 선택한 채 다시 연다 */ setup={setup} hasDoc={hasDoc} reloadKey={reloadKey} onWithdrawn={onWithdrawn}
            onRewrite={openWrite && ((doc) => openWrite({ formcode: doc.formcode, content: doc.content }))} initial={initialPick} />)
        : !setup ? <div className={own.empty}><Loader size="sm" color="red" /></div> : <>
        {tab === 'write' && <WriteTab key={writeKey} setup={setup} draft={draft} onSaved={onSaved} />}
        {tab === 'drafts' && (editDraft
          ? <WriteTab key={editDraft.docno} setup={setup} draft={editDraft} onSaved={onDraftSaved} onBack={() => setEditDraft(null)} />
          : <ListTab key="drafts" box="drafts" setup={setup} reloadKey={reloadKey} onOpenDraft={openDraft} />)}
      </>}
    </div>
  </Box>;
}
