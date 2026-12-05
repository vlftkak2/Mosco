import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { LinkedOrderBadge, linkedReason } from '../../components/common/LinkedOrderNotice';
import ErpDateInput from '../../components/common/ErpDateInput';
import { Button, Pagination, Select, TextInput } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconPackageExport, IconSearch } from '@tabler/icons-react';
import PickerModal, { PickerEmpty, pickerClasses } from '../../components/common/PickerModal';
import { apiErrorMessage } from '../../utils/apiError';
import { kstDate } from '../../utils/dateFormat';

const PAGE_SIZE = 50;
const PAGE_OPTIONS = [{ value: '25', label: '25개씩' }, { value: '50', label: '50개씩' }, { value: '100', label: '100개씩' }];
const STOCK_COLUMNS = [
  { key: 'select', label: '', width: 52, minWidth: 52 },
  { key: 'sourcetype', label: '구분', width: 120, minWidth: 60 },
  { key: 'receiptdate', label: '입고일자', width: 100, minWidth: 90 },
  { key: 'customname', label: '매입처', width: 120, minWidth: 90 },
  { key: 'itemname', label: '품명', width: 120, minWidth: 90 },
  { key: 'materialname', label: '강종', width: 100, minWidth: 80 },
  { key: 'thickness', label: '두께', width: 75, minWidth: 60 },
  { key: 'width', label: '폭', width: 75, minWidth: 60 },
  { key: 'length', label: '길이', width: 75, minWidth: 60 },
  { key: 'warehouse', label: '창고', width: 115, minWidth: 90 },
  { key: 'sourceno', label: '원천전표', width: 135, minWidth: 100 },
  { key: 'sourceline', label: '순번', width: 56, minWidth: 48 },
  { key: 'reserved', label: '예약', width: 190, minWidth: 110 },
  { key: 'currentqty', label: '현재고수량', group: '현재고', sub: '수량', width: 90, minWidth: 70 },
  { key: 'currentweight', label: '현재고중량(kg)', group: '현재고', sub: '중량(kg)', width: 110, minWidth: 90 },
  { key: 'unitprice', label: '매출단가', width: 130, minWidth: 100 },
  { key: 'qty', label: '매출수량', group: '매출할 양', sub: '수량', width: 90, minWidth: 70 },
  { key: 'weight', label: '매출중량(kg)', group: '매출할 양', sub: '중량(kg)', width: 110, minWidth: 90 },
  { key: 'productname', label: '제품번호', width: 260, minWidth: 150 },
];
const RIGHT_COLUMNS = new Set(['thickness', 'width', 'length', 'sourceline', 'currentqty', 'currentweight']);
const initialColumnWidths = () => Object.fromEntries(STOCK_COLUMNS.map(({ key, width }) => [key, width]));
const createDefaultFilters = () => {
  const today = kstDate();
  const formatDate = (date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
  return {
    date_from: formatDate(new Date(today.getFullYear(), today.getMonth(), 1)),
    date_to: formatDate(today),
    item_search: '',
    materialname: '',
    thickness: '',
    width: '',
    length: '',
    warehouse_search: '',
    customname: '',
    sourcetype: '',
  };
};
const NUMBER_FILTERS = ['thickness', 'width', 'length'];
const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const sourceKey = (stock) => [stock.sourcetype || stock.stocksourcetype, stock.sourceno || stock.stocksourceno, stock.sourceline ?? stock.stocksourceline].join('\u001f');
const num = (value) => Number(value) || 0;
const numberText = (value) => num(value).toLocaleString(undefined, { maximumFractionDigits: 2 });
const cleanDraftNumber = (value) => String(value ?? '').replace(/,/g, '').replace(/[^\d.]/g, '').replace(/(\..*)\./g, '$1');
// The API accepts qty/weight with 3 decimals and unit prices with 2, so extra digits are not typed in.
const limitFraction = (value, digits) => {
  const [whole, fraction] = cleanDraftNumber(value).split('.');
  return fraction === undefined ? whole : `${whole}.${fraction.slice(0, digits)}`;
};
const draftNumberText = (value, maximumFractionDigits = Infinity) => {
  const raw = cleanDraftNumber(value);
  if (!raw) return '';
  if (Number.isFinite(maximumFractionDigits) && !raw.endsWith('.')) {
    const number = Number(raw);
    return Number.isFinite(number)
      ? number.toLocaleString(undefined, { maximumFractionDigits })
      : '';
  }
  const [integer, ...decimal] = raw.split('.');
  const grouped = (integer || '0').replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return decimal.length ? `${grouped}.${decimal.join('')}` : grouped;
};
const dimensionValue = (value) => value === null || value === undefined || String(value).trim() === '' ? '' : numberText(value);
const sourceName = (value) => ({ OPENING: '기초', INBOUND: '입고', PROCESS: '가공', TRANSFER: '이동' })[value] || value;

// initialFilters: 매출등록 헤더에서 넘어오는 기본 조회조건 (기준일 종료 = 매출일자, 창고 = 헤더 창고)
export default function OutboundStockPickerModal({ opened, receiptno = '', existingRows = [], initialFilters = null, onClose, onApply }) {
  const initialFiltersRef = useRef(initialFilters);
  initialFiltersRef.current = initialFilters;
  const openingFilters = () => ({ ...createDefaultFilters(), ...(initialFiltersRef.current || {}) });
  const [filterInputs, setFilterInputs] = useState(createDefaultFilters);
  const [filters, setFilters] = useState(createDefaultFilters);
  const [stocks, setStocks] = useState([]);
  const [selected, setSelected] = useState({});
  const [drafts, setDrafts] = useState({});
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [pageSize, setPageSize] = useState(PAGE_SIZE);
  const [loading, setLoading] = useState(false);
  const [columnWidths, setColumnWidths] = useState(initialColumnWidths);
  const requestId = useRef(0);
  const draftInputRefs = useRef(new Map());
  const existingKeys = useMemo(() => new Set(existingRows.map(sourceKey)), [existingRows]);
  const tableWidth = STOCK_COLUMNS.reduce((sum, column) => sum + (columnWidths[column.key] ?? column.width), 0);

  const resizeColumn = useCallback((event, column) => {
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const startWidth = columnWidths[column.key] ?? column.width;
    const table = event.currentTarget.closest('table');
    const col = [...(table?.querySelectorAll('col[data-column-key]') || [])].find((element) => element.dataset.columnKey === column.key);
    let nextWidth = startWidth;
    const move = (pointerEvent) => {
      nextWidth = Math.max(column.minWidth, Math.min(1000, startWidth + pointerEvent.clientX - startX));
      if (col) col.style.width = `${nextWidth}px`;
      if (table) table.style.minWidth = `${tableWidth + nextWidth - startWidth}px`;
    };
    const finish = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', finish);
      window.removeEventListener('pointercancel', finish);
      setColumnWidths((current) => ({ ...current, [column.key]: nextWidth }));
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', finish);
    window.addEventListener('pointercancel', finish);
  }, [columnWidths, tableWidth]);

  const load = useCallback(async (nextPage, nextFilters, nextPageSize) => {
    const id = ++requestId.current;
    setLoading(true);
    try {
      const { data } = await axios.get('/api/outbound-register/available-stock', {
        ...authConfig(),
        params: {
          page: nextPage, page_size: nextPageSize,
          ...Object.fromEntries(Object.entries(nextFilters).filter(([, value]) => value)),
          receiptno: receiptno || undefined,
        },
      });
      if (id !== requestId.current) return;
      setStocks(data.items || []);
      setTotal(data.total || 0);
      setPage(nextPage);
    } catch (error) {
      if (id === requestId.current) {
        const message = apiErrorMessage(error, '매출 가능한 현재고를 조회하지 못했습니다.');
        setStocks([]);
        setTotal(0);
        notifications.show({ title: '현재고 조회 실패', message, color: 'red' });
      }
    } finally {
      if (id === requestId.current) setLoading(false);
    }
  }, [receiptno]);

  useEffect(() => {
    if (!opened) return undefined;
    const defaults = openingFilters();
    setFilterInputs(defaults);
    setFilters(defaults);
    setSelected({});
    setDrafts({});
    setPage(1);
    setPageSize(PAGE_SIZE);
    void load(1, defaults, PAGE_SIZE);
    return () => { requestId.current += 1; };
  }, [opened, load]);

  const runSearch = () => {
    if (filterInputs.date_from && filterInputs.date_to && filterInputs.date_from > filterInputs.date_to) {
      notifications.show({ title: '조회 기간 확인', message: '시작일은 종료일보다 늦을 수 없습니다.', color: 'orange' });
      return;
    }
    const nextFilters = Object.fromEntries(Object.entries(filterInputs).map(([key, value]) => [key, NUMBER_FILTERS.includes(key) ? cleanDraftNumber(value) : String(value || '').trim()]));
    setFilters(nextFilters);
    setPage(1);
    void load(1, nextFilters, pageSize);
  };

  const remaining = (stock) => {
    return {
      qty: Math.max(0, num(stock.available_qty)),
      weight: Math.max(0, num(stock.available_weight)),
    };
  };

  // 그 수량에 해당하는 최대 중량: 잔량 전부면 남은 중량 전부, 아니면 잔량 비율 (소수 3자리). 이보다 큰 중량은 넣을 수 없다.
  // (실측 차이는 반영 후 매출 상세의 조정(kg)에 넣는다)
  const weightCap = (stock, qty) => {
    const limit = remaining(stock);
    if (!(qty > 0) || !(limit.qty > 0)) return 0;
    if (qty >= limit.qty) return limit.weight;
    return Math.min(limit.weight, Math.round(limit.weight * qty / limit.qty * 1000) / 1000);
  };

  const updateDraft = (stock, field, value) => {
    const key = sourceKey(stock);
    const limit = remaining(stock);
    const nextValue = Math.max(0, num(limitFraction(value, 3)));
    setDrafts((current) => {
      const previous = current[key] || {
        qty: String(Math.min(1, limit.qty)),
        weight: String(weightCap(stock, Math.min(1, limit.qty))),
        unitprice: '',
      };
      if (field === 'qty') {
        const qty = Math.min(nextValue, limit.qty);
        return { ...current, [key]: { ...previous, qty: String(qty), weight: String(weightCap(stock, qty)) } };
      }
      return { ...current, [key]: { ...previous, weight: String(Math.min(nextValue, weightCap(stock, num(previous.qty)))) } };
    });
  };

  const updateUnitPriceDraft = (stock, value) => {
    const key = sourceKey(stock);
    setDrafts((current) => ({
      ...current,
      [key]: { ...(current[key] || getDraft(stock)), unitprice: limitFraction(value, 2) },
    }));
  };

  const getDraft = (stock) => {
    const key = sourceKey(stock);
    if (drafts[key]) return drafts[key];
    const limit = remaining(stock);
    const qty = Math.min(1, limit.qty);
    return { qty: String(qty), weight: String(weightCap(stock, qty)), unitprice: '' };
  };

  const toggle = (stock, checked) => {
    const key = sourceKey(stock);
    setSelected((current) => ({ ...current, [key]: checked }));
    if (checked && !drafts[key]) setDrafts((current) => ({ ...current, [key]: getDraft(stock) }));
  };

  const focusNextDraftInput = (stock, field, event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    const currentIndex = stocks.findIndex((item) => sourceKey(item) === sourceKey(stock));
    for (let index = currentIndex + 1; index < stocks.length; index += 1) {
      const next = stocks[index];
      if (existingKeys.has(sourceKey(next))) continue;
      const input = draftInputRefs.current.get(`${sourceKey(next)}:${field}`);
      if (input && !input.disabled) {
        input.focus();
        input.select();
        break;
      }
    }
  };

  const selectedCount = Object.values(selected).filter(Boolean).length;
  const apply = () => {
    const chosen = stocks.filter((stock) => selected[sourceKey(stock)]);
    const result = [];
    for (const stock of chosen) {
      const key = sourceKey(stock);
      const draft = drafts[key] || getDraft(stock);
      // The DB/API keep qty and weight at 3 decimals; proportional weights (e.g. 1000 / 3)
      // would otherwise carry long fractions and be rejected on save.
      const qty = Number(num(draft.qty).toFixed(3));
      const weight = Number(num(draft.weight).toFixed(3));
      const unitpriceText = String(draft.unitprice ?? '').trim();
      const unitprice = Number(unitpriceText);
      const limit = remaining(stock);
      if (qty <= 0 || weight <= 0 || qty > limit.qty || weight > limit.weight) {
        notifications.show({ title: '매출량 확인', message: `${stock.itemname}: 매출 수량 또는 중량이 잔량을 초과했습니다.`, color: 'orange' });
        return;
      }
      if (weight > weightCap(stock, qty) + 1e-9) {
        notifications.show({ title: '매출량 확인', message: `${stock.itemname}: 중량은 수량 ${qty}에 해당하는 ${weightCap(stock, qty)}kg 이하로 입력해 주세요.`, color: 'orange' });
        return;
      }
      if (!unitpriceText || !Number.isFinite(unitprice) || unitprice < 0) {
        notifications.show({ title: '매출단가 확인', message: `${stock.itemname}: 매출단가를 입력해 주세요.`, color: 'orange' });
        return;
      }
      result.push({ ...stock, qty: String(qty), weight: String(weight), unitprice: String(unitprice) });
    }
    if (!result.length) return;
    onApply(result);
  };

  const stockDisabledReason = (stock, alreadyAdded, available) => {
    // 선택 창 사유는 짧게 (회색 행에 마우스를 올리면 보인다)
    if (alreadyAdded) return '이미 담은 재고';
    if (stock.linked_orders) return linkedReason(stock.linked_orders);
    // 승인 대기 중인 요청에 예약된 재고(LOT)는 남은 양이 있어도 고를 수 없다 (서버도 같은 규칙으로 막는다)
    if (Number(stock.reserved_weight || 0) > 0 || Number(stock.reserved_qty || 0) > 0) return `승인대기 ${String(stock.reserved_requests || '').split(' · ')[0]}`.trim();
    if (available.qty <= 0 || available.weight <= 0) return '잔량 없음';
    return '';
  };
  const draftInputRef = (key, field) => (element) => {
    const inputKey = `${key}:${field}`;
    if (element) draftInputRefs.current.set(inputKey, element); else draftInputRefs.current.delete(inputKey);
  };
  const stopRowToggle = (event) => event.stopPropagation();

  return <PickerModal look="flat" opened={opened} onClose={onClose}
    title="매출 재고 선택" description="기초·입고·가공 원천 재고에서 매출할 행과 수량·중량·단가를 지정합니다." icon={<IconPackageExport size={22} stroke={1.7} />}
    filters={<>
      <ErpDateInput label="기준일 시작" type="date" value={filterInputs.date_from} onChange={(event) => { const { value: nextValue } = event.currentTarget; setFilterInputs((current) => ({ ...current, date_from: nextValue })); }} />
      <ErpDateInput label="기준일 종료" type="date" value={filterInputs.date_to} onChange={(event) => { const { value: nextValue } = event.currentTarget; setFilterInputs((current) => ({ ...current, date_to: nextValue })); }} />
      <TextInput size="sm" label="품명" placeholder="품명·품목코드·제품번호" leftSection={<IconSearch size={14} />} value={filterInputs.item_search} onChange={(event) => { const { value: nextValue } = event.currentTarget; setFilterInputs((current) => ({ ...current, item_search: nextValue })); }} onKeyDown={(event) => event.key === 'Enter' && runSearch()} />
      <TextInput size="sm" label="강종" placeholder="강종명" value={filterInputs.materialname} onChange={(event) => { const { value: nextValue } = event.currentTarget; setFilterInputs((current) => ({ ...current, materialname: nextValue })); }} onKeyDown={(event) => event.key === 'Enter' && runSearch()} />
      <TextInput size="sm" label="두께" inputMode="decimal" value={filterInputs.thickness} onChange={(event) => { const nextValue = cleanDraftNumber(event.currentTarget.value); setFilterInputs((current) => ({ ...current, thickness: nextValue })); }} onKeyDown={(event) => event.key === 'Enter' && runSearch()} />
      <TextInput size="sm" label="폭" inputMode="decimal" value={filterInputs.width} onChange={(event) => { const nextValue = cleanDraftNumber(event.currentTarget.value); setFilterInputs((current) => ({ ...current, width: nextValue })); }} onKeyDown={(event) => event.key === 'Enter' && runSearch()} />
      <TextInput size="sm" label="길이" inputMode="decimal" value={filterInputs.length} onChange={(event) => { const nextValue = cleanDraftNumber(event.currentTarget.value); setFilterInputs((current) => ({ ...current, length: nextValue })); }} onKeyDown={(event) => event.key === 'Enter' && runSearch()} />
      <TextInput size="sm" label="창고" placeholder="창고코드 또는 창고명" value={filterInputs.warehouse_search} onChange={(event) => { const { value: nextValue } = event.currentTarget; setFilterInputs((current) => ({ ...current, warehouse_search: nextValue })); }} onKeyDown={(event) => event.key === 'Enter' && runSearch()} />
      <TextInput size="sm" label="매입처" placeholder="원천 거래처명" value={filterInputs.customname} onChange={(event) => { const { value: nextValue } = event.currentTarget; setFilterInputs((current) => ({ ...current, customname: nextValue })); }} onKeyDown={(event) => event.key === 'Enter' && runSearch()} />
      <Select size="sm" label="재고구분" data={[{ value: '', label: '전체' }, { value: 'OPENING', label: '기초' }, { value: 'INBOUND', label: '입고' }, { value: 'PROCESS', label: '가공' }, { value: 'TRANSFER', label: '이동' }]} value={filterInputs.sourcetype} onChange={(value) => setFilterInputs((current) => ({ ...current, sourcetype: value || '' }))} />
      <Button size="sm" color="red" leftSection={<IconSearch size={15} />} onClick={runSearch} loading={loading}>조회</Button>
      <Button size="sm" variant="default" onClick={() => setFilterInputs(openingFilters())}>초기화</Button>
    </>}
    guide={<p>체크한 행의 매출단가·수량·중량을 입력한 뒤 [선택 재고 반영]을 눌러 주세요. 수량을 바꾸면 중량은 잔량 비율대로 계산됩니다. 중량 증감은 반영 후 매출 상세의 조정(kg)에 입력합니다.</p>}
    listTitle="매출 가능 재고" count={total} loading={loading} listHint="행 또는 체크박스를 눌러 선택하고, 단가·수량·중량은 표에서 바로 입력해 주세요"
    selectedCount={selectedCount} onClearSelection={() => setSelected({})}
    pagination={<>
      <Pagination size="sm" color="red" total={Math.max(1, Math.ceil(total / pageSize))} value={page} onChange={(next) => load(next, filters, pageSize)} siblings={1} disabled={loading || !total} />
      <Select size="xs" w={92} data={PAGE_OPTIONS} value={String(pageSize)} aria-label="페이지당 행 수" onChange={(value) => { if (!value) return; const next = Number(value); setPageSize(next); void load(1, filters, next); }} />
    </>}
    onApply={apply} applyLabel="선택 재고 반영" applyDisabled={!selectedCount || loading}>
    <table className={pickerClasses.table} style={{ width: `max(100%, ${tableWidth}px)`, minWidth: tableWidth }} aria-label="매출 가능 재고">
      <colgroup>{STOCK_COLUMNS.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: columnWidths[column.key] ?? column.width }} />)}</colgroup>
      {/* 두 줄 머리: 현재고 · 매출할 양은 묶음 제목 아래 수량 · 중량 (매입 · 매출반품 상세와 같은 모양) */}
      <thead><tr className={pickerClasses.groupHead}>
        {STOCK_COLUMNS.map((column, index) => {
          if (column.group) {
            if (STOCK_COLUMNS[index - 1]?.group === column.group) return null;
            return <th key={`group-${column.key}`} colSpan={STOCK_COLUMNS.filter((other) => other.group === column.group).length} className={pickerClasses.groupCell}>{column.group}</th>;
          }
          return <th key={column.key} rowSpan={2} className={`${index ? pickerClasses.resizableHead : pickerClasses.center} ${RIGHT_COLUMNS.has(column.key) ? pickerClasses.right : ''}`}>
            {index ? column.label : '선택'}{index > 0 && <span className={pickerClasses.resizeHandle} onPointerDown={(event) => resizeColumn(event, column)} role="separator" aria-label={`${column.label} 열 너비 조절`} />}
          </th>;
        })}
      </tr><tr className={pickerClasses.subHead}>
        {STOCK_COLUMNS.filter((column) => column.group).map((column) => <th key={column.key} className={`${pickerClasses.resizableHead} ${pickerClasses.right}`}>
          {column.sub}<span className={pickerClasses.resizeHandle} onPointerDown={(event) => resizeColumn(event, column)} role="separator" aria-label={`${column.label} 열 너비 조절`} />
        </th>)}
      </tr></thead>
      <tbody>
        {stocks.map((stock) => {
          const key = sourceKey(stock);
          const available = remaining(stock);
          const draft = getDraft(stock);
          const alreadyAdded = existingKeys.has(key);
          const picked = Boolean(selected[key]);
          const reason = stockDisabledReason(stock, alreadyAdded, available);
          const rowClass = picked ? pickerClasses.selectedRow : reason ? pickerClasses.disabledRow : '';
          return <tr key={key} className={rowClass} title={reason || undefined} onClick={() => { if (!reason && !loading) toggle(stock, !picked); }}>
            <td className={pickerClasses.center}><input className={pickerClasses.checkbox} type="checkbox" checked={picked} disabled={Boolean(reason) || loading} onClick={stopRowToggle} onChange={(event) => toggle(stock, event.currentTarget.checked)} aria-label={`${stock.itemname} 재고 선택`} /></td>
            <td>{sourceName(stock.stockkind || stock.sourcetype)}<LinkedOrderBadge orders={stock.linked_orders} /></td>
            <td>{String(stock.receiptdate || '').slice(0, 10)}</td>
            <td title={stock.customname || ''}>{stock.customname || '자체재고'}</td>
            <td title={stock.itemname || ''}>{stock.itemname}</td>
            <td title={stock.materialname || ''}>{stock.materialname || ''}</td>
            <td className={pickerClasses.right}>{dimensionValue(stock.thickness)}</td>
            <td className={pickerClasses.right}>{dimensionValue(stock.width)}</td>
            <td className={pickerClasses.right}>{dimensionValue(stock.length)}</td>
            <td>{stock.warehousecodename || stock.warehousecode}</td>
            <td title={stock.sourceno || ''}>{stock.sourceno}</td>
            <td className={pickerClasses.right}>{stock.sourceline}</td>
            {/* 승인요청에 예약된 중량 · 요청번호 · 요청자 (승인 통제를 쓰는 고객사만) */}
            <td title={stock.reserved_requests || ''} style={Number(stock.reserved_weight || 0) > 0 ? { color: 'var(--dk-tx-a36a00, #a36a00)', fontWeight: 700 } : undefined}>
              {Number(stock.reserved_weight || 0) > 0 ? `${numberText(stock.reserved_weight)}kg · ${stock.reserved_requests || ''}` : ''}
            </td>
            <td className={pickerClasses.right}>{numberText(stock.current_qty)}</td>
            <td className={pickerClasses.right}>{numberText(stock.current_weight)}</td>
            <td onClick={stopRowToggle}><input ref={draftInputRef(key, 'unitprice')} className={pickerClasses.cellInput} type="text" inputMode="decimal" value={draftNumberText(draft.unitprice)} disabled={alreadyAdded || Boolean(reason)} onChange={(event) => updateUnitPriceDraft(stock, event.currentTarget.value)} onKeyDown={(event) => focusNextDraftInput(stock, 'unitprice', event)} aria-label={`${stock.itemname} 매출단가`} /></td>
            <td onClick={stopRowToggle}><input ref={draftInputRef(key, 'qty')} className={pickerClasses.cellInput} type="text" inputMode="decimal" value={draftNumberText(draft.qty)} disabled={alreadyAdded || Boolean(reason)} onChange={(event) => updateDraft(stock, 'qty', event.currentTarget.value)} onKeyDown={(event) => focusNextDraftInput(stock, 'qty', event)} aria-label={`${stock.itemname} 매출수량`} /></td>
            <td onClick={stopRowToggle}><input ref={draftInputRef(key, 'weight')} className={pickerClasses.cellInput} type="text" inputMode="decimal" value={draftNumberText(draft.weight, 3)} disabled={alreadyAdded || Boolean(reason)} onChange={(event) => updateDraft(stock, 'weight', event.currentTarget.value)} onKeyDown={(event) => focusNextDraftInput(stock, 'weight', event)} aria-label={`${stock.itemname} 매출중량`} /></td>
            <td title={stock.productname || ''}>{stock.productname || ''}</td>
          </tr>;
        })}
        {!stocks.length && <tr><td colSpan={STOCK_COLUMNS.length} className={pickerClasses.emptyCell}>
          <PickerEmpty title={loading ? '현재고를 조회하고 있습니다' : '매출 가능한 재고가 없습니다'} description={loading ? '' : '조회 기간이나 검색 조건을 바꿔 다시 조회해 주세요.'} />
        </td></tr>}
      </tbody>
    </table>
  </PickerModal>;
}
