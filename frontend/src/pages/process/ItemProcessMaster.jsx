import { memo, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import usePageReactivated from '../../components/common/usePageReactivated';
// xlsx-js-style: same API as 'xlsx', but actually writes cell styles (red header via applyExcelHeaderStyle).
import { loadXLSXOrNotify } from '../../utils/excelSafe';
import { ActionIcon, Badge, Box, Group, Loader, Paper, Popover, Stack, Text, TextInput } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconBox, IconSearch, IconTool, IconX } from '@tabler/icons-react';

import ErpBreadcrumb from '../../components/common/ErpBreadcrumb';
import ErpRibbon from '../../components/common/ErpRibbon';
import { SelectPickerModal } from '../../components/common/PickerModal';
import { applyExcelHeaderStyle } from '../../utils/excelHeaderStyle';
import { PageRibbonContext } from '../../components/layout/MainLayout';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/ItemProcessMaster.module.css';
import ConfirmDeleteModal from '../../components/common/ConfirmDeleteModal';
import UnsavedConfirmModal from '../../components/common/UnsavedConfirmModal';
import { cachedDateFormat, kstDate } from '../../utils/dateFormat';
import { apiErrorMessage } from '../../utils/apiError';
import { loadMaster, peekMaster } from '../../utils/masterCache';
import useExcelGrid from '../ai/useExcelGrid';


// Same Excel date-time text as the other register exports: "YYYY-MM-DD HH:mm:ss" (KST).
const formatExcelDateTime = (value) => {
  if (!value) return '';
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return String(value);
  const parts = cachedDateFormat('en-CA', {
    timeZone: 'Asia/Seoul',
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
  }).formatToParts(date);
  const part = (type) => parts.find((entry) => entry.type === type)?.value || '';
  return `${part('year')}-${part('month')}-${part('day')} ${part('hour')}:${part('minute')}:${part('second')}`;
};
const authHeaders = () => ({ Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` });
const YES_NO_FIELDS = ['steelgradeyn', 'surfaceyn', 'thicknessyn', 'widthyn', 'lengthyn'];
const GRID_FIELDS = ['itemname', 'processid', 'processnm', ...YES_NO_FIELDS, 'description'];
const TABLE_COLUMN_WIDTHS = [42, 50, 235, 185, 175, 71, 71, 71, 71, 71, 245];
const TABLE_COLUMN_MIN_WIDTHS = [38, 42, 130, 110, 110, 55, 55, 55, 55, 55, 100];

function parseClipboardTsv(text) {
  const matrix = [];
  let row = [];
  let cell = '';
  let quoted = false;
  for (let index = 0; index < text.length; index += 1) {
    const character = text[index];
    if (character === '"') {
      if (quoted && text[index + 1] === '"') { cell += '"'; index += 1; }
      else quoted = !quoted;
    } else if (character === '\t' && !quoted) {
      row.push(cell); cell = '';
    } else if ((character === '\n' || character === '\r') && !quoted) {
      if (character === '\r' && text[index + 1] === '\n') index += 1;
      row.push(cell); matrix.push(row); row = []; cell = '';
    } else cell += character;
  }
  row.push(cell);
  if (row.some((value) => value !== '') || !matrix.length) matrix.push(row);
  return matrix;
}

const createRow = () => ({
  id: `new-${Date.now()}-${Math.random().toString(36).slice(2)}`,
  itemcode: '', itemname: '', itemtypecode: '', itemtypecodenm: '',
  processid: '', processcodename: '', processnm: '',
  steelgradeyn: 'N', surfaceyn: 'N', thicknessyn: 'N', widthyn: 'N', lengthyn: 'N',
  description: '', is_new: true, is_dirty: false,
});

const toRow = (item) => ({
  ...item,
  original_processid: item.processid,
  id: `${item.itemcode}:${item.processid}`,
  is_new: false,
  is_dirty: false,
});

const MATERIAL_ITEM_PICKER_COLUMNS = [
  { key: 'itemcode', label: '품목코드', width: 150 },
  { key: 'itemname', label: '원소재 품명', width: 260 },
  { key: 'itemtype', label: '형태구분', width: 140, render: (item) => item.itemtypecodenm || item.itemtypecode || '' },
];
const PROCESS_PICKER_COLUMNS = [
  { key: 'code', label: '공정코드', width: 140 },
  { key: 'name', label: '가공공정명', width: 260 },
];

function ItemPickerModal({ opened, onClose, onSelect }) {
  const [query, setQuery] = useState('');
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(false);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const pageSize = 20;

  const loadItems = useCallback(async () => {
    if (!opened) return;
    setLoading(true);
    try {
      const { data } = await axios.get('/api/item-process-master/items/picker', {
        headers: authHeaders(), params: { q: query.trim(), page, page_size: pageSize },
      });
      setItems(data.items || []);
      setTotal(data.total || 0);
    } catch {
      notifications.show({ title: '품목 조회 실패', message: '사용 중인 품목을 불러오지 못했습니다.', color: 'red' });
    } finally {
      setLoading(false);
    }
  }, [opened, query, page]);

  useEffect(() => { void loadItems(); }, [loadItems]);
  useEffect(() => { if (!opened) { setQuery(''); setPage(1); } }, [opened]);

  return <SelectPickerModal opened={opened} onClose={onClose} size="md"
    title="원소재 품목 선택" description="가공공정을 연결할 원소재 품목을 고릅니다." icon={<IconBox size={21} stroke={1.8} />}
    searchValue={query} onSearchChange={(value) => { setQuery(value); setPage(1); }} searchPlaceholder="품목코드 또는 품목명 검색"
    listTitle="원소재 품목" columns={MATERIAL_ITEM_PICKER_COLUMNS} rows={items} rowKey={(item) => item.itemcode} onSelect={onSelect}
    loading={loading} total={total} page={page} pageCount={Math.max(1, Math.ceil(total / pageSize))} onPageChange={setPage}
    emptyTitle="조회된 품목이 없습니다" emptyDescription="품목코드나 품목명을 바꿔 검색해 주세요." />;
}

function ItemAutoComplete({ row, disabled, onChange, onSelect, onOpenPicker, inputProps }) {
  const [draft, setDraft] = useState(row.itemname || row.itemcode || '');
  const [items, setItems] = useState([]);
  const [opened, setOpened] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const requestRef = useRef(0);
  const skipBlurCommitRef = useRef(false);

  const [syncedItem, setSyncedItem] = useState({ itemcode: row.itemcode, itemname: row.itemname });
  if (syncedItem.itemcode !== row.itemcode || syncedItem.itemname !== row.itemname) {
    setSyncedItem({ itemcode: row.itemcode, itemname: row.itemname });
    setDraft(row.itemname || row.itemcode || '');
  }

  useEffect(() => {
    if (disabled || !draft.trim() || draft === row.itemname || draft === row.itemcode) {
      return undefined;
    }
    const requestId = ++requestRef.current;
    const timer = window.setTimeout(async () => {
      try {
        const { data } = await axios.get('/api/item-process-master/items/suggest', { headers: authHeaders(), params: { q: draft.trim() } });
        if (requestId !== requestRef.current) return;
        setItems(data.items || []);
        setActiveIndex(-1);
        setOpened((data.items || []).length > 0);
      } catch {
        if (requestId === requestRef.current) setItems([]);
      }
    }, 70);
    return () => window.clearTimeout(timer);
  }, [draft, disabled, row.itemcode, row.itemname]);

  const choose = (item) => { setDraft(item.itemname); setOpened(false); setActiveIndex(-1); onSelect(item); };
  return (
    <Popover opened={opened && !disabled} onChange={setOpened} position="bottom-start" withinPortal width="target" shadow="none" offset={0} transitionProps={{ duration: 0 }}>
      <Popover.Target>
        <div className={classes.itemPickerCell}>
          <input {...inputProps} className={`${classes.cellInput} ${classes.itemPickerInput}`} value={draft} readOnly={disabled}
            title="돋보기 커서로 원소재 품목을 조회하거나 품목명을 입력해 주세요." onFocus={() => {
              if (draft.trim() && draft !== row.itemname && draft !== row.itemcode && items.length) setOpened(true);
            }}
            onChange={(event) => {
              const value = event.currentTarget.value;
              requestRef.current += 1;
              setDraft(value);
              setActiveIndex(-1);
              setItems([]);
              setOpened(false);
            }}
            onBlur={() => {
              if (skipBlurCommitRef.current) { skipBlurCommitRef.current = false; return; }
              setOpened(false);
              if (draft !== row.itemname && draft !== row.itemcode) {
                // 불러온 추천 중 코드·이름이 정확히 같은 품목이 하나면 그것으로, 아니면 비운다 (원소재는 마스터 품목만)
                const normalized = draft.trim().toLocaleLowerCase();
                const exact = items.filter((item) => [item.itemcode, item.itemname].some((value) => String(value || '').trim().toLocaleLowerCase() === normalized));
                if (normalized && exact.length === 1) choose(exact[0]);
                else onChange();
              }
            }}
            onKeyDown={(event) => {
              if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && opened && items.length) {
                event.preventDefault(); event.stopPropagation();
                setActiveIndex((current) => event.key === 'ArrowDown'
                  ? (current < 0 ? 0 : (current + 1) % items.length)
                  : (current < 0 ? items.length - 1 : (current - 1 + items.length) % items.length));
              } else if (event.key === 'Enter' && opened && items.length) {
                event.preventDefault(); event.stopPropagation(); choose(items[activeIndex >= 0 ? activeIndex : 0]);
              } else if (event.key === 'Tab' && (draft !== row.itemname && draft !== row.itemcode)) {
                // Tab: 고른 항목 → 코드·이름이 정확히 같은 하나 → 후보가 하나뿐이면 그것. 못 정하면 칸을 벗어날 때와 같이 처리
                // (원소재 품목은 마스터 품목만 들어가므로 정하지 못하면 품목이 비워진다 — 저장할 때 필수값으로 걸러짐)
                const shown = opened ? items : [];
                const normalized = draft.trim().toLocaleLowerCase();
                const exact = shown.filter((item) => [item.itemcode, item.itemname].some((value) => String(value || '').trim().toLocaleLowerCase() === normalized));
                const selected = activeIndex >= 0 ? shown[activeIndex] : exact.length === 1 ? exact[0] : shown.length === 1 ? shown[0] : null;
                if (selected) { skipBlurCommitRef.current = true; choose(selected); }
              } else if (event.key === 'Escape') { event.stopPropagation(); setOpened(false); setActiveIndex(-1); }
            }}
            onDoubleClick={() => { if (!disabled) onOpenPicker(); }} />
          <button type="button" className={classes.pickerButton} disabled={disabled} onClick={onOpenPicker} aria-label="원소재 품목 조회" title="원소재 품목 조회"><IconSearch size={15} /></button>
        </div>
      </Popover.Target>
      <Popover.Dropdown className={classes.suggestions}>
        {items.map((item, index) => (
          <button type="button" className={classes.suggestion} key={item.itemcode}
            aria-selected={index === activeIndex} style={index === activeIndex ? { background: 'var(--dk-bg-edf3f8, #edf3f8)' } : undefined}
            onMouseDown={(event) => event.preventDefault()} onClick={() => choose(item)}>
            <span>{item.itemname}</span>
          </button>
        ))}
      </Popover.Dropdown>
    </Popover>
  );
}

function ProcessPickerModal({ opened, onClose, options, onSelect }) {
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(1);
  const pageSize = 8;
  const normalizedQuery = query.trim().toLocaleLowerCase();
  const matches = options.filter((option) => !normalizedQuery
    || `${option.code} ${option.name}`.toLocaleLowerCase().includes(normalizedQuery));
  const pageCount = Math.max(1, Math.ceil(matches.length / pageSize));
  const pageItems = matches.slice((page - 1) * pageSize, page * pageSize);

  return <SelectPickerModal opened={opened} onClose={onClose} size="sm"
    title="가공공정 선택" description="원소재 품목에 연결할 가공공정을 고릅니다." icon={<IconTool size={21} stroke={1.8} />}
    searchValue={query} onSearchChange={(value) => { setQuery(value); setPage(1); }} searchPlaceholder="공정코드 또는 가공공정명 검색"
    listTitle="가공공정" columns={PROCESS_PICKER_COLUMNS} rows={pageItems} rowKey={(option) => option.code} onSelect={onSelect}
    total={matches.length} page={page} pageCount={pageCount} onPageChange={setPage}
    emptyTitle="등록된 가공공정이 없습니다" />;
}

function ProcessAutoComplete({ row, disabled, options, onChange, onSelect, onOpenPicker }) {
  const selectedName = options.find((option) => option.code === row.processid)?.name || row.processcodename || '';
  const [draft, setDraft] = useState(selectedName);
  const [opened, setOpened] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const skipBlurCommitRef = useRef(false);
  // 목록은 글자를 쳤을 때만 연다 (값이 있는 칸에 들어오기만 해도 열려 방향키·Enter 가 표 이동 대신 목록을 움직이던 문제)
  const typed = draft !== selectedName;
  const matches = typed ? options.filter((option) => draft.trim() && option.name.toLocaleLowerCase().includes(draft.trim().toLocaleLowerCase())).slice(0, 8) : [];

  useEffect(() => { setDraft(selectedName); }, [selectedName]);

  const choose = (option) => {
    setDraft(option.name);
    setOpened(false);
    setActiveIndex(-1);
    onSelect(option);
  };

  return (
    <Popover opened={opened && matches.length > 0 && !disabled} onChange={setOpened}
      position="bottom-start" withinPortal width="target" shadow="none" offset={0} transitionProps={{ duration: 0 }}>
      <Popover.Target>
        <div className={classes.itemPickerCell}>
          <input className={`${classes.cellInput} ${classes.itemPickerInput}`} value={draft} disabled={disabled}
            data-row-id={row.id} data-field="processid"
            onFocus={() => { if (matches.length) setOpened(true); }}
            onChange={(event) => { setDraft(event.currentTarget.value); setActiveIndex(-1); setOpened(true); }}
            onBlur={() => {
              if (skipBlurCommitRef.current) { skipBlurCommitRef.current = false; return; }
              setOpened(false);
              if (draft !== selectedName) {
                // 코드·이름이 정확히 같은 공정이 하나면 그것으로, 아니면 비운다 (공정은 등록된 코드만)
                const normalized = draft.trim().toLocaleLowerCase();
                const exact = options.filter((option) => [option.code, option.name].some((value) => String(value || '').trim().toLocaleLowerCase() === normalized));
                if (exact.length === 1) choose(exact[0]);
                else { setDraft(''); onChange(null); }
              }
            }}
            onKeyDown={(event) => {
              if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && opened && matches.length) {
                event.preventDefault(); event.stopPropagation();
                setActiveIndex((current) => event.key === 'ArrowDown'
                  ? (current < 0 ? 0 : (current + 1) % matches.length)
                  : (current < 0 ? matches.length - 1 : (current - 1 + matches.length) % matches.length));
              } else if (event.key === 'Enter' && opened && matches.length) {
                event.preventDefault(); event.stopPropagation(); choose(matches[activeIndex >= 0 ? activeIndex : 0]);
              } else if (event.key === 'Tab' && draft !== selectedName) {
                // Tab: 고른 항목 → 코드·이름이 정확히 같은 하나 → 후보가 하나뿐이면 그것. 못 정하면 칸을 벗어날 때와 같이 처리
                const normalized = draft.trim().toLocaleLowerCase();
                const exact = options.filter((option) => [option.code, option.name].some((value) => String(value || '').trim().toLocaleLowerCase() === normalized));
                const selected = activeIndex >= 0 ? matches[activeIndex] : exact.length === 1 ? exact[0] : matches.length === 1 ? matches[0] : null;
                if (selected) { skipBlurCommitRef.current = true; choose(selected); }
              } else if (event.key === 'Escape') { event.stopPropagation(); setOpened(false); setActiveIndex(-1); }
            }}
            onDoubleClick={() => { if (!disabled) onOpenPicker(); }} />
          <button type="button" className={classes.pickerButton} disabled={disabled}
            onClick={onOpenPicker} aria-label="가공공정 조회"><IconSearch size={15} /></button>
        </div>
      </Popover.Target>
      <Popover.Dropdown className={classes.suggestions}>
        {matches.map((option, index) => (
          <button type="button" className={classes.suggestion} key={option.code}
            aria-selected={index === activeIndex} style={index === activeIndex ? { background: 'var(--dk-bg-edf3f8, #edf3f8)' } : undefined}
            onMouseDown={(event) => event.preventDefault()} onClick={() => choose(option)}>
            <span>{option.name}</span>
          </button>
        ))}
      </Popover.Dropdown>
    </Popover>
  );
}

const ProcessRuleTableRow = memo(function ProcessRuleTableRow({
  row, index, selected, saving, processOptions, onToggleSelection, onChangeRow,
  onSelectItem, onSelectProcess, onClearProcess, setPickerTarget, setProcessPickerTarget,
}) {
  return (
    <tr className={`${row.is_new ? classes.newRow : ''} ${row.is_dirty ? classes.dirtyRow : ''} ${selected ? classes.selectedRow : ''}`}>
      <td className={classes.checkCell}><input type="checkbox" checked={selected} onChange={(event) => onToggleSelection(row.id, event.nativeEvent.shiftKey)} /></td>
      <td className={classes.numberCell}>{index + 1}</td>
      <td><ItemAutoComplete row={row} disabled={!row.is_new || saving}
        inputProps={{ ...(row.is_new && !row.itemcode ? { 'data-new-item-input': row.id } : {}), 'data-row-id': row.id, 'data-field': 'itemname' }}
        onChange={() => onSelectItem(row.id, { itemcode: '', itemname: '', itemtypecode: '', itemtypecodenm: '' })}
        onSelect={(item) => onSelectItem(row.id, item)} onOpenPicker={() => setPickerTarget(row.id)} /></td>
      <td><ProcessAutoComplete row={row} disabled={saving} options={processOptions}
        onChange={(option) => option ? onSelectProcess(row.id, option) : onClearProcess(row.id)}
        onSelect={(option) => onSelectProcess(row.id, option)} onOpenPicker={() => setProcessPickerTarget(row.id)} /></td>
      <td><input className={classes.cellInput} value={row.processnm} data-row-id={row.id} data-field="processnm" disabled={saving}
        onChange={(event) => onChangeRow(row.id, 'processnm', event.currentTarget.value)} /></td>
      {YES_NO_FIELDS.map((field) => <td key={field} className={classes.flagCell}>
        <select className={`${classes.cellSelect} ${classes.flagSelect} ${(row[field] || 'N') === 'Y' ? classes.flagYes : classes.flagNo}`} aria-label={field} data-row-id={row.id} data-field={field} value={row[field] || 'N'} disabled={saving}
          onChange={(event) => onChangeRow(row.id, field, event.currentTarget.value)}>
          <option value="Y">가능</option><option value="N">불가</option>
        </select>
      </td>)}
      <td><input className={classes.cellInput} value={row.description || ''} data-row-id={row.id} data-field="description" disabled={saving}
        onChange={(event) => onChangeRow(row.id, 'description', event.currentTarget.value)} /></td>
    </tr>
  );
});

export default function ItemProcessMaster() {
  const pageLayout = useContext(PageRibbonContext);
  const registerPageRibbon = pageLayout?.registerPageRibbon;
  const [rows, setRows] = useState([]);
  const [selectedIds, setSelectedIds] = useState([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [filterOpen, setFilterOpen] = useState(true);
  const [queryInput, setQueryInput] = useState('');
  const [query, setQuery] = useState('');
  const [processFilterInput, setProcessFilterInput] = useState('');
  const [processFilter, setProcessFilter] = useState('');
  const [itemtypeFilterInput, setItemtypeFilterInput] = useState('');
  const [itemtypeFilter, setItemtypeFilter] = useState('');
  const [outputNameFilterInput, setOutputNameFilterInput] = useState('');
  const [outputNameFilter, setOutputNameFilter] = useState('');
  const [processOptions, setProcessOptions] = useState([]);
  const [pickerTarget, setPickerTarget] = useState('');
  const [processPickerTarget, setProcessPickerTarget] = useState('');
  const [deleteRequest, setDeleteRequest] = useState(null);
  const [searchAsk, setSearchAsk] = useState(false);   // 저장하지 않은 줄이 있을 때 [조회] 확인 창
  const tableViewportRef = useRef(null);
  const pendingNewRowRef = useRef('');
  const loadRowsRequestRef = useRef(0);
  const selectionAnchorRef = useRef('');
  const resizeColumnRef = useRef(null);
  const [columnWidths, setColumnWidths] = useState(TABLE_COLUMN_WIDTHS);
  const rowsRef = useRef(rows);
  rowsRef.current = rows;

  const loadOptions = useCallback(async () => {
    try {
      // 지난번 값(메모리 캐시)으로 먼저 채우고 서버 값으로 바꾼다
      // 서버 목록에는 사용중지 공정도 (사용중지) 표시로 뒤에 붙어 온다 → 행 입력용 선택지는 사용 중인 것만
      const activeOnly = (list) => (list || []).filter((option) => option.active !== false);
      const cached = peekMaster('item-process-master:options');
      if (cached) setProcessOptions(activeOnly(cached.processes));
      const data = await loadMaster('item-process-master:options', async () => (await axios.get('/api/item-process-master/options', { headers: authHeaders() })).data);
      setProcessOptions(activeOnly(data.processes));
    } catch {
      notifications.show({ title: '조회조건 조회 실패', message: '가공공정과 형태구분을 불러오지 못했습니다.', color: 'red' });
    }
  }, []);

  const loadRows = useCallback(async () => {
    const requestId = ++loadRowsRequestRef.current;
    setLoading(true);
    try {
      const { data } = await axios.get('/api/item-process-master/rules', {
        headers: authHeaders(), params: { q: query, process_name: processFilter, itemtype_name: itemtypeFilter, output_name: outputNameFilter },
      });
      if (requestId !== loadRowsRequestRef.current) return;
      setRows((data.items || []).map(toRow));
      setSelectedIds([]);
      selectionAnchorRef.current = '';
    } catch (error) {
      if (requestId === loadRowsRequestRef.current) {
        notifications.show({ title: '가공공정 조회 실패', message: apiErrorMessage(error, '목록을 불러오지 못했습니다.'), color: 'red' });
      }
    } finally {
      if (requestId === loadRowsRequestRef.current) setLoading(false);
    }
  }, [query, processFilter, itemtypeFilter, outputNameFilter]);

  // 탭에 돌아오면 지금 조건 그대로 다시 불러온다 (다른 탭에서 데이터가 바뀌었을 수 있음)
  usePageReactivated(() => { void loadOptions(); });
  useEffect(() => { void loadOptions(); }, [loadOptions]);
  useEffect(() => { void loadRows(); }, [loadRows]);

  const changeRow = useCallback((id, field, value) => {
    setRows((current) => current.map((row) => row.id === id ? { ...row, [field]: value, is_dirty: !row.is_new } : row));
  }, []);

  const selectItem = useCallback((rowId, item) => {
    setRows((current) => current.map((row) => row.id === rowId ? {
      ...row, itemcode: item.itemcode, itemname: item.itemname,
      itemtypecode: item.itemtypecode || '', itemtypecodenm: item.itemtypecodenm || '',
    } : row));
    setPickerTarget('');
  }, []);

  const selectProcess = useCallback((rowId, option) => {
    setRows((current) => current.map((row) => row.id === rowId
      ? { ...row, processid: option.code, processcodename: option.name, is_dirty: !row.is_new }
      : row));
    setProcessPickerTarget('');
  }, []);

  const clearProcess = useCallback((rowId) => {
    setRows((current) => current.map((row) => row.id === rowId
      ? { ...row, processid: '', processcodename: '', is_dirty: !row.is_new }
      : row));
  }, []);

  const addRow = useCallback(() => {
    const row = createRow();
    pendingNewRowRef.current = row.id;
    setRows((current) => [...current, row]);
    setSelectedIds([]);
    selectionAnchorRef.current = '';
  }, []);

  useEffect(() => {
    if (!pendingNewRowRef.current) return;
    const rowId = pendingNewRowRef.current;
    pendingNewRowRef.current = false;
    requestAnimationFrame(() => {
      const viewport = tableViewportRef.current;
      if (viewport) viewport.scrollTop = viewport.scrollHeight;
      const input = [...(viewport?.querySelectorAll('[data-new-item-input]') || [])]
        .find((element) => element.dataset.newItemInput === rowId);
      input?.focus({ preventScroll: true });
    });
  }, [rows]);

  const copyRow = useCallback(() => {
    if (selectedIds.length !== 1) return;
    const source = rows.find((row) => row.id === selectedIds[0]);
    if (!source) return;
    const row = { ...createRow(), itemcode: source.itemcode, itemname: source.itemname,
      itemtypecode: source.itemtypecode, itemtypecodenm: source.itemtypecodenm,
      processnm: source.processnm, steelgradeyn: source.steelgradeyn, surfaceyn: source.surfaceyn,
      thicknessyn: source.thicknessyn, widthyn: source.widthyn, lengthyn: source.lengthyn,
      description: source.description };
    setRows((current) => [...current, row]);
    setSelectedIds([row.id]);
    selectionAnchorRef.current = row.id;
  }, [rows, selectedIds]);

  const saveRows = useCallback(async () => {
    const changed = rows.filter((row) => row.is_new || row.is_dirty);
    if (!changed.length) {
      notifications.show({ title: '저장할 내용 없음', message: '변경된 가공공정이 없습니다.', color: 'gray' });
      return;
    }
    const invalid = changed.find((row) => !row.itemcode || !row.processid || !row.processnm.trim());
    if (invalid) {
      notifications.show({ title: '필수값 확인', message: '원소재 품목, 가공공정, 가공품명을 모두 입력해 주세요.', color: 'orange' });
      return;
    }
    const keys = changed.map((row) => `${row.itemcode}\u0000${row.processid}`);
    if (new Set(keys).size !== keys.length || changed.some((row) => rows.some((other) => other.id !== row.id && other.itemcode === row.itemcode && other.processid === row.processid))) {
      notifications.show({ title: '가공공정 중복', message: '동일한 원소재 품목과 가공공정은 한 번만 등록할 수 있습니다.', color: 'orange' });
      return;
    }
    setSaving(true);
    try {
      const items = changed.map(({ id, itemname, itemtypecode, itemtypecodenm, processcodename, is_dirty, ...item }) => item);
      await axios.put('/api/item-process-master/rules', { items }, { headers: authHeaders() });
      notifications.show({ title: '저장 완료', message: `${changed.length.toLocaleString()}개 가공공정을 저장했습니다.`, color: 'teal' });
      await loadRows();
    } catch (error) {
      notifications.show({ title: '저장 실패', message: apiErrorMessage(error, '가공공정을 저장하지 못했습니다.'), color: 'red' });
    } finally {
      setSaving(false);
    }
  }, [rows, loadRows]);

  const requestDelete = useCallback(() => {
    const selected = rows.filter((row) => selectedIds.includes(row.id));
    if (!selected.length) return;
    const saved = selected.filter((row) => !row.is_new);
    const unsavedIds = new Set(selected.filter((row) => row.is_new).map((row) => row.id));
    if (unsavedIds.size) setRows((current) => current.filter((row) => !unsavedIds.has(row.id)));
    if (saved.length) setDeleteRequest(saved);
    else setSelectedIds([]);
  }, [rows, selectedIds]);

  const confirmDelete = useCallback(async () => {
    if (!deleteRequest?.length) return;
    setSaving(true);
    try {
      await axios.post('/api/item-process-master/rules/delete', {
        items: deleteRequest.map((row) => ({ itemcode: row.itemcode, processid: row.processid })),
      }, { headers: authHeaders() });
      notifications.show({ title: '삭제 완료', message: `${deleteRequest.length.toLocaleString()}개 가공공정을 삭제했습니다.`, color: 'teal' });
      setDeleteRequest(null);
      await loadRows();
    } catch (error) {
      notifications.show({ title: '삭제 실패', message: apiErrorMessage(error, '가공공정을 삭제하지 못했습니다.'), color: 'red' });
    } finally {
      setSaving(false);
    }
  }, [deleteRequest, loadRows]);

  const exportRows = useCallback(async () => {
    if (!rows.length) {
      notifications.show({ title: '다운로드할 가공공정 없음', message: '조회된 가공공정이 없습니다.', color: 'orange' });
      return;
    }
    const flagLabel = (value) => String(value || 'N').trim().toUpperCase() === 'Y' ? '가능' : '불가';
    const exportFields = [
      ['No.', (_, index) => index + 1],
      ['원소재 품명', (row) => row.itemname || ''],
      ['가공공정', (row) => row.processcodename || row.processid || ''],
      ['가공품명', (row) => row.processnm || ''],
      ['강종', (row) => flagLabel(row.steelgradeyn)],
      ['표면', (row) => flagLabel(row.surfaceyn)],
      ['두께', (row) => flagLabel(row.thicknessyn)],
      ['폭', (row) => flagLabel(row.widthyn)],
      ['길이', (row) => flagLabel(row.lengthyn)],
      ['비고', (row) => row.description || ''],
      ['등록일자', (row) => formatExcelDateTime(row.created_at)],
      ['수정일자', (row) => formatExcelDateTime(row.updated_at)],
      ['등록자', (row) => row.created_by || ''],
      ['수정자', (row) => row.updated_by || ''],
    ];
    const XLSX = await loadXLSXOrNotify();
    if (!XLSX) return;
    const worksheet = XLSX.utils.aoa_to_sheet([
      exportFields.map(([label]) => label),
      ...rows.map((row, index) => exportFields.map(([, getValue]) => getValue(row, index))),
    ]);
    applyExcelHeaderStyle(worksheet, exportFields.length);
    worksheet['!cols'] = exportFields.map(([label]) => ({ wch: Math.min(30, Math.max(12, String(label).length + 4)) }));
    worksheet['!autofilter'] = { ref: XLSX.utils.encode_range({ s: { r: 0, c: 0 }, e: { r: rows.length, c: exportFields.length - 1 } }) };
    const today = kstDate();
    const fileDate = `${today.getFullYear()}${String(today.getMonth() + 1).padStart(2, '0')}${String(today.getDate()).padStart(2, '0')}`;
    const workbook = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(workbook, worksheet, '가공공정관리');
    XLSX.writeFile(workbook, `가공공정관리_${fileDate}.xlsx`);
  }, [rows]);

  const runSearch = useCallback(() => {
    setSearchAsk(false);
    const next = [queryInput, processFilterInput, itemtypeFilterInput, outputNameFilterInput].map((value) => value.trim());
    // 조건이 그대로면 위 useEffect 가 돌지 않으므로 직접 다시 불러온다
    if ([query, processFilter, itemtypeFilter, outputNameFilter].every((value, index) => value === next[index])) {
      void loadRows();
      return;
    }
    setQuery(next[0]);
    setProcessFilter(next[1]);
    setItemtypeFilter(next[2]);
    setOutputNameFilter(next[3]);
  }, [queryInput, processFilterInput, itemtypeFilterInput, outputNameFilterInput, query, processFilter, itemtypeFilter, outputNameFilter, loadRows]);
  const applySearch = useCallback(() => {
    if (rowsRef.current.some((row) => row.is_new || row.is_dirty)) setSearchAsk(true);
    else runSearch();
  }, [runSearch]);
  useEffect(() => {
    if (!registerPageRibbon) return undefined;
    registerPageRibbon(<ErpRibbon onSearch={applySearch} onAdd={addRow} onCopy={copyRow} onExcel={exportRows} useSaveColor={false}
      onSave={saveRows} onDelete={requestDelete}
      disabled={{ search: loading, add: loading || saving, copy: selectedIds.length !== 1 || saving, excel: loading || !rows.length,
        save: loading || saving, delete: selectedIds.length === 0 || saving }} loading={{ save: saving }} />);
    return () => registerPageRibbon(null);
  }, [registerPageRibbon, applySearch, addRow, copyRow, exportRows, saveRows, requestDelete, loading, saving, rows.length, selectedIds.length]);

  const allSelected = rows.length > 0 && rows.every((row) => selectedIds.includes(row.id));
  const tableWidth = columnWidths.reduce((sum, width) => sum + width, 0);
  const toggleRowSelection = useCallback((id, shiftKey = false) => {
    setSelectedIds((current) => {
      const anchorId = selectionAnchorRef.current || current[current.length - 1];
      const currentRows = rowsRef.current;
      const from = currentRows.findIndex((row) => row.id === anchorId);
      const to = currentRows.findIndex((row) => row.id === id);
      if (shiftKey && from >= 0 && to >= 0) {
        selectionAnchorRef.current = id;
        return [...new Set([...current, ...currentRows.slice(Math.min(from, to), Math.max(from, to) + 1).map((row) => row.id)])];
      }
      selectionAnchorRef.current = id;
      return current.includes(id) ? current.filter((selectedId) => selectedId !== id) : [...current, id];
    });
  }, []);
  const toggleAllRows = useCallback((checked) => {
    setSelectedIds(checked ? rowsRef.current.map((row) => row.id) : []);
    selectionAnchorRef.current = '';
  }, []);
  const handleGridKeyDown = useCallback((event) => {
    const target = event.target;
    const isTextInput = target instanceof HTMLInputElement;
    if ((!isTextInput && !(target instanceof HTMLSelectElement)) || !target.dataset.rowId || !target.dataset.field) return;
    const rowIndex = rows.findIndex((row) => row.id === target.dataset.rowId);
    const fieldIndex = GRID_FIELDS.indexOf(target.dataset.field);
    if (rowIndex < 0 || fieldIndex < 0) return;

    let rowDelta = 0;
    let columnDelta = 0;
    if (event.key === 'Tab') columnDelta = event.shiftKey ? -1 : 1;
    else if (isTextInput && event.key === 'Enter') rowDelta = event.shiftKey ? -1 : 1;
    else if (isTextInput && event.key === 'ArrowDown') rowDelta = 1;
    else if (isTextInput && event.key === 'ArrowUp') rowDelta = -1;
    else if (isTextInput && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
      const hasSelection = target.selectionStart !== target.selectionEnd;
      const atEdge = event.key === 'ArrowLeft' ? target.selectionStart === 0 : target.selectionEnd === target.value.length;
      if (hasSelection || !atEdge) return;
      columnDelta = event.key === 'ArrowLeft' ? -1 : 1;
    } else return;

    const viewport = tableViewportRef.current;
    if (!viewport) return;
    let nextRow = rowIndex;
    let nextColumn = fieldIndex;
    for (let attempt = 0; attempt < rows.length * GRID_FIELDS.length; attempt += 1) {
      nextRow += rowDelta;
      nextColumn += columnDelta;
      if (nextColumn < 0) { nextRow -= 1; nextColumn = GRID_FIELDS.length - 1; }
      else if (nextColumn >= GRID_FIELDS.length) { nextRow += 1; nextColumn = 0; }
      if (nextRow < 0 || nextRow >= rows.length) break;

      const nextRowId = rows[nextRow].id;
      const nextField = GRID_FIELDS[nextColumn];
      const nextInput = [...viewport.querySelectorAll('[data-row-id][data-field]')]
        .find((element) => element.dataset.rowId === nextRowId && element.dataset.field === nextField);
      if (!nextInput || nextInput.disabled || nextInput.readOnly) continue;

      event.preventDefault();
      const rect = nextInput.getBoundingClientRect();
      const viewportRect = viewport.getBoundingClientRect();
      if (rect.top < viewportRect.top) viewport.scrollTop -= viewportRect.top - rect.top;
      else if (rect.bottom > viewportRect.bottom) viewport.scrollTop += rect.bottom - viewportRect.bottom;
      if (rect.left < viewportRect.left) viewport.scrollLeft -= viewportRect.left - rect.left;
      else if (rect.right > viewportRect.right) viewport.scrollLeft += rect.right - viewportRect.right;
      nextInput.focus({ preventScroll: true });
      return;
    }
  }, [rows]);
  // 엑셀 붙여넣기 (현재 칸 · 범위 왼쪽 위부터): 품목은 마스터 조회(신규 행만), 공정은 코드/이름, 가능·불가 칸은 Y/N 으로만.
  // 빈 칸은 건너뛰고, 기준에 맞지 않는 값은 반영하지 않고 알려 준다. 모자란 행은 새 행으로 붙인다.
  const pasteRuleText = useCallback(async (startRowId, startField, clipboardText) => {
    const matrix = parseClipboardTsv(clipboardText);
    const startRow = rowsRef.current.findIndex((row) => row.id === startRowId);
    const startColumn = GRID_FIELDS.indexOf(startField);
    if (startRow < 0 || startColumn < 0 || !matrix.length) return;

    const nextRows = [...rowsRef.current];
    while (nextRows.length < startRow + matrix.length) nextRows.push(createRow());
    const itemLookupCache = new Map();
    const lookupItem = async (value) => {
      if (!itemLookupCache.has(value)) {
        itemLookupCache.set(value, axios.get('/api/item-process-master/items/suggest', {
          headers: authHeaders(), params: { q: value },
        }).then(({ data }) => data.items || []).catch(() => []));
      }
      const candidates = await itemLookupCache.get(value);
      const normalized = value.trim().toLocaleLowerCase();
      const codeMatch = candidates.find((item) => String(item.itemcode).trim().toLocaleLowerCase() === normalized);
      if (codeMatch) return codeMatch;
      const nameMatches = candidates.filter((item) => String(item.itemname).trim().toLocaleLowerCase() === normalized);
      return nameMatches.length === 1 ? nameMatches[0] : null;
    };
    let applied = 0;
    let unresolved = 0;

    for (let rowOffset = 0; rowOffset < matrix.length; rowOffset += 1) {
      const rowIndex = startRow + rowOffset;
      let row = nextRows[rowIndex];
      for (let columnOffset = 0; columnOffset < matrix[rowOffset].length; columnOffset += 1) {
        const field = GRID_FIELDS[startColumn + columnOffset];
        const value = String(matrix[rowOffset][columnOffset] ?? '').trim();
        if (!field || !value) continue;

        if (field === 'itemname') {
          if (!row.is_new) { unresolved += 1; continue; }
          const item = await lookupItem(value);
          if (!item) { unresolved += 1; continue; }
          row = { ...row, itemcode: item.itemcode, itemname: item.itemname,
            itemtypecode: item.itemtypecode || '', itemtypecodenm: item.itemtypecodenm || '' };
        } else if (field === 'processid') {
          const normalized = value.toLocaleLowerCase();
          const codeMatch = processOptions.find((option) => String(option.code).trim().toLocaleLowerCase() === normalized);
          const nameMatches = processOptions.filter((option) => String(option.name).trim().toLocaleLowerCase() === normalized);
          const process = codeMatch || (nameMatches.length === 1 ? nameMatches[0] : null);
          if (!process) { unresolved += 1; continue; }
          row = { ...row, processid: process.code, processcodename: process.name };
        } else if (YES_NO_FIELDS.includes(field)) {
          const normalized = value.toLocaleLowerCase();
          if (['y', 'yes', '가능'].includes(normalized)) row = { ...row, [field]: 'Y' };
          else if (['n', 'no', '불가'].includes(normalized)) row = { ...row, [field]: 'N' };
          else { unresolved += 1; continue; }
        } else row = { ...row, [field]: value };
        row = { ...row, is_dirty: !row.is_new };
        applied += 1;
      }
      nextRows[rowIndex] = row;
    }

    setRows(nextRows);
    setSelectedIds([]);
    selectionAnchorRef.current = '';
    if (nextRows.length > rowsRef.current.length) requestAnimationFrame(() => {
      if (tableViewportRef.current) tableViewportRef.current.scrollTop = tableViewportRef.current.scrollHeight;
    });
    if (unresolved) notifications.show({ title: '엑셀 붙여넣기 확인', message: `${applied}개 셀을 반영했고 ${unresolved}개 셀은 기존 품목·공정 기준에 맞지 않아 건너뛰었습니다.`, color: 'orange' });
    else notifications.show({ title: '엑셀 붙여넣기 완료', message: `${applied}개 셀을 표에 반영했습니다. 저장을 눌러 적용해 주세요.`, color: 'teal' });
  }, [processOptions]);

  // ── 엑셀식 입력 (매입등록과 같음) ──
  // 채우기는 원본 행에서 그대로 복사: 품목(코드·이름·형태)은 신규 행에만, 공정은 코드·이름 짝으로. 지우기는 가능·불가 목록을 빼고.
  const ruleRowKeys = useMemo(() => rows.map((row) => row.id), [rows]);
  const ruleCellText = useCallback((rowId, field) => {
    const row = rowsRef.current.find((item) => item.id === rowId);
    if (!row) return '';
    if (field === 'processid') return processOptions.find((option) => option.code === row.processid)?.name || row.processcodename || row.processid || '';
    if (YES_NO_FIELDS.includes(field)) return (row[field] || 'N') === 'Y' ? '가능' : '불가';
    return String(row[field] ?? '');
  }, [processOptions]);
  const writeRuleCells = useCallback((cells, mode) => {
    setRows((current) => {
      const byId = new Map(current.map((row) => [row.id, row]));
      cells.forEach(({ rowKey, field, sourceKey }) => {
        const row = byId.get(rowKey);
        if (!row) return;
        const source = mode === 'fill' ? byId.get(sourceKey) : null;
        if (mode === 'fill' && !source) return;
        let next = row;
        if (field === 'itemname') {
          if (!row.is_new) return;   // 저장된 행의 원소재는 바꿀 수 없다 (키)
          next = mode === 'fill'
            ? { ...row, itemcode: source.itemcode, itemname: source.itemname, itemtypecode: source.itemtypecode || '', itemtypecodenm: source.itemtypecodenm || '' }
            : { ...row, itemcode: '', itemname: '', itemtypecode: '', itemtypecodenm: '' };
        } else if (field === 'processid') {
          next = mode === 'fill' ? { ...row, processid: source.processid, processcodename: source.processcodename } : { ...row, processid: '', processcodename: '' };
        } else if (YES_NO_FIELDS.includes(field)) {
          if (mode !== 'fill') return;   // 가능·불가는 목록이라 지우지 않는다
          next = { ...row, [field]: source[field] || 'N' };
        } else next = { ...row, [field]: mode === 'fill' ? source[field] ?? '' : '' };
        byId.set(rowKey, { ...next, is_dirty: !next.is_new });
      });
      return current.map((row) => byId.get(row.id) || row);
    });
  }, []);
  const focusRuleCell = (rowId, field) => requestAnimationFrame(() => {
    tableViewportRef.current?.querySelector(`[data-row-id="${CSS.escape(rowId)}"][data-field="${field}"]`)?.focus();
  });
  // Ctrl+Enter: 아래에 빈 행 · Ctrl+Shift+Enter: 현재 행 복제 ([복사]와 같은 값 — 품목·공정 중복을 막으려 공정은 비운다)
  const insertRule = useCallback((rowId, field, duplicate) => {
    if (saving) return;
    const source = rowsRef.current.find((row) => row.id === rowId);
    if (!source) return;
    const row = duplicate ? { ...createRow(), itemcode: source.itemcode, itemname: source.itemname,
      itemtypecode: source.itemtypecode, itemtypecodenm: source.itemtypecodenm,
      processnm: source.processnm, steelgradeyn: source.steelgradeyn, surfaceyn: source.surfaceyn,
      thicknessyn: source.thicknessyn, widthyn: source.widthyn, lengthyn: source.lengthyn,
      description: source.description } : createRow();
    setRows((current) => {
      const index = current.findIndex((item) => item.id === rowId);
      const next = [...current];
      next.splice(index < 0 ? next.length : index + 1, 0, row);
      return next;
    });
    focusRuleCell(row.id, duplicate ? 'processid' : field);
  }, [saving]);
  const appendRule = useCallback((field) => {
    if (saving) return;
    const row = createRow();
    setRows((current) => [...current, row]);
    focusRuleCell(row.id, field);
  }, [saving]);
  const { gridProps: ruleGridProps } = useExcelGrid({
    wrapRef: tableViewportRef, rowKeys: ruleRowKeys, fields: GRID_FIELDS, rowAttr: 'data-row-id', fieldAttr: 'data-field',
    getCellText: ruleCellText, writeCells: writeRuleCells,
    pasteText: (rowId, field, text) => { void pasteRuleText(rowId, field, text); },
    insertRow: insertRule, appendRow: appendRule, checkedRowKeys: selectedIds,
    disabled: saving || loading, rangeClass: classes.rangeCell,
  });
  const startColumnResize = (event, index) => {
    event.preventDefault();
    event.stopPropagation();
    event.currentTarget.setPointerCapture(event.pointerId);
    resizeColumnRef.current = { index, startX: event.clientX, startWidth: columnWidths[index] };
  };
  const moveColumnResize = (event) => {
    const resizing = resizeColumnRef.current;
    if (!resizing) return;
    const nextWidth = Math.max(TABLE_COLUMN_MIN_WIDTHS[resizing.index], resizing.startWidth + event.clientX - resizing.startX);
    setColumnWidths((current) => current.map((width, index) => index === resizing.index ? nextWidth : width));
  };
  const stopColumnResize = () => { resizeColumnRef.current = null; };
  const pendingNewCount = rows.filter((row) => row.is_new).length;
  const pendingEditCount = rows.filter((row) => row.is_dirty).length;
  const renderHeader = (label, index, className = '', required = false) => (
    <th className={className} style={{ width: columnWidths[index] }} key={index}>
      <span>{label}{required && <span className={classes.required} aria-hidden="true"> *</span>}</span>
      <span className={classes.columnResizer} role="separator" aria-orientation="vertical" aria-label={`${label}${required ? ' *' : ''} 열 너비 조정`}
        onPointerDown={(event) => startColumnResize(event, index)} onPointerMove={moveColumnResize} onPointerUp={stopColumnResize}
        onPointerCancel={stopColumnResize} />
    </th>
  );

  return (
    <Box className={`${simpleTheme.simple} ${sharedClasses.pageShell} ${classes.page}`}>
      <ErpBreadcrumb parent="가공" current="가공공정관리" filterOpen={filterOpen} onOpenFilters={() => setFilterOpen(true)} />
      <Box className={classes.workspace}>
        <Paper className={`${sharedClasses.panel} ${classes.panel}`} withBorder>
          <Group className={classes.header} justify="space-between" align="flex-start">
            <Box><Group gap={9}><Text className={classes.title}>가공공정 등록</Text><Badge className={classes.count}>{rows.length.toLocaleString()}개</Badge></Group>
              <Text className={classes.subtitle} mt={5}>원소재 품목별 가공공정과 가공품명, 규격 적용 항목을 관리합니다.</Text></Box>
            {(pendingNewCount > 0 || pendingEditCount > 0 || selectedIds.length > 0) && <Group gap={6} className={classes.statusChips}>
              {selectedIds.length > 0 && <span className={`${classes.chip} ${classes.chipSelected}`}>선택 <b>{selectedIds.length.toLocaleString()}</b></span>}
              {pendingNewCount > 0 && <span className={`${classes.chip} ${classes.chipNew}`}>신규 <b>{pendingNewCount.toLocaleString()}</b></span>}
              {pendingEditCount > 0 && <span className={`${classes.chip} ${classes.chipDirty}`}>수정 <b>{pendingEditCount.toLocaleString()}</b></span>}
              <span className={classes.chipHint}>저장 전</span>
            </Group>}
          </Group>
          <Box className={classes.tableViewport} ref={tableViewportRef} onKeyDown={handleGridKeyDown} {...ruleGridProps}>
            {loading ? <Box className={classes.loading}><Loader color="red" size="sm" /></Box> : (
              <table className={classes.table} style={{ width: tableWidth, minWidth: tableWidth }}>
                <colgroup>{columnWidths.map((width, index) => <col key={index} style={{ width }} />)}</colgroup>
                <thead><tr>
                  {renderHeader(<input type="checkbox" checked={allSelected} onChange={(event) => toggleAllRows(event.currentTarget.checked)} />, 0, classes.checkCell)}
                  {renderHeader('No.', 1, classes.numberCell)}{renderHeader('원소재 품명', 2, classes.nameCell, true)}
                  {renderHeader('가공공정', 3, classes.processCell, true)}{renderHeader('가공품명', 4, classes.outputCell, true)}
                  {renderHeader('강종', 5, classes.flagCell)}{renderHeader('표면', 6, classes.flagCell)}{renderHeader('두께', 7, classes.flagCell)}
                  {renderHeader('폭', 8, classes.flagCell)}{renderHeader('길이', 9, classes.flagCell)}{renderHeader('비고', 10, classes.descriptionCell)}
                </tr></thead>
                <tbody>
                  {rows.map((row, index) => <ProcessRuleTableRow key={row.id} row={row} index={index}
                    selected={selectedIds.includes(row.id)} saving={saving} processOptions={processOptions}
                    onToggleSelection={toggleRowSelection} onChangeRow={changeRow} onSelectItem={selectItem}
                    onSelectProcess={selectProcess} onClearProcess={clearProcess}
                    setPickerTarget={setPickerTarget} setProcessPickerTarget={setProcessPickerTarget} />)}
                  {!rows.length && <tr className={classes.emptyRow}><td className={classes.emptyCell} colSpan={11}>
                    <Box className={classes.emptyState}>
                      <span className={classes.emptyIcon}><IconTool size={24} stroke={1.6} /></span>
                      <strong>등록된 가공공정이 없습니다.</strong>
                      <span>리본의 [추가]로 행을 만들고 원소재 품목과 가공공정을 지정해 주세요.</span>
                    </Box>
                  </td></tr>}
                </tbody>
              </table>
            )}
          </Box>
          <Group className={`${sharedClasses.footer} ${classes.footer}`} justify="space-between"><Text size="xs" c="dimmed">조회 {rows.length.toLocaleString()}개 · 품목명 입력 또는 돋보기로 원소재 품목을 선택할 수 있습니다.</Text>
            <Group gap={10} className={classes.legend}><span><i className={classes.legendNew} />신규</span><span><i className={classes.legendDirty} />수정</span><span><i className={classes.legendSelected} />선택</span></Group></Group>
        </Paper>
        {filterOpen && <Paper component="aside" className={classes.filterSidebar} withBorder>
          <Group className={classes.filterHeader} justify="space-between"><Text>조회조건</Text><ActionIcon variant="subtle" color="gray" onClick={() => setFilterOpen(false)}><IconX size={16} /></ActionIcon></Group>
          <Stack className={classes.filterFields} gap="sm">
            <TextInput label="품목/가공품명" placeholder="품목코드, 품목명 또는 가공품명" value={queryInput}
              onChange={(event) => setQueryInput(event.currentTarget.value)} onKeyDown={(event) => { if (event.key === 'Enter') applySearch(); }} />
            <TextInput label="공정구분" placeholder="공정명 입력" value={processFilterInput}
              onChange={(event) => setProcessFilterInput(event.currentTarget.value)} onKeyDown={(event) => { if (event.key === 'Enter') applySearch(); }} />
            <TextInput label="형태구분" placeholder="형태명 입력" value={itemtypeFilterInput}
              onChange={(event) => setItemtypeFilterInput(event.currentTarget.value)} onKeyDown={(event) => { if (event.key === 'Enter') applySearch(); }} />
            <TextInput label="가공품명" placeholder="가공품명 입력" value={outputNameFilterInput}
              onChange={(event) => setOutputNameFilterInput(event.currentTarget.value)} onKeyDown={(event) => { if (event.key === 'Enter') applySearch(); }} />
          </Stack>
        </Paper>}
      </Box>

      <ItemPickerModal opened={Boolean(pickerTarget)} onClose={() => setPickerTarget('')}
        onSelect={(item) => { if (pickerTarget) selectItem(pickerTarget, item); }} />
      <ProcessPickerModal key={processPickerTarget || 'closed'} opened={Boolean(processPickerTarget)} onClose={() => setProcessPickerTarget('')}
        options={processOptions} onSelect={(option) => { if (processPickerTarget) selectProcess(processPickerTarget, option); }} />
      <ConfirmDeleteModal opened={Boolean(deleteRequest?.length)} onClose={() => setDeleteRequest(null)} onConfirm={confirmDelete} loading={saving}
        title="가공공정을 삭제할까요?" target={`선택 ${deleteRequest?.length || 0}개 가공공정`} message="선택한 가공공정이 삭제되며" note="삭제한 가공공정은 복구할 수 없습니다." />
      <UnsavedConfirmModal opened={searchAsk} onClose={() => setSearchAsk(false)} onConfirm={runSearch} />
    </Box>
  );
}
