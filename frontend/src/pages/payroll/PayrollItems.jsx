// 급여설정 (메뉴: PAYROLL_ITEMS, 보이는 권한은 급여등록 PAYROLL 과 같음) — 회사가 쓰는 지급항목을 추가 · 삭제 · 순서 변경한다.
// 화면 모양은 급여등록과 같다:
//   위: 제목 + 요약 숫자(사용 중 · 과세 · 비과세) — 글은 최소로
//   왼쪽: 항목 목록 [사용 중 | 삭제됨] — 줄을 누르면 오른쪽에서 고친다. 줄을 끌어 놓으면 순서가 바뀐다. 칸 머리 오른쪽 끝을 끌면 너비 조절.
//   오른쪽: 고른 항목 (머리: 이름 · 이전/다음) — 항목 정보 | 급여 처리, 아래 고정 줄에 [변경 취소] [삭제] [저장]
//   [항목 추가]: 맨 아래에 새 줄을 넣고 그 줄을 고른다
// 규칙
//   - 여기서는 '항목'만 정한다. 금액은 급여등록에서 직원 · 달마다 넣는다 (기본 항목도 금액은 고정이 아님).
//   - 기본 항목(기본급 · 직책수당 …): 이름 · 과세 구분은 세법 기준이라 고정. 삭제(숨김) · 순서 · 전월 복사만 바꾼다. 기본급은 항상 사용 · 항상 복사.
//   - 추가 항목: 이름 · 과세/비과세(월 한도) · 전월 복사를 정한다. 30개까지.
//   - 지운 항목도 금액이 있는 지난 급여에는 그 이름 · 금액이 그대로 남는다 (한 번도 쓰지 않은 추가 항목만 완전히 지워진다).
// 서버: backend/services/payroll/Payroll.py (get_items · save_items — 자기 회사만)
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Box, Text } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import usePageReactivated from '../../components/common/usePageReactivated';
import { ColumnResizeHandle, pickerClasses, useResizableColumns } from '../../components/common/PickerModal';
import { apiErrorMessage } from '../../utils/apiError';
import { useUnsavedChanges } from '../../utils/dirtyRegistry';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/User.module.css';
import pc from '../../styles/pages/Payroll.module.css';
import { authConfig, won } from './payrollCommon';

const DEFAULT_LIMIT = 200000;   // 비과세로 바꿀 때 처음 넣는 월 한도
const MAX_CUSTOM = 30;
// 목록 칸 (머리 오른쪽 끝을 끌어 너비 조절 · 두 번 누르면 원래대로)
const LIST_COLUMNS = [
  { key: 'order', label: '순서', width: 56 },
  { key: 'label', label: '항목명', width: 190 },
  { key: 'kind', label: '구분', width: 64 },
  { key: 'tax', label: '과세', width: 76 },
  { key: 'limit', label: '월 비과세 한도', width: 116 },
];
let tempSeq = 0;
const toRow = (d) => ({ ...d, id: d.key });
const pick = (r) => ({ key: r.key || undefined, label: r.label.trim(), limit: r.limit ?? null, fixed: Boolean(r.fixed) });
const payload = (list) => list.map(pick);   // 저장할 모양 (화면 순서대로) — 바뀐 내용 비교에도 쓴다
const taxText = (row) => (row.limit != null ? '비과세' : '과세');

export default function PayrollItems() {
  const [saved, setSaved] = useState(null);   // 서버 값 [항목]
  const [list, setList] = useState([]);       // 사용 중 (화면 순서)
  const [removed, setRemoved] = useState([]); // 삭제됨 (기본 항목 · 금액이 남은 추가 항목, 이번에 지운 항목)
  const [tab, setTab] = useState('use');      // use 사용 중 · removed 삭제됨
  const [selected, setSelected] = useState('');
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [invalid, setInvalid] = useState('');
  const [drag, setDrag] = useState(null);     // 끄는 중: { id, over, after }
  const seq = useRef(0);
  const nameInput = useRef(null);
  const cols = useResizableColumns(LIST_COLUMNS);

  const apply = (items, keep = '') => {
    setSaved(items);
    const active = items.filter((d) => d.use).map(toRow);
    setList(active);
    setRemoved(items.filter((d) => !d.use).map(toRow));
    setInvalid('');
    setSelected((cur) => (items.some((d) => d.key === (keep || cur)) ? keep || cur : active[0]?.id || ''));
  };
  const load = useCallback(async () => {
    const my = ++seq.current;
    setLoading(true);
    try {
      const { data } = await axios.get('/api/payroll/items', authConfig());
      if (my === seq.current) apply(data.pay_items);
    } catch (error) {
      if (my === seq.current) notifications.show({ title: '지급항목 조회 실패', message: apiErrorMessage(error, '지급항목을 불러오지 못했습니다.'), color: 'red' });
    } finally { if (my === seq.current) setLoading(false); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  // 바뀐 것: 새 항목 · 내용이나 순서가 바뀐 항목 · 이번에 지운 항목
  const savedActive = useMemo(() => (saved || []).filter((d) => d.use), [saved]);
  const changedIds = useMemo(() => {
    const before = new Map(savedActive.map((d, i) => [d.key, { json: JSON.stringify(pick(d)), index: i }]));
    const ids = new Set();
    // 순서: 새 줄 추가 · 삭제로 밀린 줄은 '변경'이 아니다 → 원래 순서를 지킨 가장 긴 줄들(LIS) 밖에 있는 줄만 옮긴 것으로 본다
    const kept = list.filter((row) => before.has(row.key));
    const seqIdx = kept.map((row) => before.get(row.key).index);
    const len = seqIdx.map(() => 1);
    const prev = seqIdx.map(() => -1);
    seqIdx.forEach((v, i) => { for (let j = 0; j < i; j += 1) if (seqIdx[j] < v && len[j] + 1 > len[i]) { len[i] = len[j] + 1; prev[i] = j; } });
    const inOrder = new Set();
    for (let i = len.length ? len.indexOf(Math.max(...len)) : -1; i >= 0; i = prev[i]) inOrder.add(kept[i].id);
    list.forEach((row) => {
      const old = before.get(row.key);
      if (!old || !inOrder.has(row.id) || old.json !== JSON.stringify(pick(row))) ids.add(row.id);
    });
    removed.forEach((row) => { if (before.has(row.key)) ids.add(row.id); });
    return ids;
  }, [list, removed, savedActive]);
  const dirty = Boolean(saved) && JSON.stringify(payload(list)) !== JSON.stringify(payload(savedActive));
  useUnsavedChanges(dirty);
  usePageReactivated(() => { if (!dirty) void load(); });

  const rows = tab === 'use' ? list : removed;
  const current = list.find((r) => r.id === selected) || removed.find((r) => r.id === selected) || null;
  const isRemoved = Boolean(current) && removed.some((r) => r.id === current.id);
  const index = list.findIndex((r) => r.id === selected);
  const rowIndex = rows.findIndex((r) => r.id === selected);   // 지금 탭 안에서 몇 번째 (이전 · 다음)

  const update = (patch) => {
    if (!current || isRemoved) return;
    setList((cur) => cur.map((r) => (r.id === current.id ? { ...r, ...patch } : r)));
    if (invalid === current.id) setInvalid('');
  };
  // 순서: 그 줄을 toIndex 자리로 (위로 · 아래로 · 끌어 놓기 모두 이것)
  const moveTo = (fromId, toIndex) => setList((cur) => {
    const from = cur.findIndex((r) => r.id === fromId);
    if (from < 0) return cur;
    const next = [...cur];
    const [row] = next.splice(from, 1);
    next.splice(Math.max(0, Math.min(next.length, toIndex)), 0, row);
    return next;
  });
  const add = useCallback(() => {
    if (list.filter((r) => !r.builtin).length >= MAX_CUSTOM) {
      notifications.show({ title: '항목 추가 불가', message: `추가 항목은 ${MAX_CUSTOM}개까지 쓸 수 있습니다.`, color: 'red' });
      return;
    }
    tempSeq += 1;
    const id = `new${tempSeq}`;
    const row = { id, key: '', label: '', builtin: false, limit: null, fixed: false, used: false, use: true };
    setList((cur) => [...cur, row]);   // 새 항목은 맨 아래
    setTab('use');
    setSelected(id);
    window.setTimeout(() => nameInput.current?.focus(), 0);
  }, [list]);
  const remove = () => {
    if (!current || isRemoved || current.key === 'pay_base') return;
    const next = list[index + 1] || list[index - 1];
    setList((cur) => cur.filter((r) => r.id !== current.id));
    if (current.key) setRemoved((cur) => [...cur, current]);   // 새로 추가했다 지운 줄은 그냥 없어진다
    setSelected(next?.id || '');
  };
  const restore = () => {
    if (!current || !isRemoved) return;
    setRemoved((cur) => cur.filter((r) => r.id !== current.id));
    setList((cur) => [...cur, current]);
    setTab('use');
  };
  const cancel = () => { if (saved) apply(saved, selected); };
  const changeTab = (key) => { setTab(key); setSelected((key === 'use' ? list : removed)[0]?.id || ''); };

  const save = useCallback(async () => {
    const blank = list.find((r) => !r.builtin && !r.label.trim());
    const names = list.map((r) => r.label.trim());
    const dup = names.find((name, i) => name && names.indexOf(name) !== i);
    const bad = blank || (dup && list.filter((r) => r.label.trim() === dup).pop());
    if (bad) {
      setInvalid(bad.id); setTab('use'); setSelected(bad.id);
      window.setTimeout(() => nameInput.current?.focus(), 0);
      notifications.show({ title: '저장 확인', message: blank ? '추가 항목 이름을 입력해 주세요.' : `'${dup}' 항목이 두 번 있습니다. 이름을 다르게 입력해 주세요.`, color: 'red' });
      return;
    }
    setSaving(true);
    try {
      const { data } = await axios.put('/api/payroll/items', { items: payload(list) }, authConfig());
      const keepKey = current?.key || data.pay_items.find((d) => d.use && d.label === current?.label?.trim())?.key || '';
      apply(data.pay_items, keepKey);
      const parts = [`지급항목을 저장했습니다. 사용 중인 항목은 ${data.pay_items.filter((d) => d.use).length}개입니다.`];
      if (data.hidden) parts.push(`삭제한 항목 ${data.hidden}개는 지난 급여에 금액이 그대로 보입니다.`);
      if (data.removed) parts.push(`쓰지 않은 항목 ${data.removed}개를 정리했습니다.`);
      notifications.show({ title: '지급항목 저장 완료', message: parts.join(' '), color: 'teal' });
    } catch (error) {
      notifications.show({ title: '지급항목 저장 실패', message: apiErrorMessage(error, '지급항목을 저장하지 못했습니다.'), color: 'red' });
    } finally { setSaving(false); }
  }, [list, current]);

  useErpPageRibbon({
    onSearch: () => { if (!dirty) void load(); else notifications.show({ title: '저장되지 않은 변경 사항', message: '저장하거나 [변경 취소]를 누른 뒤 조회해 주세요.', color: 'yellow' }); },
    onAdd: saved ? add : undefined,
    onSave: dirty && !saving ? save : undefined,
    onDelete: current && !isRemoved && current.key !== 'pay_base' ? remove : undefined,
    useSaveColor: false,
  });

  // 끌어 놓기 (사용 중 탭만): 줄 위쪽 절반이면 그 줄 앞, 아래쪽 절반이면 뒤에 놓는다
  const canDrag = tab === 'use' && !saving;
  const dragProps = (row, i) => (!canDrag ? {} : {
    draggable: true,
    onDragStart: (event) => { event.dataTransfer.effectAllowed = 'move'; event.dataTransfer.setData('text/plain', row.id); setDrag({ id: row.id, over: null, after: false }); },
    onDragOver: (event) => {
      if (!drag) return;
      event.preventDefault();
      const box = event.currentTarget.getBoundingClientRect();
      const after = event.clientY > box.top + box.height / 2;
      if (drag.over !== row.id || drag.after !== after) setDrag({ ...drag, over: row.id, after });
    },
    onDrop: (event) => {
      event.preventDefault();
      if (!drag || drag.id === row.id) { setDrag(null); return; }
      const from = list.findIndex((r) => r.id === drag.id);
      let to = i + (drag.after ? 1 : 0);
      if (from < to) to -= 1;
      moveTo(drag.id, to);
      setSelected(drag.id);
      setDrag(null);
    },
    onDragEnd: () => setDrag(null),
  });
  const dropClass = (row) => (!drag || drag.over !== row.id || drag.id === row.id ? '' : drag.after ? pc.dropAfter : pc.dropBefore);

  const nontaxCount = list.filter((r) => r.limit != null).length;
  const fixedBase = current?.key === 'pay_base';
  const editable = Boolean(current) && !isRemoved;
  const cell = (row, i, key) => {
    if (key === 'order') return tab === 'use' ? <span className={pc.dragCell} title="끌어서 순서 변경">{i + 1}</span> : '-';
    if (key === 'label') return <>
      <b className={pc.name}>{row.label || <em className={pc.itemsMuted}>(이름 없음)</em>}</b>
      {changedIds.has(row.id) && <span className={pc.changeMark}>{!row.key ? '새 항목' : tab === 'removed' ? '삭제 예정' : '변경'}</span>}
    </>;
    if (key === 'kind') return row.builtin ? '기본' : '추가';
    if (key === 'tax') return taxText(row);
    return row.limit != null ? won(row.limit) : '';
  };
  const align = { order: pc.center, label: '', kind: pc.center, tax: pc.center, limit: pc.num };

  return <Box className={`${simpleTheme.simple} ${simpleTheme.noIcons} ${sharedClasses.pageShell} ${classes.page}`}>
    <Box component="nav" className={classes.breadcrumb}>
      <Text component="span" className={classes.breadcrumbParent}>인사</Text>
      <Text component="span" className={classes.breadcrumbChevron}>›</Text>
      <Text component="span" className={classes.breadcrumbCurrent}>급여설정</Text>
    </Box>

    {/* 위: 제목 + 요약 (급여등록 월 머리와 같은 모양) */}
    <section className={pc.monthCard}>
      <div className={pc.monthTop}>
        <div className={pc.itemsTitle}><h2>급여설정</h2></div>
      </div>
      <dl className={`${pc.kpis} ${pc.kpis3}`}>
        <div><dt>사용</dt><dd>{list.length}<small>개</small></dd></div>
        <div><dt>과세</dt><dd>{list.length - nontaxCount}<small>개</small></dd></div>
        <div><dt>비과세</dt><dd>{nontaxCount}<small>개</small></dd></div>
      </dl>
    </section>

    <div className={pc.entryLayout}>
      {/* 왼쪽: 목록 */}
      <section className={pc.listCard}>
        <div className={pc.listHead}>
          <div className={pc.tabs} role="tablist">
            {[['use', '사용', list.length], ['removed', '삭제', removed.length]].map(([key, label, count]) => <button key={key} type="button" role="tab"
              aria-selected={tab === key} className={tab === key ? pc.tabOn : ''} onClick={() => changeTab(key)}>{label} <span>{count}</span></button>)}
          </div>
          <span className={pc.filterGap} />
          <button type="button" className={`${pc.btn} ${pc.btnNavy} ${pc.btnSmall}`} onClick={add} disabled={!saved || saving}>항목 추가</button>
        </div>
        <div className={pc.gridWrap}>
          <table className={pc.grid} style={{ width: `max(100%, ${cols.tableWidth}px)` }}>
            <colgroup>{LIST_COLUMNS.map((c) => <col key={c.key} data-column-key={c.key} style={{ width: cols.widthOf(c) }} />)}</colgroup>
            <thead><tr>{LIST_COLUMNS.map((c) => <th key={c.key} className={pickerClasses.resizableHead}>{c.label}<ColumnResizeHandle column={c} columns={cols} /></th>)}</tr></thead>
            <tbody>
              {rows.map((row, i) => <tr key={row.id} onClick={() => setSelected(row.id)} {...dragProps(row, i)}
                className={[row.id === selected ? pc.selected : '', tab === 'removed' ? pc.faded : '', drag?.id === row.id ? pc.dragging : '', dropClass(row), canDrag ? pc.draggableRow : ''].filter(Boolean).join(' ')}>
                {LIST_COLUMNS.map((c) => <td key={c.key} className={align[c.key]} title={c.key === 'label' ? row.label : undefined}>{cell(row, i, c.key)}</td>)}
              </tr>)}
              {!rows.length && <tr><td colSpan={LIST_COLUMNS.length} className={pc.emptyCell}>{loading ? '조회 중...' : tab === 'use' ? '사용 중인 지급항목이 없습니다.' : '삭제한 항목이 없습니다.'}</td></tr>}
            </tbody>
            {rows.length > 0 && <tfoot><tr>
              <td colSpan={2} className={pc.center}>합계 {rows.length}개</td>
              <td colSpan={LIST_COLUMNS.length - 2} />
            </tr></tfoot>}
          </table>
        </div>
      </section>

      {/* 오른쪽: 고른 항목 (급여등록 직원 상세와 같은 모양) */}
      <section className={pc.detailCard}>
        {!current ? <div className={pc.placeholder}>{loading ? '조회 중...' : '왼쪽 목록에서 항목을 선택해 주세요.'}</div> : <>
          <div className={pc.personHead}>
            <h3>{current.label.trim() || '새 항목'}</h3>
            {changedIds.has(current.id) && <span className={pc.dirtyMark}>변경됨</span>}
            <div className={pc.personNav}>
              <button type="button" className={`${pc.btn} ${pc.btnGray} ${pc.btnSmall}`} onClick={() => setSelected(rows[rowIndex - 1]?.id)} disabled={rowIndex <= 0}>이전</button>
              <span>{rowIndex + 1} / {rows.length}</span>
              <button type="button" className={`${pc.btn} ${pc.btnGray} ${pc.btnSmall}`} onClick={() => setSelected(rows[rowIndex + 1]?.id)} disabled={rowIndex < 0 || rowIndex >= rows.length - 1}>다음</button>
            </div>
          </div>
          {isRemoved && <div className={pc.lockNote}>삭제한 항목입니다.</div>}

          <div className={pc.detailScroll}>
            <div className={pc.itemBox}>
              <div className={pc.itemHead}><h4>항목 정보</h4></div>
              <label className={`${pc.itemRow} ${pc.formRow}`}>
                <span>항목명</span>
                {current.builtin || isRemoved ? <b className={pc.formText}>{current.label}</b>
                  : <input ref={nameInput} className={`${pc.input} ${invalid === current.id ? pc.invalid : ''}`} value={current.label} maxLength={50}
                    placeholder="예: 자격수당, 야간수당" aria-label="항목명" onChange={(e) => update({ label: e.currentTarget.value })} />}
              </label>
              <div className={`${pc.itemRow} ${pc.formRow}`}>
                <span>과세 구분</span>
                {current.builtin || isRemoved ? <span className={pc.formText}>{taxText(current)}</span>
                  : <div className={pc.radios}>
                    <label><input type="radio" name="tax" checked={current.limit == null} onChange={() => update({ limit: null })} />과세</label>
                    <label><input type="radio" name="tax" checked={current.limit != null} onChange={() => update({ limit: DEFAULT_LIMIT })} />비과세</label>
                  </div>}
              </div>
              {current.limit != null && <label className={`${pc.itemRow} ${pc.formRow}`}>
                <span>월 비과세 한도</span>
                {current.builtin || isRemoved ? <span className={pc.formText}>{won(current.limit)}원</span>
                  : <div className={pc.moneyField}>
                    <input className={`${pc.input} ${pc.num}`} inputMode="numeric" aria-label="월 비과세 한도" value={won(current.limit)} onFocus={(e) => e.currentTarget.select()}
                      onChange={(e) => { const digits = e.currentTarget.value.replace(/\D/g, '').slice(0, 8); update({ limit: Math.min(10000000, Number(digits || 0)) }); }} />
                    <em>원</em>
                  </div>}
              </label>}
            </div>

            <div className={`${pc.itemBox} ${pc.boxGap}`}>
              <div className={pc.itemHead}><h4>급여 처리</h4></div>
              <div className={`${pc.itemRow} ${pc.formRow}`}>
                <span>전월 불러오기</span>
                <div className={`${pc.radios} ${pc.radiosColumn}`}>
                  <label><input type="radio" name="fixed" checked={Boolean(current.fixed)} disabled={!editable || fixedBase} onChange={() => update({ fixed: true })} />
                    지난달 금액 복사</label>
                  <label><input type="radio" name="fixed" checked={!current.fixed} disabled={!editable || fixedBase} onChange={() => update({ fixed: false })} />
                    0원으로 시작</label>
                </div>
              </div>
              {!isRemoved && <div className={`${pc.itemRow} ${pc.formRow}`}>
                <span>순서</span>
                <div className={pc.orderRow}>
                  <button type="button" className={`${pc.btn} ${pc.btnGray} ${pc.btnSmall}`} onClick={() => moveTo(current.id, index - 1)} disabled={index <= 0}>위로</button>
                  <button type="button" className={`${pc.btn} ${pc.btnGray} ${pc.btnSmall}`} onClick={() => moveTo(current.id, index + 1)} disabled={index < 0 || index >= list.length - 1}>아래로</button>
                  <em>{index + 1} / {list.length}</em>
                </div>
              </div>}
            </div>
          </div>

          {/* 아래 고정: 바꾼 건수 + 동작 (급여등록과 같은 줄) */}
          <div className={pc.saveBar}>
            <div className={pc.equation}>{dirty && <span>변경 <b>{changedIds.size}</b>건</span>}</div>
            <div className={pc.saveActions}>
              {dirty && <button type="button" className={`${pc.btn} ${pc.btnGray}`} onClick={cancel} disabled={saving}>변경 취소</button>}
              {isRemoved
                ? <button type="button" className={`${pc.btn} ${pc.btnNavy}`} onClick={restore} disabled={saving}>다시 사용</button>
                : !fixedBase && <button type="button" className={`${pc.btn} ${pc.btnGray}`} onClick={remove} disabled={saving}>삭제</button>}
              <button type="button" className={`${pc.btn} ${pc.btnRed}`} onClick={save} disabled={!dirty || saving}>저장</button>
            </div>
          </div>
        </>}
      </section>
    </div>
  </Box>;
}
