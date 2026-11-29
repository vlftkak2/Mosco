// 양식관리 (메뉴: 결재 › 결재 관리 › 양식관리, 권한은 결재설정 EAPPROVAL_FORM 과 같다)
// 배치: 급여등록과 같은 모양 — 왼쪽 양식 목록(전체 · 기본 · 추가) / 오른쪽 선택한 양식 편집, 아래 고정 줄에 삭제 · 저장
//  추가 양식: 이름 · 입력칸(이름 · 종류 · 필수 · 순서) · (모스코만) HTML 서식 · 미리보기
//  기본 양식(휴가 · 출장 · 업무보고): 입력칸이 정해져 있어 여기서는 보기만
//  새 양식은 '사용 안 함'으로 만들어진다 → 결재설정에서 결재선을 정하고 사용을 켜면 새 문서 작성에 양식 탭으로 나온다
// 서버: backend/services/eapproval/EApproval.py (admin_settings · create_form · update_form · delete_form)
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Box, Text } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import usePageReactivated from '../../components/common/usePageReactivated';
import ConfirmDeleteModal from '../../components/common/ConfirmDeleteModal';
import { ColumnResizeHandle, pickerClasses, useResizableColumns } from '../../components/common/PickerModal';
import { apiErrorMessage } from '../../utils/apiError';
import { useUnsavedChanges } from '../../utils/dirtyRegistry';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/User.module.css';
import pc from '../../styles/pages/Payroll.module.css';
import ea from '../../styles/pages/EApproval.module.css';
import { CustomFields, FIELD_TYPE_LABELS, unknownPlaceholders } from './CustomFormView';

const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const newField = () => ({ key: '', label: '', type: 'text', required: false, options: [] });
const SAMPLE = `<table style="width:100%; border-collapse:collapse" border="1" cellpadding="8">
  <tr><th style="width:120px; background:#f3f4f6">품목</th><td>{{품목}}</td></tr>
  <tr><th style="background:#f3f4f6">금액</th><td>{{금액}}</td></tr>
  <tr><th style="background:#f3f4f6">사유</th><td>{{사유}}</td></tr>
</table>`;
// 기본 양식 입력칸 (보기용 설명)
const BASIC_FIELDS = {
  LEAVE: '휴가 종류 · 신청기간(반차 · 반반차 시간대) · 신청일수 · 신청사유',
  TRIP: '제목 · 출장지 · 출장기간 · 출장목적 · 동행자 · 예상경비',
  REPORT: '보고 종류 · 제목 · 보고 내용',
};
const FILTERS = [{ key: 'all', label: '전체' }, { key: 'basic', label: '기본' }, { key: 'custom', label: '추가' }];
const LIST_COLUMNS = [
  { key: 'name', label: '양식', width: 150 },
  { key: 'kind', label: '구분', width: 56 },
  { key: 'fields', label: '입력칸', width: 60 },
  { key: 'use', label: '사용', width: 60 },
  { key: 'line', label: '결재선', width: 60 },
  { key: 'docs', label: '문서', width: 60 },
];

const kstDate = (value) => (value ? new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul' }).format(new Date(value)) : '');
const toDraft = (form) => ({
  name: form?.formname || '',
  fields: form?.fields?.length ? form.fields.map((f) => ({ ...newField(), ...f })) : [{ ...newField(), label: '제목', required: true }],
  template: form?.template || '',
  useHtml: Boolean(form?.template),
});

export default function EApprovalFormManage() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [filter, setFilter] = useState('all');
  const [selected, setSelected] = useState('');   // 선택한 양식 코드 ('' = 새 양식 추가 중일 때)
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState(null);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [ask, setAsk] = useState(null);           // 저장 안 한 내용 확인 창: { action }
  const [previewValues, setPreviewValues] = useState({});
  const templateRef = useRef(null);
  const loadSeq = useRef(0);
  const cols = useResizableColumns(LIST_COLUMNS);

  const forms = useMemo(() => data?.forms || [], [data]);
  const canTemplate = Boolean(data?.can_template);
  const current = forms.find((f) => f.formcode === selected) || null;
  const customCount = forms.filter((f) => f.custom).length;
  const shown = forms.filter((f) => (filter === 'all' ? true : filter === 'custom' ? f.custom : !f.custom));
  const editable = adding || Boolean(current?.custom);

  const open = (form) => {
    setSelected(form?.formcode || '');
    setAdding(false);
    setDraft(form?.custom ? toDraft(form) : null);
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
      setDraft(target?.custom ? toDraft(target) : null);
      setPreviewValues({});
      setDirty(false);
    } catch (error) {
      if (seq === loadSeq.current) notifications.show({ title: '양식 조회 실패', message: apiErrorMessage(error, '양식을 불러오지 못했습니다.'), color: 'red' });
    } finally { if (seq === loadSeq.current) setLoading(false); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  usePageReactivated(() => { if (!dirty) void load(selected || null); });
  useUnsavedChanges(dirty);

  // 저장하지 않은 내용이 있으면 묻고 이동
  const withLeave = (action) => { if (!dirty) action(); else setAsk({ action }); };
  const select = (form) => { if (form.formcode !== selected || adding) withLeave(() => open(form)); };
  const startAdd = () => withLeave(() => {
    setSelected('');
    setAdding(true);
    setDraft(toDraft(null));
    setPreviewValues({});
    setDirty(false);
    setFilter((f) => (f === 'basic' ? 'all' : f));
  });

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
  const htmlOn = canTemplate && Boolean(draft?.useHtml);
  const previewForm = useMemo(() => ({
    template: htmlOn ? draft.template : '',
    fields: (draft?.fields || []).filter((f) => f.label.trim()).map((f, i) => ({ ...f, key: f.key || `new${i}`, label: f.label.trim(), options: (f.options || []).filter(Boolean) })),
  }), [draft, htmlOn]);
  const unknown = htmlOn && draft.template ? unknownPlaceholders(draft.template, previewForm.fields) : [];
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
      const body = { formname: draft.name.trim(), template: htmlOn ? draft.template : '',
        fields: draft.fields.filter((f) => f.label.trim()).map((f) => ({ key: f.key || undefined, label: f.label.trim(), type: f.type, required: f.required,
          options: f.type === 'select' ? (f.options || []).filter(Boolean) : undefined })) };
      const { data: result } = adding
        ? await axios.post('/api/eapproval/admin/forms', body, authConfig())
        : await axios.put(`/api/eapproval/admin/forms/${encodeURIComponent(selected)}`, body, authConfig());
      notifications.show({ title: adding ? '양식 추가' : '저장 완료', color: 'teal',
        message: adding ? `${body.formname} 양식을 추가했습니다. 결재설정에서 결재선을 정하고 사용을 켜면 새 문서 작성에 나옵니다.` : `${body.formname} 양식을 저장했습니다.` });
      if (result.problems?.length) notifications.show({ title: 'HTML 서식 확인', color: 'yellow', message: `입력칸에 없는 이름이 있습니다: ${result.problems.map((p) => `{{${p}}}`).join(', ')}` });
      setDirty(false);
      await load(result.formcode);
    } catch (error) {
      notifications.show({ title: '저장할 수 없습니다', message: apiErrorMessage(error, '양식을 저장하지 못했습니다.'), color: 'red' });
    } finally { setSaving(false); }
  }, [adding, canSave, draft, htmlOn, load, saving, selected]);

  const canDelete = Boolean(current?.custom && !adding && !current.doc_count);
  const remove = async () => {
    setSaving(true);
    try {
      await axios.delete(`/api/eapproval/admin/forms/${encodeURIComponent(selected)}`, authConfig());
      notifications.show({ title: '삭제 완료', message: `${current?.formname || ''} 양식을 지웠습니다.`, color: 'teal' });
      setDeleteOpen(false);
      setDirty(false);
      await load();
    } catch (error) {
      notifications.show({ title: '지울 수 없습니다', message: apiErrorMessage(error, '양식을 지우지 못했습니다.'), color: 'red' });
    } finally { setSaving(false); }
  };

  useErpPageRibbon({
    onSearch: () => withLeave(() => { void load(selected || null); }),
    onAdd: data ? startAdd : undefined,
    onSave: canSave && (dirty || adding) && !saving ? save : undefined,
    onDelete: canDelete ? () => setDeleteOpen(true) : undefined,
    useSaveColor: false,
  });

  const meta = adding ? ['새 양식', '저장하면 코드가 붙습니다']
    : current ? [current.custom ? '추가 양식' : '기본 양식', current.formcode, current.useyn ? '사용 중' : '사용 안 함',
      current.doc_count ? `문서 ${current.doc_count}건` : '', current.custom && current.changed_at ? `${kstDate(current.changed_at)} ${current.changed_by || ''}`.trim() : ''] : [];

  return <Box className={`${simpleTheme.simple} ${simpleTheme.noIcons} ${sharedClasses.pageShell} ${classes.page}`}>
    <Box component="nav" className={classes.breadcrumb}>
      <Text component="span" className={classes.breadcrumbParent}>결재</Text>
      <Text component="span" className={classes.breadcrumbChevron}>›</Text>
      <Text component="span" className={classes.breadcrumbCurrent}>양식관리</Text>
    </Box>

    <div className={`${pc.entryLayout} ${ea.fmLayout}`}>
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
              {adding && <tr className={pc.selected}><td><b className={pc.name}>{draft?.name.trim() || '새 양식'}</b></td><td className={pc.center}>추가</td>
                <td className={pc.num}>{previewForm.fields.length}</td><td className={pc.center}>-</td><td className={pc.center}>-</td><td className={pc.num}>-</td></tr>}
              {shown.map((form) => <tr key={form.formcode} className={form.formcode === selected && !adding ? pc.selected : ''} onClick={() => select(form)}>
                <td title={form.formname}><b className={pc.name}>{form.formname}</b></td>
                <td className={pc.center}>{form.custom ? '추가' : '기본'}</td>
                <td className={pc.num}>{form.custom ? (form.fields || []).length : '-'}</td>
                <td className={`${pc.center} ${form.useyn ? pc.stateDone : pc.stateTodo}`}>{form.useyn ? '사용' : '안 함'}</td>
                <td className={`${pc.center} ${form.line.length ? '' : pc.stateTodo}`}>{form.line.length ? `${form.line.length}단계` : '없음'}</td>
                <td className={pc.num}>{form.doc_count || 0}</td>
              </tr>)}
              {!shown.length && !adding && <tr><td colSpan={LIST_COLUMNS.length} className={pc.emptyCell}>
                {loading ? '조회 중...' : filter === 'custom' ? '추가한 양식이 없습니다. [양식 추가]로 만드세요.' : '양식이 없습니다.'}</td></tr>}
            </tbody>
          </table>
        </div>
        <div className={pc.saveBar}>
          <span className={pc.equation}>새 양식은 &apos;사용 안 함&apos;으로 만들어집니다. <b>결재설정</b>에서 결재선을 정하고 사용을 켜면 새 문서 작성에 양식 탭으로 나옵니다.</span>
        </div>
      </section>

      {/* 오른쪽: 양식 편집 */}
      <section className={pc.detailCard}>
        {!adding && !current ? <div className={pc.placeholder}>{loading ? '조회 중...' : '왼쪽 목록에서 양식을 선택하세요.'}</div> : <>
          <div className={pc.personHead}>
            <h3>{adding ? (draft?.name.trim() || '새 양식') : current.formname}</h3>
            <span className={pc.personMeta}>{meta.filter(Boolean).join(' · ')}</span>
            {dirty && <span className={pc.dirtyMark}>변경됨</span>}
          </div>

          {!editable ? <div className={pc.detailScroll}>
            <div className={pc.lockNote}>기본 양식은 입력칸이 정해져 있어 고칠 수 없습니다. 사용 여부와 결재선은 <b>결재설정</b>에서 정합니다.</div>
            <div className={pc.subSection}>
              <h4>입력칸</h4>
              <p className={ea.feHint}>{BASIC_FIELDS[current.formcode] || '-'}</p>
            </div>
          </div> : <div className={pc.detailScroll}>
            <div className={ea.fmSection}>
              <label className={ea.feLabel} htmlFor="fm-name">양식 이름 <i>*</i></label>
              <input id="fm-name" className={ea.feInput} value={draft.name} maxLength={100} placeholder="예: 구매요청서" onChange={(e) => patch({ name: e.currentTarget.value })} />
            </div>

            <div className={ea.fmSection}>
              <div className={ea.feSectionHead}>
                <h3>입력칸 <em>{draft.fields.length}</em></h3>
                {draft.fields.length < 30 && <button type="button" className={ea.feTextBtn} onClick={() => patch({ fields: [...draft.fields, newField()] })}>+ 칸 추가</button>}
              </div>
              <div className={ea.feList}>
                <div className={`${ea.feRow} ${ea.feRowHead}`}><span>#</span><span>이름</span><span>종류</span><span>필수</span><span /></div>
                {draft.fields.map((field, index) => <div key={field.key || `n${index}`} className={ea.feItem}>
                  <div className={ea.feRow}>
                    <span className={ea.feNo}>{index + 1}</span>
                    <input className={ea.feInput} value={field.label} maxLength={50} placeholder="칸 이름 (예: 금액)" aria-label={`${index + 1}번 칸 이름`}
                      onChange={(e) => setField(index, { label: e.currentTarget.value })} />
                    <select className={ea.feInput} value={field.type} aria-label={`${index + 1}번 칸 종류`} onChange={(e) => setField(index, { type: e.currentTarget.value })}>
                      {Object.entries(FIELD_TYPE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                    </select>
                    <label className={ea.feCheck}><input type="checkbox" checked={field.required} onChange={(e) => setField(index, { required: e.currentTarget.checked })} aria-label={`${index + 1}번 칸 필수`} /></label>
                    <div className={ea.feTools}>
                      <button type="button" onClick={() => moveField(index, -1)} disabled={index === 0} aria-label="위로">↑</button>
                      <button type="button" onClick={() => moveField(index, 1)} disabled={index === draft.fields.length - 1} aria-label="아래로">↓</button>
                      <button type="button" className={ea.feRemove} onClick={() => patch({ fields: draft.fields.filter((_, i) => i !== index) })} disabled={draft.fields.length === 1} aria-label="칸 빼기">삭제</button>
                    </div>
                  </div>
                  {field.type === 'select' && <div className={ea.feOptions}>
                    <span>보기</span>
                    <input className={ea.feInput} value={(field.options || []).join(', ')} placeholder="쉼표로 나눠 입력 (예: 소모품, 설비, 기타)" aria-label={`${index + 1}번 칸 보기`}
                      onChange={(e) => setField(index, { options: e.currentTarget.value.split(',').map((o) => o.trimStart()) })} />
                  </div>}
                </div>)}
              </div>
            </div>

            {canTemplate && <div className={ea.fmSection}>
              <div className={ea.feSectionHead}>
                <h3>HTML 서식 <small>모스코 전용</small></h3>
                <label className={ea.feSwitch}><input type="checkbox" checked={draft.useHtml} onChange={(e) => patch({ useHtml: e.currentTarget.checked })} /><span>{draft.useHtml ? '사용' : '사용 안 함'}</span></label>
              </div>
              {draft.useHtml ? <>
                <div className={ea.feChips}>
                  {previewForm.fields.map((f) => <button key={f.key} type="button" onClick={() => insertPlaceholder(f.label)} title="커서 위치에 넣기">{`{{${f.label}}}`}</button>)}
                  {!draft.template && <button type="button" className={ea.feSample} onClick={() => patch({ template: SAMPLE })}>예시 넣기</button>}
                </div>
                <textarea ref={templateRef} className={ea.feCode} rows={10} value={draft.template} spellCheck={false}
                  placeholder={'<table>\n  <tr><th>품목</th><td>{{품목}}</td></tr>\n</table>'} onChange={(e) => patch({ template: e.currentTarget.value })} />
                <p className={ea.feHint}>{'{{칸 이름}}'} 자리에 입력칸이 들어갑니다. 표 · 글자 · 색 · 테두리만 남고 스크립트 · 링크 · 이미지는 지워집니다.</p>
                {unknown.length > 0 && <p className={ea.feWarn}>입력칸에 없는 이름: {unknown.map((u) => `{{${u}}}`).join(', ')}</p>}
              </> : <p className={ea.feHint}>사용하지 않으면 입력칸이 &apos;이름 | 입력&apos; 모양으로 자동 배치됩니다.</p>}
            </div>}

            <div className={ea.fmSection}>
              <div className={ea.feSectionHead}><h3>미리보기</h3><span>직원 작성 화면</span></div>
              <div className={ea.fePaper}>
                <h4>{draft.name.trim() || '양식 이름'}</h4>
                <div className={ea.fieldGrid}>
                  {previewForm.fields.length ? <CustomFields form={previewForm} values={previewValues} setValue={(key, v) => setPreviewValues((cur) => ({ ...cur, [key]: v }))} />
                    : <div className={ea.full}><p className={ea.feHint}>입력칸을 추가하면 여기에 보입니다.</p></div>}
                </div>
              </div>
            </div>
          </div>}

          {/* 아래 고정: 삭제 · 저장 */}
          {editable && <div className={pc.saveBar}>
            <span className={pc.equation}>{current?.doc_count ? `이 양식으로 작성한 문서 ${current.doc_count}건 · 고쳐도 이미 신청한 문서는 신청 때 모양 그대로 보입니다.` : adding ? '이름과 입력칸을 정하고 [추가]를 누르세요.' : '저장하면 다음 작성부터 바뀐 양식이 쓰입니다.'}</span>
            <div className={pc.saveActions}>
              {adding
                ? <button type="button" className={`${pc.btn} ${pc.btnGray}`} onClick={() => withLeave(() => open(forms.find((f) => f.custom) || forms[0]))} disabled={saving}>취소</button>
                : <button type="button" className={`${pc.btn} ${pc.btnGray}`} onClick={() => setDeleteOpen(true)} disabled={saving || !canDelete}
                  title={current?.doc_count ? '이 양식으로 작성한 문서가 있어 지울 수 없습니다. 결재설정에서 사용을 끄세요.' : undefined}>삭제</button>}
              <button type="button" className={`${pc.btn} ${pc.btnRed}`} onClick={save} disabled={saving || !canSave || (!dirty && !adding)}>{adding ? '추가' : '저장'}</button>
            </div>
          </div>}
        </>}
      </section>
    </div>

    <ConfirmDeleteModal opened={deleteOpen} onClose={() => setDeleteOpen(false)} onConfirm={remove} loading={saving}
      title="양식을 지울까요?" target={current?.formname} message="결재선도 함께 지워지며" />
    <ConfirmDeleteModal opened={Boolean(ask)} onClose={() => setAsk(null)}
      onConfirm={() => { const action = ask?.action; setAsk(null); setDirty(false); action?.(); }}
      showIcon={false} title="저장하지 않은 내용이 있습니다" message="버리고 이동하면 입력한 내용이 사라집니다." note="그래도 진행할까요?" confirmLabel="이동" />
  </Box>;
}
