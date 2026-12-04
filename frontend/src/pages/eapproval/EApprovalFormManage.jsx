// 양식관리 (메뉴: 결재 › 결재 관리 › 양식관리, 권한은 결재·통제 설정의 양식·결재선(EAPPROVAL_FORM)과 같다)
// 배치 · 글자 · 입력칸: 급여등록과 같은 모양 — 왼쪽 양식 목록 / 오른쪽 선택한 양식, 아래 고정 줄에 삭제 · 저장
//  양식 추가 · 추가 양식: 3칸 [목록 | 입력칸 · HTML 서식 탭 | 미리보기] — 고치면 미리보기가 바로 바뀐다. 기본 양식은 2칸 [목록 | 안내].
//   항목: 양식 이름 + 항목 표(엑셀처럼 바로 입력: 항목명 · 종류 · 필수 · 보기 · 순서) + [+ 제목 · 내용 · 기간 …] 바로 넣기
//   미리보기: 직원 작성 화면 그대로 · HTML: 서식 코드 + 아래 미리보기 (비워 두면 항목 순서대로 자동 배치)
//  기본 양식(휴가 · 출장 · 업무보고)은 시스템에 등록된 양식이라 안내 글만 보인다.
//  새 양식은 '사용 안 함'으로 만들어진다 → 결재·통제 설정에서 결재선을 정하고 사용을 켜면 새 문서 작성에 양식 탭으로 나온다
// 서버: backend/services/eapproval/EApproval.py (admin_settings · create_form · update_form · delete_form)
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Box, Modal, Text } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import usePageReactivated from '../../components/common/usePageReactivated';
import ConfirmDeleteModal from '../../components/common/ConfirmDeleteModal';
import UnsavedConfirmModal from '../../components/common/UnsavedConfirmModal';
import { ColumnResizeHandle, pickerClasses, useResizableColumns } from '../../components/common/PickerModal';
import { apiErrorMessage } from '../../utils/apiError';
import { useUnsavedChanges } from '../../utils/dirtyRegistry';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/User.module.css';
import pc from '../../styles/pages/Payroll.module.css';
import ea from '../../styles/pages/EApproval.module.css';
import { COLUMN_TYPE_LABELS, CustomFields, FIELD_TYPE_LABELS, unknownPlaceholders } from './CustomFormView';

const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const SAMPLE = `<table style="width:100%; border-collapse:collapse" border="1" cellpadding="8">
  <tr><th style="width:120px; background:#f3f4f6">제목</th><td>{{제목}}</td></tr>
  <tr><th style="background:#f3f4f6">내용</th><td>{{내용}}</td></tr>
</table>`;
// [+ 추가] 바로 넣기: 자주 쓰는 이름 + 종류
const QUICK_ADD = [
  { label: '제목', type: 'text', required: true },
  { label: '내용', type: 'textarea', required: true },
  { label: '기간', type: 'period' },
  { label: '날짜', type: 'date' },
  { label: '금액', type: 'money' },
  { label: '수량', type: 'number' },
  { label: '구분', type: 'select' },
  { label: '품목표', type: 'table', columns: [{ key: 'c1', label: '품목', type: 'text' }, { key: 'c2', label: '수량', type: 'number' }, { key: 'c3', label: '단가', type: 'money' },
    { key: 'c4', label: '금액', type: 'calc', of: ['c2', 'c3'] }] },
  { label: '비고', type: 'text' },
];
// 종류를 '표'로 바꿨는데 열이 없으면 넣어 두는 열
const DEFAULT_COLUMNS = [{ key: 'c1', label: '항목', type: 'text' }, { key: 'c2', label: '금액', type: 'money' }];
// 종류 고르기: 무엇을 입력하는 칸인지 같이 보여 준다
const TYPE_HINTS = { text: '글자 (한 줄)', textarea: '긴글 (여러 줄)', number: '숫자', money: '금액 (원)', date: '날짜', period: '기간 (시작~끝)', select: '선택 (보기)', table: '표 (여러 줄)' };
const COLUMN_HINTS = { text: '글자', number: '숫자', money: '금액', date: '날짜', calc: '계산 (A×B)' };
// 열 key: 화면에서 c1, c2 … 를 붙인다 (계산 열이 key 로 다른 열을 가리킨다)
const nextColumnKey = (columns) => `c${Math.max(0, ...columns.map((c) => Number(/^c(\d+)$/.exec(c.key || '')?.[1] || 0))) + 1}`;
const numericColumns = (columns) => columns.filter((c) => c.type === 'number' || c.type === 'money');
const FILTERS = [{ key: 'all', label: '전체' }, { key: 'basic', label: '기본' }, { key: 'custom', label: '추가' }];
const LIST_COLUMNS = [
  { key: 'name', label: '양식', width: 220 },
  { key: 'use', label: '사용', width: 72 },
];

// 입력칸 표 열: 칸 이름은 남는 폭을 모두 쓰고, 나머지는 머리글 오른쪽 끝을 끌어 너비 조절(두 번 누르면 원래대로).
// 선택 칸의 보기 · 표의 열은 그 칸 바로 아래 줄에서 정한다.
const FIELD_COLUMNS = [
  { key: 'no', label: 'No', width: 36, minWidth: 32 },
  { key: 'label', label: '칸 이름', flex: true, minWidth: 96 },
  { key: 'type', label: '입력 방식', width: 124, minWidth: 100 },
  { key: 'required', label: '필수', width: 44, minWidth: 40 },
  { key: 'tools', label: '', width: 76, minWidth: 72 },
];
const field = (patch = {}) => ({ key: '', label: '', type: 'text', required: false, options: [], columns: [], ...patch });
const toDraft = (form) => ({
  name: form?.formname || '',
  category: form?.category || '',   // 분류 코드 (비면 화면이 첫 분류로)
  fields: form?.fields?.length ? form.fields.map((f) => field(f)) : [field({ label: '제목', required: true }), field({ label: '내용', type: 'textarea', required: true })],
  template: form?.template || '',
});
// 같은 이름이 있으면 '금액 2' 처럼 번호를 붙인다
const uniqueLabel = (label, fields) => {
  const used = new Set(fields.map((f) => f.label.trim()));
  if (!used.has(label)) return label;
  let n = 2;
  while (used.has(`${label} ${n}`)) n += 1;
  return `${label} ${n}`;
};

export default function EApprovalFormManage() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [filter, setFilter] = useState('all');
  const [selected, setSelected] = useState('');   // 선택한 양식 코드
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState(null);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [mode, setMode] = useState('fields');      // fields 항목 · preview 미리보기 · html HTML 서식
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [ask, setAsk] = useState(null);            // 저장 안 한 내용 확인 창: { action }
  const [previewValues, setPreviewValues] = useState({});
  const templateRef = useRef(null);
  const loadSeq = useRef(0);
  const cols = useResizableColumns(LIST_COLUMNS);
  const fieldCols = useResizableColumns(FIELD_COLUMNS);


  const forms = useMemo(() => data?.forms || [], [data]);
  const canTemplate = Boolean(data?.can_template);
  const categories = useMemo(() => data?.categories || [], [data]);   // [{ code, name }] — 분류 관리에서 바꾼다
  const categoryName = (code) => categories.find((c) => c.code === code)?.name || '';
  const defaultCategory = categories.find((c) => c.code === 'GEN')?.code || categories[0]?.code || '';
  const [catEdit, setCatEdit] = useState(null);   // 분류 관리 창: [{ code, name }]
  const [catSaving, setCatSaving] = useState(false);
  const current = forms.find((f) => f.formcode === selected) || null;
  const customCount = forms.filter((f) => f.custom).length;
  const shown = forms.filter((f) => (filter === 'all' ? true : filter === 'custom' ? f.custom : !f.custom));
  // 추가 양식: 평소에는 기본 양식처럼 안내 카드, [수정]을 누르면 편집(입력칸 · 미리보기 3칸). 양식 추가는 바로 편집.
  const [editing, setEditing] = useState(false);
  const editable = adding || (Boolean(current?.custom) && editing);

  const reset = (form, isNew = false) => {
    setSelected(isNew ? '' : form?.formcode || '');
    setAdding(isNew);
    setEditing(isNew);
    setDraft(isNew || form?.custom ? toDraft(isNew ? null : form) : null);
    setMode('fields');
    setPreviewValues({});
    setDirty(false);
  };

  const load = useCallback(async (keep = null) => {
    const seq = ++loadSeq.current;
    setLoading(true);
    try {
      const { data: result } = await axios.get('/api/eapproval/admin', authConfig());
      if (seq !== loadSeq.current) return;
      setData(result);
      const target = result.forms.find((f) => f.formcode === keep) || (keep === null ? result.forms.find((f) => f.custom) || result.forms[0] : null);
      setSelected(target?.formcode || '');
      setAdding(false);
      setEditing(false);
      setDraft(target?.custom ? toDraft(target) : null);
      setMode('fields');
      setPreviewValues({});
      setDirty(false);
    } catch (error) {
      if (seq === loadSeq.current) notifications.show({ title: '양식을 불러오지 못했습니다', message: apiErrorMessage(error, '양식을 불러오지 못했습니다.'), color: 'red' });
    } finally { if (seq === loadSeq.current) setLoading(false); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  usePageReactivated(() => { if (!dirty) void load(selected || null); });
  useUnsavedChanges(dirty);

  const withLeave = (action) => { if (!dirty) action(); else setAsk({ action }); };
  const select = (form) => { if (form.formcode !== selected || adding) withLeave(() => reset(form)); };
  const startAdd = () => withLeave(() => { reset(null, true); setFilter((f) => (f === 'basic' ? 'all' : f)); });

  // ── 편집 ──
  const patch = (next) => { setDirty(true); setDraft((d) => ({ ...d, ...next })); };
  const setField = (index, next) => patch({ fields: draft.fields.map((f, i) => (i === index ? { ...f, ...next } : f)) });
  const moveField = (index, diff) => {
    const target = index + diff;
    if (target < 0 || target >= draft.fields.length) return;
    const list = [...draft.fields];
    [list[index], list[target]] = [list[target], list[index]];
    patch({ fields: list });
  };
  const setType = (index, type) => {
    const item = draft.fields[index];
    setField(index, { type, ...(type === 'table' && !item.columns?.length ? { columns: DEFAULT_COLUMNS.map((c) => ({ ...c })) } : {}) });
  };
  // 표 열: 이름 · 종류(계산이면 곱할 두 열) · 빼기 · 추가. key 없는 예전 열에는 먼저 key 를 붙인다.
  const columnsOf = (index) => {
    const list = [...(draft.fields[index].columns || [])];
    list.forEach((c, i) => { if (!c.key) list[i] = { ...c, key: nextColumnKey(list) }; });
    return list;
  };
  const setColumn = (index, ci, next) => {
    const list = columnsOf(index);
    let column = { ...list[ci], ...next };
    if (next.type === 'calc' && !column.of?.length) column = { ...column, of: numericColumns(list).filter((c) => c.key !== column.key).slice(0, 2).map((c) => c.key) };
    setField(index, { columns: list.map((c, i) => (i === ci ? column : c)) });
  };
  const setCalcOf = (index, ci, pos, key) => {
    const list = columnsOf(index);
    const of = [...(list[ci].of || ['', ''])];
    of[pos] = key;
    setField(index, { columns: list.map((c, i) => (i === ci ? { ...c, of } : c)) });
  };
  const addColumn = (index) => {
    const list = columnsOf(index);
    if (list.length >= 10) return;
    setField(index, { columns: [...list, { key: nextColumnKey(list), label: uniqueLabel('열', list), type: 'text' }] });
  };
  const removeColumn = (index, ci) => {
    const list = columnsOf(index);
    const gone = list[ci].key;
    // 지운 열을 쓰던 계산 열은 그 자리를 비운다 (다시 고르게)
    setField(index, { columns: list.filter((_, i) => i !== ci).map((c) => (c.type === 'calc' ? { ...c, of: (c.of || []).map((k) => (k === gone ? '' : k)) } : c)) });
  };
  const addField = (preset) => {
    if (draft.fields.length >= 30) return;
    patch({ fields: [...draft.fields, field({ ...preset, columns: (preset.columns || []).map((c) => ({ ...c })), label: uniqueLabel(preset.label, draft.fields) })] });
  };
  const htmlOn = canTemplate && Boolean(draft?.template.trim());

  const previewForm = useMemo(() => ({
    template: canTemplate ? draft?.template || '' : '',
    fields: (draft?.fields || []).filter((f) => f.label.trim()).map((f, i) => ({ ...f, key: f.key || `new${i}`, label: f.label.trim(), options: (f.options || []).filter(Boolean),
      columns: (f.columns || []).filter((c) => c.label.trim()).map((c, ci) => ({ ...c, key: c.key || `nc${ci}`, label: c.label.trim() })) })),
  }), [canTemplate, draft]);
  const unknown = htmlOn ? unknownPlaceholders(draft.template, previewForm.fields) : [];
  const insertPlaceholder = (label) => {
    const el = templateRef.current;
    const text = `{{${label}}}`;
    const start = el?.selectionStart ?? draft.template.length;
    const end = el?.selectionEnd ?? draft.template.length;
    patch({ template: draft.template.slice(0, start) + text + draft.template.slice(end) });
    window.requestAnimationFrame(() => { el?.focus(); el?.setSelectionRange(start + text.length, start + text.length); });
  };

  const canSave = Boolean(draft && editable && draft.name.trim() && draft.fields.some((f) => f.label.trim()));
  const save = useCallback(async () => {
    if (!canSave || saving) return;
    setSaving(true);
    try {
      const body = { formname: draft.name.trim(), category: draft.category || defaultCategory, template: htmlOn ? draft.template : '',
        fields: draft.fields.filter((f) => f.label.trim()).map((f) => ({ key: f.key || undefined, label: f.label.trim(), type: f.type, required: f.required,
          options: f.type === 'select' ? (f.options || []).filter(Boolean) : undefined,
          columns: f.type === 'table' ? (f.columns || []).filter((c) => c.label.trim()).map((c) => ({ key: c.key || undefined, label: c.label.trim(), type: c.type,
            of: c.type === 'calc' ? c.of : undefined })) : undefined })) };
      const { data: result } = adding
        ? await axios.post('/api/eapproval/admin/forms', body, authConfig())
        : await axios.put(`/api/eapproval/admin/forms/${encodeURIComponent(selected)}`, body, authConfig());
      notifications.show({ title: adding ? '양식을 추가했습니다' : '저장했습니다', color: 'teal',
        message: adding ? `${body.formname} 양식을 추가했습니다. 결재·통제 설정에서 결재선을 지정하고 사용을 켜면 새 문서 작성에 표시됩니다.` : `${body.formname} 양식을 저장했습니다.` });
      if (result.problems?.length) notifications.show({ title: 'HTML 서식 확인', color: 'yellow', message: `항목에 없는 이름이 있습니다: ${result.problems.map((p) => `{{${p}}}`).join(', ')}` });
      setDirty(false);
      await load(result.formcode);
    } catch (error) {
      notifications.show({ title: '저장하지 못했습니다', message: apiErrorMessage(error, '양식을 저장하지 못했습니다.'), color: 'red' });
    } finally { setSaving(false); }
  }, [adding, canSave, defaultCategory, draft, htmlOn, load, saving, selected]);

  const canDelete = Boolean(current?.custom && !adding && !current.doc_count);
  // 기본 양식 분류: 고르면 바로 저장 (입력칸은 그대로)
  const saveCategory = async (category) => {
    try {
      await axios.put(`/api/eapproval/admin/forms/${encodeURIComponent(selected)}/category`, { category }, authConfig());
      setData((cur) => ({ ...cur, forms: cur.forms.map((f) => (f.formcode === selected ? { ...f, category } : f)) }));
      notifications.show({ title: '분류를 저장했습니다', message: `${current?.formname || ''} → ${categoryName(category)}`, color: 'teal' });
    } catch (error) {
      notifications.show({ title: '분류를 저장하지 못했습니다', message: apiErrorMessage(error, '분류를 저장하지 못했습니다.'), color: 'red' });
    }
  };
  // 분류 관리: 이름 · 순서 · 추가 · 삭제(쓰는 양식이 있으면 서버가 막는다)
  const openCategories = () => setCatEdit(categories.map((c) => ({ ...c })));
  const moveCategory = (index, diff) => setCatEdit((list) => {
    const target = index + diff;
    if (target < 0 || target >= list.length) return list;
    const next = [...list];
    [next[index], next[target]] = [next[target], next[index]];
    return next;
  });
  const usedBy = (code) => forms.filter((f) => f.category === code).map((f) => f.formname);
  const saveCategories = async () => {
    setCatSaving(true);
    try {
      await axios.put('/api/eapproval/admin/categories', { items: catEdit.map((c) => ({ code: c.code || undefined, name: c.name.trim() })) }, authConfig());
      notifications.show({ title: '분류를 저장했습니다', message: `분류 ${catEdit.length}개를 저장했습니다.`, color: 'teal' });
      setCatEdit(null);
      if (dirty) {   // 고치던 양식은 그대로 두고 분류 목록만 새로
        const { data: result } = await axios.get('/api/eapproval/admin', authConfig());
        setData((cur) => ({ ...cur, categories: result.categories, forms: result.forms }));
      } else {
        await load(adding ? null : selected || null);
      }
    } catch (error) {
      notifications.show({ title: '분류를 저장하지 못했습니다', message: apiErrorMessage(error, '분류를 저장하지 못했습니다.'), color: 'red' });
    } finally { setCatSaving(false); }
  };
  const remove = async () => {
    setSaving(true);
    try {
      await axios.delete(`/api/eapproval/admin/forms/${encodeURIComponent(selected)}`, authConfig());
      notifications.show({ title: '삭제했습니다', message: `${current?.formname || ''} 양식을 삭제했습니다.`, color: 'teal' });
      setDeleteOpen(false);
      setDirty(false);
      await load();
    } catch (error) {
      notifications.show({ title: '삭제하지 못했습니다', message: apiErrorMessage(error, '양식을 삭제하지 못했습니다.'), color: 'red' });
    } finally { setSaving(false); }
  };
  const cancel = () => withLeave(() => (adding ? reset(forms.find((f) => f.custom) || forms[0]) : reset(current)));

  useErpPageRibbon({
    onSearch: () => withLeave(() => { void load(selected || null); }),
    onAdd: data ? startAdd : undefined,
    onSave: canSave && (dirty || adding) && !saving ? save : undefined,
    onDelete: canDelete ? () => setDeleteOpen(true) : undefined,
    useSaveColor: false,
  });

  const modes = [['fields', '입력칸'], ...(canTemplate ? [['html', 'HTML 서식']] : [])];
  const preview = <div className={`${ea.fePaper} ${ea.fmSheet}`}>
    <h4>{draft?.name.trim() || '양식 이름'}</h4>
    <div className={`${ea.fieldGrid} ${ea.fmSheetGrid}`}>
      <CustomFields form={previewForm} values={previewValues} setValue={(key, v) => setPreviewValues((cur) => ({ ...cur, [key]: v }))} />
    </div>
  </div>;

  return <Box className={`${simpleTheme.simple} ${simpleTheme.noIcons} ${sharedClasses.pageShell} ${classes.page}`}>
    <Box component="nav" className={classes.breadcrumb}>
      <Text component="span" className={classes.breadcrumbParent}>결재</Text>
      <Text component="span" className={classes.breadcrumbChevron}>›</Text>
      <Text component="span" className={classes.breadcrumbCurrent}>양식관리</Text>
    </Box>

    <div className={`${pc.entryLayout} ${ea.fmLayout} ${editable ? ea.fmLayout3 : ''}`}>
      {/* 왼쪽: 양식 목록 */}
      <section className={pc.listCard}>
        <div className={pc.listHead}>
          <div className={pc.tabs} role="tablist">
            {FILTERS.map((f) => {
              const count = f.key === 'all' ? forms.length : f.key === 'custom' ? customCount : forms.length - customCount;
              return <button key={f.key} type="button" role="tab" aria-selected={filter === f.key} className={filter === f.key ? pc.tabOn : ''} onClick={() => setFilter(f.key)}>
                {f.label} <span>{count}</span>
              </button>;
            })}
          </div>
          <button type="button" className={`${pc.btn} ${pc.btnNavy} ${pc.btnSmall}`} onClick={startAdd} disabled={!data}>양식 추가</button>
        </div>
        <div className={pc.gridWrap}>
          <table className={pc.grid} style={{ width: `max(100%, ${cols.tableWidth}px)` }}>
            <colgroup>{LIST_COLUMNS.map((c) => <col key={c.key} data-column-key={c.key} style={{ width: cols.widthOf(c) }} />)}</colgroup>
            <thead><tr>{LIST_COLUMNS.map((c) => <th key={c.key} className={pickerClasses.resizableHead}>{c.label}<ColumnResizeHandle column={c} columns={cols} /></th>)}</tr></thead>
            <tbody>
              {adding && <tr className={pc.selected}><td className={pc.center}><b className={pc.name}>{draft?.name.trim() || '새 양식'}</b></td>
                <td className={`${pc.center} ${pc.stateTodo}`}>-</td></tr>}
              {shown.map((form) => <tr key={form.formcode} className={form.formcode === selected && !adding ? pc.selected : ''} onClick={() => select(form)}>
                <td className={pc.center} title={form.formname}><b className={pc.name}>{form.formname}</b>{!form.custom && <span className={ea.cfTag}>기본</span>}</td>
                <td className={`${pc.center} ${form.useyn ? pc.stateDone : pc.stateTodo}`}>{form.useyn ? '사용' : '미사용'}</td>
              </tr>)}
              {!shown.length && !adding && <tr><td colSpan={LIST_COLUMNS.length} className={pc.emptyCell}>
                {loading ? '불러오는 중…' : filter === 'custom' ? '추가한 양식이 없습니다.' : '양식이 없습니다.'}</td></tr>}
            </tbody>
          </table>
        </div>
        {/* 분류: 새 문서 작성 화면에서 양식 카드를 묶는 이름 */}
        <div className={`${pc.saveBar} ${ea.fmCatBar}`}>
          <span>분류 <b>{categories.length}</b>개 · {categories.map((c) => c.name).join(' · ')}</span>
          <button type="button" className={`${pc.btn} ${pc.btnGray} ${pc.btnSmall}`} onClick={openCategories} disabled={!data}>분류 관리</button>
        </div>
      </section>

      {/* 가운데: 선택한 양식 (기본 양식 안내는 내용 크기만큼의 작은 카드) */}
      <section className={`${pc.detailCard} ${!editable && current ? ea.fmCompact : ''}`}>
        {!adding && !current ? <div className={pc.placeholder}>{loading ? '불러오는 중…' : '왼쪽 목록에서 양식을 선택하세요.'}</div>
          : !editable ? <>
            {/* 안내 카드: 기본 양식(보기만) · 추가 양식(저장된 모양, [수정]으로 편집) */}
            <div className={`${pc.personHead} ${ea.fmHead}`}>
              <h3>{current.formname}</h3>
            </div>
            <div className={pc.detailScroll}>
              <dl className={ea.fmInfo}>
                <div><dt>구분</dt><dd>{current.custom ? <>추가 양식 <small>회사에서 만든 양식</small></> : <>기본 양식 <small>시스템에 처음부터 등록된 양식</small></>}</dd></div>
                <div><dt>분류</dt><dd>
                  <select className={`${pc.input} ${ea.fmCategory}`} value={current.category || defaultCategory} aria-label="분류" onChange={(e) => { void saveCategory(e.currentTarget.value); }}>
                    {categories.map((c) => <option key={c.code} value={c.code}>{c.name}</option>)}
                  </select><small>새 문서 작성 화면에서 이 분류로 묶여 표시됩니다 · 선택하면 바로 저장됩니다</small></dd></div>
                {current.custom
                  ? <div><dt>입력칸</dt><dd>{(current.fields || []).map((f) => f.label).join(' · ') || '-'} <small>{(current.fields || []).length}개{current.template ? ' · HTML 서식 사용' : ''}</small></dd></div>
                  : <div><dt>항목</dt><dd>수정 불가 <small>기본 양식은 항목 구성을 변경할 수 없습니다</small></dd></div>}
                <div><dt>사용 · 결재선</dt><dd>결재·통제 설정에서 지정합니다</dd></div>
              </dl>
              {current.custom
                ? <div className={ea.fmInfoActions}>
                  <button type="button" className={`${pc.btn} ${pc.btnGray}`} onClick={() => setDeleteOpen(true)} disabled={saving || !canDelete}
                    title={current.doc_count ? '이 양식으로 작성한 문서가 있어 삭제할 수 없습니다. 결재·통제 설정에서 사용을 해제하세요.' : undefined}>삭제</button>
                  <button type="button" className={`${pc.btn} ${pc.btnRed}`} onClick={() => { setDraft(toDraft(current)); setMode('fields'); setPreviewValues({}); setDirty(false); setEditing(true); }}>수정</button>
                </div>
                : <p className={ea.fmInfoFoot}>다른 입력칸이 필요하면 왼쪽 위 [양식 추가]로 새 양식을 만드세요.</p>}
            </div>
          </> : <>
            <div className={`${pc.personHead} ${ea.fmHead}`}>
              <h3>{adding ? '새 양식' : current.formname}</h3>
              {dirty && <span className={pc.dirtyMark}>변경됨</span>}
              <div className={`${pc.tabs} ${ea.fmTabs}`} role="tablist">
                {modes.map(([key, label]) => <button key={key} type="button" role="tab" aria-selected={mode === key} className={mode === key ? pc.tabOn : ''} onClick={() => setMode(key)}>{label}</button>)}
              </div>
            </div>

            <div className={pc.detailScroll}>
              {mode === 'fields' && <>
                <div className={pc.inlineFields}>
                  <label className={pc.grow}><span>양식 이름</span>
                    <input className={pc.input} value={draft.name} maxLength={100} placeholder="예: 구매요청서" aria-label="양식 이름" autoFocus={adding}
                      onChange={(e) => patch({ name: e.currentTarget.value })} /></label>
                  <label><span>분류</span>
                    <select className={`${pc.input} ${ea.fmCategory}`} value={draft.category || defaultCategory} aria-label="분류" onChange={(e) => patch({ category: e.currentTarget.value })}>
                      {categories.map((c) => <option key={c.code} value={c.code}>{c.name}</option>)}
                    </select></label>
                </div>

                <div className={pc.itemHead}><h4>입력칸</h4><span>{draft.fields.length}개</span></div>
                <div className={ea.fmGridWrap}><table className={`${pc.grid} ${pc.editGrid} ${ea.fmGrid}`}
                  style={{ width: '100%', minWidth: FIELD_COLUMNS.reduce((sum, c) => sum + (c.flex ? c.minWidth : fieldCols.widthOf(c)), 0) }}>
                  <colgroup>{FIELD_COLUMNS.map((c) => <col key={c.key} data-column-key={c.key} style={c.flex ? undefined : { width: fieldCols.widthOf(c) }} />)}</colgroup>
                  <thead><tr>{FIELD_COLUMNS.map((c) => <th key={c.key} className={c.flex || c.key === 'tools' ? '' : pickerClasses.resizableHead}>{c.label}
                    {!c.flex && c.key !== 'tools' && <ColumnResizeHandle column={c} columns={fieldCols} />}</th>)}</tr></thead>
                  <tbody>
                    {draft.fields.map((item, index) => [<tr key={item.key || `n${index}`}>
                      <td className={pc.center}>{index + 1}</td>
                      <td className={pc.editCell}><input className={pc.input} value={item.label} maxLength={50} placeholder="칸 이름 (예: 제목)" aria-label={`${index + 1}번 칸 이름`}
                        onChange={(e) => setField(index, { label: e.currentTarget.value })} /></td>
                      <td className={pc.editCell}><select className={pc.input} value={item.type} aria-label={`${index + 1}번 종류`} onChange={(e) => setType(index, e.currentTarget.value)}>
                        {Object.keys(FIELD_TYPE_LABELS).map((value) => <option key={value} value={value}>{TYPE_HINTS[value] || FIELD_TYPE_LABELS[value]}</option>)}
                      </select></td>
                      <td className={pc.center}><input type="checkbox" className={ea.fmCheck} checked={item.required} aria-label={`${index + 1}번 필수`}
                        onChange={(e) => setField(index, { required: e.currentTarget.checked })} /></td>
                      <td className={`${pc.center} ${ea.fmTools}`}>
                        <button type="button" onClick={() => moveField(index, -1)} disabled={index === 0} aria-label="위로" title="위로">↑</button>
                        <button type="button" onClick={() => moveField(index, 1)} disabled={index === draft.fields.length - 1} aria-label="아래로" title="아래로">↓</button>
                        <button type="button" onClick={() => patch({ fields: draft.fields.filter((_, i) => i !== index) })} disabled={draft.fields.length === 1} aria-label="삭제" title="삭제">×</button>
                      </td>
                    </tr>,
                    // 선택 칸: 바로 아래에 보기 (쉼표로 구분)
                    item.type === 'select' && <tr key={`${item.key || `n${index}`}-opts`} className={ea.fmColsRow}>
                      <td />
                      <td colSpan={4}>
                        <div className={ea.fmColBox}>
                          <div className={ea.fmColTitle}><b>{item.label.trim() || '선택'}</b> 의 보기 <span>쉼표로 구분 · 작성자가 이 중 하나를 선택합니다</span></div>
                          <input className={`${pc.input} ${(item.options || []).some((o) => o.trim()) ? '' : ea.fmNeed}`} value={(item.options || []).join(', ')}
                            placeholder="예: 소모품, 설비, 기타" aria-label={`${index + 1}번 보기`}
                            onChange={(e) => setField(index, { options: e.currentTarget.value.split(',').map((o) => o.trimStart()) })} />
                        </div>
                      </td>
                    </tr>,
                    // 표 항목: 바로 아래에 열 목록 (한 줄에 열 하나: 열 이름 | 입력 방식 | 계산식 | 빼기)
                    item.type === 'table' && <tr key={`${item.key || `n${index}`}-cols`} className={ea.fmColsRow}>
                      <td />
                      <td colSpan={4}>
                        <div className={ea.fmColBox}>
                          <div className={ea.fmColTitle}><b>{item.label.trim() || '표'}</b> 의 열 <span>{item.columns.length}개 · 작성자가 줄을 늘려 입력합니다</span></div>
                          <div className={`${ea.fmColLine} ${ea.fmColHead}`}><span>열 이름</span><span>입력 방식</span><span /></div>
                          {item.columns.map((column, ci) => {
                            const nums = numericColumns(item.columns).filter((c) => c.key && c.key !== column.key);
                            return <div key={column.key || `c${ci}`} className={ea.fmColLine}>
                              <input className={pc.input} value={column.label} maxLength={50} placeholder="열 이름" aria-label={`${item.label} ${ci + 1}번 열 이름`}
                                onChange={(e) => setColumn(index, ci, { label: e.currentTarget.value })} />
                              <select className={pc.input} value={column.type} aria-label={`${item.label} ${ci + 1}번 열 입력 방식`} onChange={(e) => setColumn(index, ci, { type: e.currentTarget.value })}>
                                {Object.keys(COLUMN_TYPE_LABELS).map((value) => <option key={value} value={value}>{COLUMN_HINTS[value] || COLUMN_TYPE_LABELS[value]}</option>)}
                              </select>
                              <button type="button" className={ea.fmColDel} aria-label="열 삭제" title="열 삭제" disabled={item.columns.length === 1}
                                onClick={() => removeColumn(index, ci)}>×</button>
                              {/* 계산 열만: 바로 아래 줄에 곱할 두 열 (예: = 수량 × 단가) */}
                              {column.type === 'calc' && <div className={ea.fmFormula}>
                                <em>= </em>
                                {[0, 1].map((pos) => [pos === 1 && <em key="x">×</em>,
                                  <select key={pos} className={`${pc.input} ${column.of?.[pos] ? '' : ea.fmCalcEmpty}`} value={column.of?.[pos] || ''} aria-label={`${column.label} 계산 ${pos + 1}번째 열`}
                                    onChange={(e) => setCalcOf(index, ci, pos, e.currentTarget.value)}>
                                    <option value="">열 선택</option>
                                    {nums.map((c) => <option key={c.key} value={c.key}>{c.label || '이름 없음'}</option>)}
                                  </select>])}
                              </div>}
                            </div>;
                          })}
                          {item.columns.length < 10 && <button type="button" className={ea.fmColAdd} onClick={() => addColumn(index)}>+ 열 추가</button>}
                        </div>
                      </td>
                    </tr>,
                    ])}
                  </tbody>
                </table></div>
                {draft.fields.length < 30 && <div className={ea.fmAdd}>
                  <span>칸 추가</span>
                  {QUICK_ADD.map((preset) => <button key={preset.label} type="button" onClick={() => addField(preset)} title={`${FIELD_TYPE_LABELS[preset.type]} 항목`}>{preset.label}</button>)}
                </div>}
                {htmlOn && <p className={ea.fmNote}>HTML 서식을 사용하는 양식입니다. 오른쪽 미리보기에 서식 배치 그대로 표시됩니다.</p>}
              </>}

              {mode === 'html' && <>
                <div className={ea.fmCodeBar}>
                  {previewForm.fields.map((f) => <button key={f.key} type="button" onClick={() => insertPlaceholder(f.label)} title="커서 위치에 삽입">{`{{${f.label}}}`}</button>)}
                  <span className={ea.fmGap} />
                  {draft.template ? <button type="button" className={pc.linkBtn} onClick={() => patch({ template: '' })}>서식 비우기</button>
                    : <button type="button" className={pc.linkBtn} onClick={() => patch({ template: SAMPLE })}>예시 삽입</button>}
                </div>
                <textarea ref={templateRef} className={ea.feCode} rows={12} value={draft.template} spellCheck={false}
                  placeholder={'비워 두면 항목 순서대로 자동 배치됩니다.\n\n<table>\n  <tr><th>제목</th><td>{{제목}}</td></tr>\n</table>'} onChange={(e) => patch({ template: e.currentTarget.value })} />
                {unknown.length > 0 && <p className={ea.feWarn}>항목에 없는 이름: {unknown.map((u) => `{{${u}}}`).join(', ')}</p>}
              </>}
            </div>

            <div className={pc.saveBar}>
              <div className={pc.saveActions}>
                {(adding || dirty || editing) && <button type="button" className={`${pc.btn} ${pc.btnGray}`} onClick={cancel} disabled={saving}>취소</button>}
                {!adding && <button type="button" className={`${pc.btn} ${pc.btnGray}`} onClick={() => setDeleteOpen(true)} disabled={saving || !canDelete}
                  title={current?.doc_count ? '이 양식으로 작성한 문서가 있어 삭제할 수 없습니다. 결재·통제 설정에서 사용을 해제하세요.' : undefined}>삭제</button>}
                <button type="button" className={`${pc.btn} ${pc.btnRed}`} onClick={save} disabled={saving || !canSave || (!dirty && !adding)}>{adding ? '추가' : '저장'}</button>
              </div>
            </div>
          </>}
      </section>

      {/* 세 번째 칸: 미리보기 (양식 추가 · 추가 양식 고칠 때) — 입력칸 · HTML 서식을 고치면 바로 바뀐다 */}
      {editable && <section className={pc.detailCard}>
        <div className={`${pc.personHead} ${ea.fmHead}`}><h3>미리보기</h3><span className={pc.personMeta}>직원 작성 화면</span></div>
        <div className={pc.detailScroll}>{preview}</div>
      </section>}
    </div>

    {/* 분류 관리 창 */}
    <Modal opened={Boolean(catEdit)} onClose={() => { if (!catSaving) setCatEdit(null); }} centered size={440} radius={8} padding={0} withCloseButton={false}
      overlayProps={{ backgroundOpacity: 0.3 }}>
      {catEdit && <div className={ea.catBox}>
        <div className={ea.catHead}><h3>분류 관리</h3><span>새 문서 작성 화면에서 양식을 이 분류로 묶어 표시합니다</span></div>
        <div className={ea.catList}>
          {catEdit.map((c, index) => {
            const used = c.code ? usedBy(c.code) : [];
            return <div key={c.code || `new${index}`} className={ea.catRow}>
              <span className={ea.catNo}>{index + 1}</span>
              <input className={pc.input} value={c.name} maxLength={20} placeholder="분류 이름" aria-label={`${index + 1}번 분류 이름`} autoFocus={!c.code && index === catEdit.length - 1}
                onChange={(e) => { const name = e.currentTarget.value; setCatEdit((list) => list.map((x, i) => (i === index ? { ...x, name } : x))); }} />
              <span className={ea.catUsed} title={used.join(', ')}>{used.length ? `양식 ${used.length}` : ''}</span>
              <div className={ea.fmTools}>
                <button type="button" onClick={() => moveCategory(index, -1)} disabled={index === 0} aria-label="위로" title="위로">↑</button>
                <button type="button" onClick={() => moveCategory(index, 1)} disabled={index === catEdit.length - 1} aria-label="아래로" title="아래로">↓</button>
                <button type="button" onClick={() => setCatEdit((list) => list.filter((_, i) => i !== index))} disabled={catEdit.length === 1 || used.length > 0}
                  aria-label="삭제" title={used.length ? `사용 중인 양식이 있어 삭제할 수 없습니다: ${used.join(', ')}` : '삭제'}>×</button>
              </div>
            </div>;
          })}
        </div>
        {catEdit.length < 20 && <button type="button" className={ea.fmColAdd} onClick={() => setCatEdit((list) => [...list, { code: '', name: '' }])}>+ 분류 추가</button>}
        <p className={ea.catHint}>양식에서 사용 중인 분류는 삭제할 수 없습니다. 양식의 분류를 먼저 변경해 주세요.</p>
        <div className={ea.catFoot}>
          <button type="button" className={`${pc.btn} ${pc.btnGray}`} onClick={() => setCatEdit(null)} disabled={catSaving}>취소</button>
          <button type="button" className={`${pc.btn} ${pc.btnRed}`} onClick={saveCategories} disabled={catSaving || catEdit.some((c) => !c.name.trim())}>저장</button>
        </div>
      </div>}
    </Modal>
    <ConfirmDeleteModal opened={deleteOpen} onClose={() => setDeleteOpen(false)} onConfirm={remove} loading={saving}
      title="양식을 삭제할까요?" target={current?.formname} message="결재선도 함께 삭제되며" />
    <UnsavedConfirmModal opened={Boolean(ask)} onClose={() => setAsk(null)}
      onConfirm={() => { const action = ask?.action; setAsk(null); setDirty(false); action?.(); }} />
  </Box>;
}
