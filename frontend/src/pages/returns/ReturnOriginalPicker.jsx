import { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { Button, Pagination, Select, TextInput } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconFileImport, IconSearch } from '@tabler/icons-react';
import ErpDateInput from '../../components/common/ErpDateInput';
import PickerModal, { PickerEmpty, pickerClasses } from '../../components/common/PickerModal';
import codeClasses from '../../styles/pages/CodeMasterPage.module.css';
import { kstDate, todayKST } from '../../utils/dateFormat';
import { apiErrorMessage } from '../../utils/apiError';
import { decimalText, formatAmount, formatNumber, returnableOf, roundTo } from './returnMath';

// 원전표 불러오기 = 매출 재고 선택과 같은 모양: 원전표 줄을 한 표에 펼쳐 체크하고, 반품 수량 · 중량을 표에서 바로 입력한다.
// 반품전표 한 장 = 원전표 하나 → 첫 줄을 체크하면 같은 원전표 줄만 더 고를 수 있다 (다른 전표 줄은 흐리게).
const PAGE_SIZE = 50;
const PAGE_OPTIONS = [{ value: '25', label: '25개씩' }, { value: '50', label: '50개씩' }, { value: '100', label: '100개씩' }];
const SHOW_OPTIONS = [{ value: 'Y', label: '반품 가능만' }, { value: 'N', label: '전체' }];
const NUMBER_FILTERS = ['thickness', 'width', 'length'];
const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const lineKey = (line) => `${line.receiptno}\u001f${line.lineno}`;
const cleanNumber = (value) => String(value ?? '').replace(/,/g, '').replace(/[^\d.]/g, '').replace(/(\..*)\./g, '$1');
const limitFraction = (value, digits) => {
  const [whole, fraction] = cleanNumber(value).split('.');
  return fraction === undefined ? whole : `${whole}.${fraction.slice(0, digits)}`;
};
// 입력 칸 표시: 정수부만 천 단위 쉼표 (입력 중인 소수점 · 소수 자리는 그대로)
const groupedText = (value) => {
  const raw = cleanNumber(value);
  if (!raw) return '';
  const [whole, ...fraction] = raw.split('.');
  const grouped = (whole || '0').replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return fraction.length ? `${grouped}.${fraction.join('')}` : grouped;
};
const dimension = (value) => (value === null || value === undefined || String(value).trim() === '' ? '' : formatNumber(value));
const threeMonthsAgo = () => {
  const today = kstDate();
  const from = new Date(today.getFullYear(), today.getMonth() - 3, 1);
  return `${from.getFullYear()}-${String(from.getMonth() + 1).padStart(2, '0')}-01`;
};
const createDefaultFilters = () => ({
  date_from: threeMonthsAgo(), date_to: todayKST(), receiptno: '', customname: '', item_search: '', materialname: '',
  thickness: '', width: '', length: '', warehouse_search: '', only_returnable: 'Y',
});

// 폭: 1680px 화면(창 1440px)에서 반품수량 · 반품중량까지 가로 스크롤 없이 보이게 (반품중량까지 1,387px · 사유 칸은 '계획확정 PL…' 전체가 보이는 폭)
const columnsOf = (config) => [
  { key: 'select', label: '선택', width: 52 },
  { key: 'receptdate', label: config.orgDate, width: 85 },
  { key: 'customname', label: config.party, width: 90 },
  { key: 'itemname', label: '품명', width: 100 },
  { key: 'materialname', label: '강종', width: 80 },
  { key: 'thickness', label: '두께', width: 55, right: true },
  { key: 'width', label: '폭', width: 60, right: true },
  { key: 'length', label: '길이', width: 60, right: true },
  { key: 'warehouse', label: '창고', width: 80 },
  { key: 'receiptno', label: '원전표', width: 128 },
  { key: 'lineno', label: '순번', width: 42, right: true },
  { key: 'reason', label: '반품 불가 사유', width: 195 },
  { key: 'returnable_qty', label: '가능수량', width: 75, right: true },
  { key: 'returnable_weight', label: '가능중량(kg)', width: 95, right: true },
  { key: 'input_qty', label: '반품수량', width: 85 },
  { key: 'input_weight', label: '반품중량(kg)', width: 105 },
  { key: 'qty', label: `${config.orgQty}수량`, width: 80, right: true },
  { key: 'weight', label: `${config.orgQty}중량(kg)`, width: 100, right: true },
  { key: 'unitprice', label: '단가', width: 85, right: true },
  { key: 'productname', label: '제품번호', width: 160 },
];

export default function ReturnOriginalPicker({ opened, config, onClose, onApply }) {
  const isInbound = config.kind === 'inbound';
  // 열 너비: 머리글 오른쪽 끝을 끌어 늘리고 줄인다 (반품 상세 · 매출 재고 선택과 같은 방식, 창을 닫았다 열어도 유지)
  const [columnWidths, setColumnWidths] = useState({});
  const columns = columnsOf(config).map((column) => ({ ...column, width: columnWidths[column.key] ?? column.width }));
  const tableWidth = columns.reduce((sum, column) => sum + column.width, 0);
  // 끄는 동안은 그 열(<col>)과 표 최소 너비만 직접 바꾸고(표 전체를 다시 그리지 않아 부드럽다), 놓을 때 저장한다 — 매출 재고 선택과 같은 방식
  const startResize = (event, column) => {
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const startWidth = column.width;
    const table = event.currentTarget.closest('table');
    const col = table?.querySelector(`col[data-column-key="${column.key}"]`);
    let next = startWidth;
    const move = (pointerEvent) => {
      next = Math.max(36, Math.min(800, startWidth + pointerEvent.clientX - startX));
      if (col) col.style.width = `${next}px`;
      if (table) table.style.minWidth = `${tableWidth + next - startWidth}px`;
    };
    const finish = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', finish);
      window.removeEventListener('pointercancel', finish);
      setColumnWidths((current) => ({ ...current, [column.key]: next }));
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', finish);
    window.addEventListener('pointercancel', finish);
  };
  const [filterInputs, setFilterInputs] = useState(createDefaultFilters);
  const [filters, setFilters] = useState(createDefaultFilters);
  const [lines, setLines] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(PAGE_SIZE);
  const [loading, setLoading] = useState(false);
  // 고른 줄: key → 그 줄 자료 + 입력값 (쪽을 넘겨도 유지). 모두 같은 원전표.
  const [picked, setPicked] = useState({});
  const requestId = useRef(0);
  const inputRefs = useRef(new Map());

  const load = useCallback(async (nextPage, nextFilters, nextPageSize) => {
    const id = ++requestId.current;
    setLoading(true);
    try {
      const params = { page: nextPage, page_size: nextPageSize, only_returnable: nextFilters.only_returnable !== 'N' };
      Object.entries(nextFilters).forEach(([key, value]) => {
        if (key !== 'only_returnable' && String(value ?? '').trim()) params[key] = String(value).trim();
      });
      const { data } = await axios.get(`${config.api}/original-lines`, { ...authConfig(), params });
      if (id !== requestId.current) return;
      setLines(data.items || []);
      setTotal(data.total || 0);
      setPage(nextPage);
    } catch (error) {
      if (id === requestId.current) {
        setLines([]);
        setTotal(0);
        notifications.show({ title: '원전표 줄 조회 실패', message: apiErrorMessage(error, '반품할 줄을 불러오지 못했습니다.'), color: 'red' });
      }
    } finally {
      if (id === requestId.current) setLoading(false);
    }
  }, [config.api]);

  useEffect(() => {
    if (!opened) return undefined;
    const defaults = createDefaultFilters();
    setFilterInputs(defaults);
    setFilters(defaults);
    setPicked({});
    setPageSize(PAGE_SIZE);
    void load(1, defaults, PAGE_SIZE);
    return () => { requestId.current += 1; };
  }, [opened, load]);

  const runSearch = () => {
    if (filterInputs.date_from && filterInputs.date_to && filterInputs.date_from > filterInputs.date_to) {
      notifications.show({ title: '조회 기간 확인', message: '시작일은 종료일보다 늦을 수 없습니다.', color: 'orange' });
      return;
    }
    const next = Object.fromEntries(Object.entries(filterInputs).map(([key, value]) => [key, NUMBER_FILTERS.includes(key) ? cleanNumber(value) : String(value || '').trim()]));
    setFilters(next);
    void load(1, next, pageSize);
  };

  const pickedList = Object.values(picked);
  const pickedOrigin = pickedList[0]?.receiptno || '';

  const disabledReason = (line) => {
    if (line.block_reason) return line.block_reason;
    if (pickedOrigin && line.receiptno !== pickedOrigin) return `다른 원전표 (반품전표 한 장 = 원전표 하나 · 지금 ${pickedOrigin})`;
    return '';
  };

  const toggle = (line, on) => {
    const key = lineKey(line);
    setPicked((current) => {
      const next = { ...current };
      if (!on) delete next[key];
      else {
        const { qty, weight } = returnableOf(line);   // 처음엔 남은 양 전부 (필요한 만큼 줄이면 된다)
        next[key] = { ...line, input_qty: decimalText(qty), input_weight: decimalText(weight) };
      }
      return next;
    });
  };

  // 그 수량에 해당하는 최대 중량: 남은 수량 전부면 남은 중량 전부, 아니면 남은 양 비율 (소수 3자리). 이보다 큰 중량은 넣을 수 없다.
  const weightCap = (line, qty) => {
    const { qty: maxQty, weight: maxWeight } = returnableOf(line);
    if (!(qty > 0) || !(maxQty > 0)) return 0;
    return qty >= maxQty ? maxWeight : Math.min(maxWeight, roundTo(maxWeight * qty / maxQty, 3));
  };

  const updateInput = (line, field, value) => {
    const key = lineKey(line);
    const { qty: maxQty, weight: maxWeight } = returnableOf(line);
    setPicked((current) => {
      const base = current[key] || { ...line, input_qty: decimalText(maxQty), input_weight: decimalText(maxWeight) };
      const text = limitFraction(value, 3);
      const number = Number(text);
      if (field === 'input_qty') {
        // 수량을 바꾸면 중량은 남은 양 비율로 (전부면 남은 중량 전부) — 매출 재고 선택과 같은 동작
        const qty = Math.min(Number.isFinite(number) ? number : 0, maxQty);
        const weight = weightCap(line, qty);
        return { ...current, [key]: { ...base, input_qty: text && qty < number ? decimalText(qty) : text, input_weight: decimalText(weight) } };
      }
      const weight = Math.min(Number.isFinite(number) ? number : 0, weightCap(line, Number(base.input_qty)));
      return { ...current, [key]: { ...base, input_weight: text && weight < number ? decimalText(weight) : text } };
    });
  };

  const focusNext = (line, field, event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    const index = lines.findIndex((item) => lineKey(item) === lineKey(line));
    for (let next = index + 1; next < lines.length; next += 1) {
      const input = inputRefs.current.get(`${lineKey(lines[next])}:${field}`);
      if (input && !input.disabled) { input.focus(); input.select(); break; }
    }
  };
  const inputRef = (key, field) => (element) => {
    if (element) inputRefs.current.set(`${key}:${field}`, element); else inputRefs.current.delete(`${key}:${field}`);
  };

  const apply = () => {
    if (!pickedList.length) return;
    const ordered = [...pickedList].sort((a, b) => a.lineno - b.lineno);
    for (const line of ordered) {
      const qty = Number(line.input_qty);
      const weight = Number(line.input_weight);
      const { qty: maxQty, weight: maxWeight } = returnableOf(line);
      if (!(qty > 0) || !(weight > 0) || qty > maxQty + 1e-9 || weight > maxWeight + 1e-9) {
        notifications.show({ title: '반품량 확인', message: `${line.lineno}행 ${line.itemname}: 반품 수량 · 중량은 0보다 크고 가능한 양 이하여야 합니다.`, color: 'orange' });
        return;
      }
      if (weight > weightCap(line, qty) + 1e-9) {
        notifications.show({ title: '반품량 확인', message: `${line.lineno}행 ${line.itemname}: 중량은 수량 ${formatNumber(qty)}에 해당하는 ${formatNumber(weightCap(line, qty))}kg 이하로 입력해 주세요.`, color: 'orange' });
        return;
      }
    }
    const first = ordered[0];
    onApply({ receiptno: first.receiptno, receptdate: first.receptdate, customcode: first.customcode, customname: first.customname }, ordered);
  };

  const stop = (event) => event.stopPropagation();
  const setFilter = (key) => (event) => {
    const value = NUMBER_FILTERS.includes(key) ? cleanNumber(event.currentTarget.value) : event.currentTarget.value;
    setFilterInputs((current) => ({ ...current, [key]: value }));
  };
  const enter = (event) => { if (event.key === 'Enter') runSearch(); };

  return <PickerModal look="flat" opened={opened} onClose={onClose}
    title={config.loadLabel || `${config.orgTitle} 불러오기`} icon={<IconFileImport size={21} stroke={1.8} />}
    description={isInbound ? '매입 전표에서 돌려보낼 행과 수량 · 중량을 지정합니다. 매출 · 가공 · 재고이동에 쓰인 재고는 반품할 수 없습니다.'
      : '매출 전표에서 돌려받을 행과 수량 · 중량을 지정합니다. 판매한 양에서 이미 반품한 양을 뺀 만큼 반품할 수 있습니다.'}
    filters={<>
      <ErpDateInput label={`${config.orgDate} 시작`} type="date" value={filterInputs.date_from} onChange={setFilter('date_from')} />
      <ErpDateInput label={`${config.orgDate} 종료`} type="date" value={filterInputs.date_to} onChange={setFilter('date_to')} />
      <TextInput size="sm" label="품명" placeholder="품명·품목코드·제품번호" leftSection={<IconSearch size={14} />} value={filterInputs.item_search} onChange={setFilter('item_search')} onKeyDown={enter} data-autofocus />
      <TextInput size="sm" label="강종" placeholder="강종명" value={filterInputs.materialname} onChange={setFilter('materialname')} onKeyDown={enter} />
      <TextInput size="sm" label="두께" inputMode="decimal" value={filterInputs.thickness} onChange={setFilter('thickness')} onKeyDown={enter} />
      <TextInput size="sm" label="폭" inputMode="decimal" value={filterInputs.width} onChange={setFilter('width')} onKeyDown={enter} />
      <TextInput size="sm" label="길이" inputMode="decimal" value={filterInputs.length} onChange={setFilter('length')} onKeyDown={enter} />
      <TextInput size="sm" label="창고" placeholder="창고코드 또는 창고명" value={filterInputs.warehouse_search} onChange={setFilter('warehouse_search')} onKeyDown={enter} />
      <TextInput size="sm" label={config.party} placeholder="거래처코드 또는 거래처명" value={filterInputs.customname} onChange={setFilter('customname')} onKeyDown={enter} />
      <TextInput size="sm" label="원전표" placeholder="전표번호" value={filterInputs.receiptno} onChange={setFilter('receiptno')} onKeyDown={enter} />
      <Select size="sm" label="표시" data={SHOW_OPTIONS} value={filterInputs.only_returnable} allowDeselect={false}
        onChange={(value) => setFilterInputs((current) => ({ ...current, only_returnable: value || 'Y' }))} />
      <Button size="sm" color="red" leftSection={<IconSearch size={15} />} onClick={runSearch} loading={loading}>조회</Button>
      <Button size="sm" variant="default" onClick={() => setFilterInputs(createDefaultFilters())}>초기화</Button>
    </>}
    guide={<p>체크한 행의 반품 수량 · 중량을 입력한 뒤 [선택 줄 반영]을 눌러 주세요. 수량을 바꾸면 중량은 남은 양 비율대로 계산됩니다. 반품전표 한 장에는 원전표 하나의 줄만 담을 수 있습니다.</p>}
    listTitle={`반품 가능 ${config.menu} 줄`} count={total} loading={loading}
    listHint={pickedOrigin ? `${pickedOrigin} 의 줄만 더 고를 수 있습니다` : '행 또는 체크박스를 눌러 선택하고, 수량 · 중량은 표에서 바로 입력해 주세요'}
    selectedCount={pickedList.length} onClearSelection={() => setPicked({})}
    pagination={<>
      <Pagination size="sm" color="red" total={Math.max(1, Math.ceil(total / pageSize))} value={page} onChange={(next) => load(next, filters, pageSize)} siblings={1} disabled={loading || !total} />
      <Select size="xs" w={92} data={PAGE_OPTIONS} value={String(pageSize)} aria-label="페이지당 행 수"
        onChange={(value) => { if (!value) return; const next = Number(value); setPageSize(next); void load(1, filters, next); }} />
    </>}
    onApply={apply} applyLabel="선택 줄 반영" applyDisabled={!pickedList.length || loading}>
    <table className={pickerClasses.table} style={{ width: `max(100%, ${tableWidth}px)`, minWidth: tableWidth }} aria-label={`${config.orgTitle} 줄`}>
      <colgroup>{columns.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: column.width }} />)}</colgroup>
      <thead><tr>
        {columns.map((column, index) => <th key={column.key} className={index === 0 ? pickerClasses.center : column.right ? pickerClasses.right : undefined}>
          {column.label}
          {index > 0 && <span className={codeClasses.columnResizeHandle} onPointerDown={(event) => startResize(event, column)} role="separator" aria-label={`${column.label} 열 너비 조절`} />}
        </th>)}
      </tr></thead>
      <tbody>
        {lines.map((line) => {
          const key = lineKey(line);
          const chosen = picked[key];
          const reason = disabledReason(line);
          const blocked = Boolean(line.block_reason);
          const rowClass = chosen ? pickerClasses.selectedRow : reason ? pickerClasses.disabledRow : '';
          const shown = chosen || { input_qty: '', input_weight: '' };
          return <tr key={key} className={rowClass} title={reason || undefined} onClick={() => { if (!reason && !loading) toggle(line, !chosen); }}>
            <td className={pickerClasses.center}><input className={pickerClasses.checkbox} type="checkbox" checked={Boolean(chosen)} disabled={Boolean(reason) || loading}
              onClick={stop} onChange={(event) => toggle(line, event.currentTarget.checked)} aria-label={`${line.receiptno} ${line.lineno}행 선택`} /></td>
            <td>{String(line.receptdate || '').slice(0, 10)}</td>
            <td title={line.customname || ''}>{line.customname}</td>
            <td title={line.itemname || ''}>{line.itemname}</td>
            <td title={line.materialname || ''}>{line.materialname || ''}</td>
            <td className={pickerClasses.right}>{dimension(line.thickness)}</td>
            <td className={pickerClasses.right}>{dimension(line.width)}</td>
            <td className={pickerClasses.right}>{dimension(line.length)}</td>
            <td title={line.warehousecodename || ''}>{line.warehousecodename || line.warehousecode}</td>
            <td title={line.receiptno}>{line.receiptno}</td>
            <td className={pickerClasses.right}>{line.lineno}</td>
            <td title={reason || ''} style={blocked ? { color: 'var(--mantine-color-red-7)' } : undefined}>
              {line.block_reason || (reason ? '다른 원전표' : '')}</td>
            <td className={pickerClasses.right}>{blocked ? '' : formatNumber(line.returnable_qty)}</td>
            <td className={pickerClasses.right}>{blocked ? '' : formatNumber(line.returnable_weight)}</td>
            <td onClick={stop}><input ref={inputRef(key, 'input_qty')} className={pickerClasses.cellInput} type="text" inputMode="decimal" value={groupedText(shown.input_qty)}
              disabled={Boolean(reason)} onChange={(event) => updateInput(line, 'input_qty', event.currentTarget.value)} onKeyDown={(event) => focusNext(line, 'input_qty', event)}
              onFocus={() => { if (!chosen && !reason) toggle(line, true); }} aria-label={`${line.receiptno} ${line.lineno}행 반품수량`} /></td>
            <td onClick={stop}><input ref={inputRef(key, 'input_weight')} className={pickerClasses.cellInput} type="text" inputMode="decimal" value={groupedText(shown.input_weight)}
              disabled={Boolean(reason)} onChange={(event) => updateInput(line, 'input_weight', event.currentTarget.value)} onKeyDown={(event) => focusNext(line, 'input_weight', event)}
              onFocus={() => { if (!chosen && !reason) toggle(line, true); }} aria-label={`${line.receiptno} ${line.lineno}행 반품중량`} /></td>
            <td className={pickerClasses.right}>{formatNumber(line.qty)}</td>
            <td className={pickerClasses.right}>{formatNumber(line.weight)}</td>
            <td className={pickerClasses.right}>{formatAmount(line.unitprice)}</td>
            <td title={line.productname || ''}>{line.productname || ''}</td>
          </tr>;
        })}
        {!lines.length && <tr><td colSpan={columns.length} className={pickerClasses.emptyCell}>
          <PickerEmpty title={loading ? '조회하고 있습니다' : '반품할 수 있는 줄이 없습니다'} description={loading ? '' : '기간이나 조건을 바꾸거나, 표시를 [전체]로 바꿔 불가 사유를 확인해 보세요.'} />
        </td></tr>}
      </tbody>
    </table>
  </PickerModal>;
}
