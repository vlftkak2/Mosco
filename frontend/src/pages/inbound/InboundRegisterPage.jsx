import { isApprovalPending, notifyApprovalPending } from '../../utils/approval';
import { createContext, memo, useCallback, useContext, useDeferredValue, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import usePageReactivated, { usePageActivation } from '../../components/common/usePageReactivated';
import { BlockingDocList } from '../../components/common/DeleteLockBadge';
import ErpDateInput from '../../components/common/ErpDateInput';
import { SelectPickerModal } from '../../components/common/PickerModal';
import { ActionIcon, Badge, Box, Button, Group, Loader, Pagination, Paper, Popover, Select, Stack, Table, Text, TextInput } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconCopy, IconDeviceFloppy, IconFileSpreadsheet, IconPlus, IconBox, IconBuildingStore, IconFilter, IconListDetails, IconSearch, IconTrash, IconX, IconPrinter } from '@tabler/icons-react';
import { TableVirtuoso } from 'react-virtuoso';
import { loadXLSXOrNotify } from '../../utils/excelSafe';
import { applyExcelHeaderStyle } from '../../utils/excelHeaderStyle';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import codeClasses from '../../styles/pages/CodeMasterPage.module.css';
import classes from '../../styles/pages/InboundRegister.module.css';
import itemMasterClasses from '../../styles/pages/ItemMaster.module.css';
import outboundClasses from '../../styles/pages/OutboundRegister.module.css';
import { makeExpense, handleExpenseGridKeyDown, ExpenseCostAutocompleteCell, ExpenseCustomerAutocompleteCell, ExpenseDescriptionCell, DetailSubtotalRow, DetailSubtotalFoot, DetailSubtotalTable, detailSubtotalValues, expenseSubtotalColumns, expenseSubtotalValues } from '../outbound/OutboundRegisterPage';

const INBOUND_EXPENSE_SUBTOTAL_COLUMNS = expenseSubtotalColumns(false);
import { PageRibbonContext } from '../../components/layout/MainLayout';
import ConfirmDeleteModal from '../../components/common/ConfirmDeleteModal';
import { cachedDateFormat, kstDate } from '../../utils/dateFormat';
import { useUnsavedChanges } from '../../utils/dirtyRegistry';
import { apiErrorMessage } from '../../utils/apiError';
import { useRequestKey } from '../../utils/requestKey';
import { fetchAllPages, loadMaster, peekMaster } from '../../utils/masterCache';

const INBOUND_CODE_GROUPS = ['PRICE_UNIT', 'QTY', 'WAREHOUSE', 'MATERIAL', 'SURFACE', 'OTHER_COST'];
// 지난번에 받은 코드 목록 (없으면 빈 목록) — 화면 첫 그림부터 단위·창고 선택지가 보이게
// 캐시에는 사용중지 코드까지 담는다: 선택지는 사용 중인 것만, 사용중지 코드는 저장된 행의 이름 표시에만 쓴다
const activeCodeOptions = (all) => (all || []).filter((option) => option.use !== false);
const inactiveCodeNames = (all) => new Map((all || []).filter((option) => option.use === false).map((option) => [option.code, option.name]));
const buildInboundUnitOptions = ([price, quantity, warehouse, material, surface]) => ({
  price: activeCodeOptions(price), quantity: activeCodeOptions(quantity), warehouse: activeCodeOptions(warehouse),
  material: activeCodeOptions(material), surface: activeCodeOptions(surface),
  inactiveNames: { unit: inactiveCodeNames(price), qtyunit: inactiveCodeNames(quantity) },
});
const cachedInboundUnitOptions = () => buildInboundUnitOptions(INBOUND_CODE_GROUPS.slice(0, 5).map((groupcode) => peekMaster(`code-all:${groupcode}`) || []));
// 사용중지된 단가기준 · 수량단위 코드의 표시 이름 ("이름 (사용중지)") · 모르는 값이면 빈 문자열
const inactiveUnitLabel = (field, value, unitOptions) => {
  const code = String(value ?? '').trim();
  const name = code ? unitOptions.inactiveNames?.[field]?.get(code) : undefined;
  return name === undefined ? '' : `${name || code} (사용중지)`;
};

const PAGE_SIZE_OPTIONS = [
  { value: '15', label: '15개씩' },
  { value: '50', label: '50개씩' },
  { value: '100', label: '100개씩' },
  { value: '200', label: '200개씩' },
];
const createDefaultReceiptFilters = () => {
  const today = kstDate();
  const year = today.getFullYear();
  const month = today.getMonth();
  const pad = (value) => String(value).padStart(2, '0');
  return {
    receiptno: '',
    customer: '',
    customcode: '',
    customname: '',
    warehouse: '',
    date_from: `${year}-${pad(month + 1)}-01`,
    date_to: `${year}-${pad(month + 1)}-${pad(new Date(year, month + 1, 0).getDate())}`,
  };
};
const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const localDate = () => {
  const date = kstDate();
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
};
const isValidDateInput = (value) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value || '').trim());
  if (!match) return false;
  const [, yearText, monthText, dayText] = match;
  const year = Number(yearText);
  const month = Number(monthText);
  const day = Number(dayText);
  if (year < 1 || month < 1 || month > 12 || day < 1) return false;
  const date = new Date(0);
  date.setUTCHours(0, 0, 0, 0);
  date.setUTCFullYear(year, month - 1, day);
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
};
const RECEIPT_HEADER_PICKER_ID = '__receipt_header__';
const EMPTY_HEADER = { receiptno: '', receptdate: localDate(), customcode: '', customname: '', warehousecode: '', warehousecodename: '', manager: '', description: '' };

// 매입 기타비용 공급가·부가세 칸: 입력하는 즉시 반영 → 공급가를 치는 동안 부가세(10%)·합계금액이 바로 계산된다.
// (매출등록과 같이 쓰는 ExpenseNumericCell 은 칸을 벗어날 때 반영하므로 매입에서만 이 칸을 쓴다)
const InboundExpenseAmountCell = memo(function InboundExpenseAmountCell({ expenseId, field, value, disabled, onCommit }) {
  const [editing, setEditing] = useState(false);
  return <input className={`${codeClasses.cellInput} ${classes.amountInput}`} aria-label={field === 'supplyamt' ? '공급가' : '부가세'}
    inputMode="decimal" disabled={disabled}
    value={formatNumericInput(editing ? value : amountText(value))}
    onFocus={() => setEditing(true)} onBlur={() => setEditing(false)}
    onChange={(event) => onCommit(expenseId, field, cleanAmountInput(event.currentTarget.value))} />;
});

const InboundExpenseRow = memo(function InboundExpenseRow({
  expense, index, selected, disabled, options, inputRef,
  onToggle, onChange, onOpenCustomerPicker, onSetCostPicker,
}) {
  const supply = Number(cleanNumericInput(expense.supplyamt)) || 0;
  const vat = Number(cleanNumericInput(expense.vat)) || 0;
  const saved = disabled && !expense.is_new;  // 저장된 행(수정 불가)은 입고상세처럼 회색
  const handleCostSelect = useCallback((option) => onChange(expense.id, 'costcode', option?.code || ''), [expense.id, onChange]);
  const handleCustomerSelect = useCallback((id, customer) => onChange(expense.id, 'customcode', customer.customercode || ''), [expense.id, onChange]);
  const handleCustomerPicker = useCallback((id) => onOpenCustomerPicker(`expense::${expense.id}`), [expense.id, onOpenCustomerPicker]);
  const handleToggle = useCallback((event) => onToggle(expense.id, event.nativeEvent.shiftKey), [expense.id, onToggle]);
  const handleCostPicker = useCallback(() => onSetCostPicker(expense.id), [expense.id, onSetCostPicker]);

  return (
    <Table.Tr className={[expense.is_new && outboundClasses.newRow, selected && outboundClasses.selectedRow].filter(Boolean).join(' ')}>
      <Table.Td className={`${codeClasses.checkCol} ${saved ? classes.savedCell : ''}`} ta="center"><input type="checkbox" aria-label={`기타비용 ${index + 1}행 선택`} checked={selected} disabled={disabled} onChange={handleToggle} /></Table.Td>
      <Table.Td className={`${codeClasses.rowNumber} ${saved ? classes.savedCell : ''}`} ta="center">{index + 1}</Table.Td>
      <Table.Td><ExpenseCostAutocompleteCell row={expense} options={options} disabled={disabled} inputRef={inputRef}
        onDoubleClick={handleCostPicker} onSelect={handleCostSelect} /></Table.Td>
      <Table.Td><InboundExpenseAmountCell expenseId={expense.id} field="supplyamt" value={expense.supplyamt} disabled={disabled} onCommit={onChange} /></Table.Td>
      <Table.Td><InboundExpenseAmountCell expenseId={expense.id} field="vat" value={expense.vat} disabled={disabled} onCommit={onChange} /></Table.Td>
      <Table.Td><input className={`${codeClasses.cellInput} ${classes.amountInput}`} aria-label="합계금액" value={formatNumericInput(amountText(supply + vat))} readOnly data-expense-skip /></Table.Td>
      <Table.Td><ExpenseCustomerAutocompleteCell expenseId={expense.id} value={expense.customname || ''} disabled={disabled}
        onSelect={handleCustomerSelect} onOpenPicker={handleCustomerPicker} /></Table.Td>
      <Table.Td><ExpenseDescriptionCell expenseId={expense.id} value={expense.description} disabled={disabled} onCommit={onChange} /></Table.Td>
    </Table.Tr>
  );
});

const InboundReceiptRows = memo(function InboundReceiptRows({ receipts, selectedReceiptno, onOpenReceipt }) {
  return receipts.map((receipt) => (
    <Table.Tr
      key={receipt.receiptno}
      className={`${classes.receiptFinderRow} ${selectedReceiptno === receipt.receiptno ? classes.receiptFinderRowActive : ''}`}
      onClick={() => { void onOpenReceipt(receipt.receiptno, true); }}
    >
      <Table.Td>{String(receipt.receptdate || '').slice(0, 10)}</Table.Td>
      <Table.Td title={receipt.customname || ''}>{receipt.customname || ''}</Table.Td>
      <Table.Td title={receipt.warehousecodename || ''}>{receipt.warehousecodename || ''}</Table.Td>
      <Table.Td title={receipt.manager || ''}>{receipt.manager || ''}</Table.Td>
      <Table.Td ta="right">{Number(receipt.total_qty || 0).toLocaleString(undefined, { maximumFractionDigits: 2 })}</Table.Td>
      <Table.Td ta="right">{Number(receipt.total_weight || 0).toLocaleString(undefined, { maximumFractionDigits: 2 })}</Table.Td>
      <Table.Td ta="right">{formatAmount(String(receipt.supply_amount ?? 0))}</Table.Td>
      <Table.Td ta="right">{formatAmount(String(receipt.vat_amount ?? 0))}</Table.Td>
      <Table.Td ta="right" className={classes.receiptFinderAmount}>{formatAmount(String(receipt.total_amount ?? 0))}</Table.Td>
      <Table.Td ta="right">{formatAmount(String(receipt.other_cost_amount ?? 0))}</Table.Td>
      <Table.Td>{receipt.qtyunit || ''}</Table.Td>
      <Table.Td>{receipt.unit || ''}</Table.Td>
      <Table.Td title={receipt.receiptno || ''}>{receipt.receiptno}</Table.Td>
      <Table.Td>{registeredAtText(receipt.created_at)}</Table.Td>
      <Table.Td title={receipt.created_by || ''}>{receipt.created_by || ''}</Table.Td>
      <Table.Td title={receipt.description || ''}>{receipt.description || ''}</Table.Td>
    </Table.Tr>
  ));
});

const DETAIL_FIELDS = [
  { key: 'productname', label: '제품번호', width: 100, minWidth: 95, fixedWidth: true },
  { key: 'itemname', label: '품명', width: 100, minWidth: 100, fixedWidth: true, required: true },
  { key: 'materialname', label: '강종', width: 100, minWidth: 100, fixedWidth: true, required: true },
  { key: 'surfacename', label: '표면', width: 100, minWidth: 100, fixedWidth: true },
  { key: 'myrtle', label: '도금량(g/㎡)', width: 80, minWidth: 80, fixedWidth: true },
  { key: 'thickness', label: '두께', width: 70, minWidth: 70 },
  { key: 'width', label: '폭', width: 70, minWidth: 70 },
  { key: 'length', label: '길이', width: 70, minWidth: 70 },
  { key: 'qty', label: '수량', width: 70, minWidth: 70, required: true },
  { key: 'weight', label: '중량', width: 70, minWidth: 70, required: true },
  { key: 'unitprice', label: '매입단가', width: 70, minWidth: 70, required: true },
  { key: 'supplyamt', label: '공급가', width: 110, minWidth: 110 },
  { key: 'vat', label: '부가세', width: 110, minWidth: 110 },
  { key: 'unitamt', label: '합계금액', width: 110, minWidth: 110 },
  { key: 'qtyunit', label: '수량단위', width: 70, minWidth: 70, required: true },
  { key: 'unit', label: '단가기준', width: 70, minWidth: 70, required: true },
  { key: 'description', label: '비고', width: 180, minWidth: 100 },
];
const RECEIPT_COLUMNS = [
  { key: 'receptdate', label: '매입일자', width: 100, minWidth: 80 },
  { key: 'customname', label: '매입처', width: 100, minWidth: 80 },
  { key: 'warehousecodename', label: '창고', width: 70, minWidth: 70 },
  { key: 'manager', label: '담당자', width: 80, minWidth: 70 },
  { key: 'total_qty', label: '수량', width: 70, minWidth: 70, align: 'right' },
  { key: 'total_weight', label: '중량', width: 70, minWidth: 70, align: 'right' },
  { key: 'supply_amount', label: '공급가', width: 110, minWidth: 80, align: 'right' },
  { key: 'vat_amount', label: '부가세', width: 110, minWidth: 80, align: 'right' },
  { key: 'total_amount', label: '합계금액', width: 110, minWidth: 80, align: 'right' },
  { key: 'other_cost_amount', label: '기타비용', width: 100, minWidth: 80, align: 'right' },
  { key: 'qtyunit', label: '수량단위', width: 80, minWidth: 80 },
  { key: 'unit', label: '단가기준', width: 80, minWidth: 80 },
  { key: 'receiptno', label: '입고전표', width: 160, minWidth: 140 },
  { key: 'created_at', label: '등록일자', width: 130, minWidth: 120 },
  { key: 'created_by', label: '등록자', width: 80, minWidth: 70 },
  { key: 'description', label: '비고', width: 175, minWidth: 110 },
];
// 등록일자: YYYY-MM-DD HH:mm (한국 시간)
const registeredAtText = (value) => {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const parts = Object.fromEntries(cachedDateFormat('en-CA', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
    .formatToParts(date).map((part) => [part.type, part.value]));
  return `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}`;
};
const NAVIGABLE_FIELDS = DETAIL_FIELDS.map(({ key }) => key);
const EDITABLE_FIELDS = DETAIL_FIELDS.map(({ key }) => key);
const EMPTY_DETAIL = { receptdate: localDate(), customcode: '', customname: '', itemcode: '', itemname: '', productname: '', materialcode: '', materialname: '', surfacecode: '', surfacename: '', myrtle: '', thickness: '', width: '', length: '', qty: '', qtyunit: 'EA', warehousecode: '', warehousecodename: '', weight: '', unit: 'KG', unitprice: '', supplyamt: '', vat: '', unitamt: '', description: '' };
const masterPasteErrorKey = (rowId, field) => `${rowId}:${field}`;
const applyReceiptHeaderToRows = (rows, values) => {
  let changed = false;
  const next = rows.map((row) => {
    const hasChanges = Object.entries(values).some(([key, value]) => row[key] !== value);
    if (!hasChanges) return row;
    changed = true;
    return { ...row, ...values, is_dirty: !row.is_new };
  });
  return changed ? next : rows;
};

const errorMessage = (error) => {
  const detail = error.response?.data?.detail;
  if (Array.isArray(detail)) return detail.slice(0, 5).map((item) => {
    const location = Array.isArray(item.loc) ? item.loc : [];
    const itemIndex = location.indexOf('items');
    const field = location.at(-1);
    const headerFields = { receptdate: '\uB9E4\uC785\uC77C\uC790', customcode: '\uB9E4\uC785\uCC98', customname: '\uB9E4\uC785\uCC98', warehousecode: '\uCC3D\uACE0', warehousecodename: '\uCC3D\uACE0', manager: '\uB2F4\uB2F9\uC790', description: '\uBE44\uACE0', receiptno: '\uC785\uACE0\uC804\uD45C\uBC88\uD638' };
    const detailFields = { receptdate: '\uB9E4\uC785\uC77C\uC790', customcode: '\uB9E4\uC785\uCC98', customname: '\uB9E4\uC785\uCC98', warehousecode: '\uCC3D\uACE0', warehousecodename: '\uCC3D\uACE0', itemcode: '\uD488\uBAA9\uCF54\uB4DC', itemname: '\uD488\uBA85', productname: '\uC81C\uD488\uBC88\uD638', materialcode: '\uAC15\uC885', materialname: '\uAC15\uC885', surfacecode: '\uD45C\uBA74', surfacename: '\uD45C\uBA74', myrtle: '\uB3C4\uAE08\uB7C9', thickness: '\uB450\uAED8', width: '\uD3ED', length: '\uAE38\uC774', qty: '\uC218\uB7C9', qtyunit: '\uC218\uB7C9\uB2E8\uC704', weight: '\uC911\uB7C9', unit: '\uB2E8\uAC00\uAE30\uC900', unitprice: '\uB9E4\uC785\uB2E8\uAC00', supplyamt: '\uACF5\uAE09\uAC00', vat: '\uBD80\uAC00\uC138' };
    const rowNumber = itemIndex >= 0 && Number.isInteger(Number(location[itemIndex + 1]))
      ? Number(location[itemIndex + 1]) + 1 : null;
    const label = itemIndex >= 0 ? detailFields[field] : headerFields[field];
    if (label) return rowNumber ? `${rowNumber}\uD589 ${label} \uD56D\uBAA9\uC744 \uD655\uC778\uD574 \uC8FC\uC138\uC694.` : `${label} \uD56D\uBAA9\uC744 \uC785\uB825\uD574 \uC8FC\uC138\uC694.`;
    return rowNumber ? `${rowNumber}\uD589 \uC785\uB825 \uD56D\uBAA9\uC744 \uD655\uC778\uD574 \uC8FC\uC138\uC694.` : '\uC785\uB825 \uD56D\uBAA9\uC744 \uD655\uC778\uD574 \uC8FC\uC138\uC694.';
  }).join(' / ');
  if (typeof detail === 'string') return detail
    .replaceAll('customcode', '\uB9E4\uC785\uCC98')
    .replaceAll('warehousecode', '\uCC3D\uACE0')
    .replaceAll('receptdate', '\uB9E4\uC785\uC77C\uC790');
  return apiErrorMessage(error, '\uC785\uACE0 \uC694\uCCAD\uC5D0 \uC2E4\uD328\uD588\uC2B5\uB2C8\uB2E4.');
};
const makeDetail = (source = EMPTY_DETAIL, lineNo = null) => ({
  ...EMPTY_DETAIL,
  ...source,
  receptdate: source.receptdate || localDate(),
  supplyamt_manual: source.supplyamt_manual ?? (String(source.supplyamt ?? '').trim() !== ''),
  vat_manual: source.vat_manual ?? (String(source.vat ?? '').trim() !== ''),
  id: source.id || `line-${Date.now()}-${Math.random().toString(36).slice(2)}`,
  lineno: lineNo,
  is_new: lineNo == null,
  is_dirty: false,
});
const amountOf = (row, priceUnits = []) => {
  if (row.supplyamt_manual) {
    const entered = Number(row.supplyamt || 0);
    return Number.isFinite(entered) ? entered.toFixed(2) : '0.00';
  }
  if (!String(row.unitprice ?? '').trim()) return '';
  const price = Number(row.unitprice);
  if (!Number.isFinite(price)) return '';
  const priceUnit = priceUnits.find((option) => option.code === row.unit);
  const unitToken = `${row.unit || ''} ${priceUnit?.name || ''}`.trim().toLocaleUpperCase();
  let basis;
  if (unitToken.includes('수량') || /QTY|(^|[\s_-])(EA|PCS|COUNT)([\s_-]|$)/.test(unitToken)) {
    basis = Number(cleanNumericInput(row.qty));
  } else if (unitToken.includes('길이') || unitToken.includes('LENGTH') || /(^|[\s_-])(M|METER)([\s_-]|$)/.test(unitToken)) {
    basis = Number(cleanNumericInput(row.length));
  } else {
    const weight = Number(cleanNumericInput(row.weight));
    basis = /TON|톤/.test(unitToken) ? weight / 1000 : weight;
  }
  return Number.isFinite(basis) ? (basis * price).toFixed(2) : '';
}
const vatOf = (row, priceUnits = []) => {
  if (row.vat_manual) {
    const entered = Number(row.vat || 0);
    return Number.isFinite(entered) ? entered.toFixed(2) : '0.00';
  }
  const supplyValue = amountOf(row, priceUnits);
  if (supplyValue === '') return '';
  const supply = Number(supplyValue);
  return Number.isFinite(supply) ? (Math.round((supply * 0.1 + Number.EPSILON) * 100) / 100).toFixed(2) : '';
};
const totalAmountOf = (row, priceUnits = []) => {
  const supply = Number(amountOf(row, priceUnits));
  const vat = Number(vatOf(row, priceUnits));
  return Number.isFinite(supply) && Number.isFinite(vat) ? (supply + vat).toFixed(2) : '';
};
const formatAmount = (value) => {
  const amount = Number(value);
  if (value === '' || !Number.isFinite(amount)) return '';
  const isWholeAmount = Number.isInteger(amount);
  return amount.toLocaleString(undefined, {
    minimumFractionDigits: isWholeAmount ? 0 : 2,
    maximumFractionDigits: 2,
  });
};
const formatWon = (value) => `${formatAmount(value)}원`;
// 공급가·부가세·합계금액: 소수 둘째 자리까지만. 계산값·저장값은 끝의 0 을 떼서 보인다 (1000.00 → 1,000 / 12.50 → 12.5)
const cleanAmountInput = (value) => {
  const [integer, ...decimals] = cleanNumericInput(value).split('.');
  return decimals.length ? `${integer}.${decimals.join('').slice(0, 2)}` : integer;
};
const amountText = (value) => {
  if (value === '' || value === null || value === undefined) return '';
  const amount = Number(String(value).replace(/,/g, ''));
  return Number.isFinite(amount) ? String(Math.round((amount + Number.EPSILON) * 100) / 100) : '';
};
const NUMERIC_FIELDS = new Set(['myrtle', 'thickness', 'width', 'length', 'qty', 'weight', 'unitprice', 'supplyamt', 'vat']);
const cleanNumericInput = (value) => String(value ?? '').replace(/,/g, '').replace(/[^\d.]/g, '').replace(/(\..*)\./g, '$1');
// 기타비용 공급가 · 부가세 저장값: 소수 둘째 자리까지 (서버 검증과 같음 · 예전 자료에 셋째 자리가 있어도 반올림해 보낸다)
const expenseAmount2 = (value) => {
  const amount = Number(cleanNumericInput(value));
  return Number.isFinite(amount) && amount ? String(Math.round((amount + Number.EPSILON) * 100) / 100) : '0';
};
const formatNumericInput = (value) => {
  const raw = cleanNumericInput(value);
  if (!raw) return '';
  const [integer, ...decimalParts] = raw.split('.');
  const groupedInteger = (integer || '0').replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return decimalParts.length ? `${groupedInteger}.${decimalParts.join('')}` : groupedInteger;
};

// ── 매입 상세 · 기타비용 엑셀식 입력 도우미 ──
// 값을 옮길 때도 직접 입력(changeDetail · changeExpense)과 같은 규칙을 쓴다:
//   품명·강종·표면은 코드와 이름을 함께, 단가·단가기준이 바뀌면 공급가·부가세는 자동계산으로 되돌리고,
//   공급가·부가세는 '직접 입력' 여부까지 함께 옮긴다. 합계금액은 계산값이라 건너뛴다.
const DETAIL_FIELD_INDEX = Object.fromEntries(DETAIL_FIELDS.map(({ key }, index) => [key, index]));
const DETAIL_PASTE_ERROR_FIELD = { materialname: 'material', surfacename: 'surface', unit: 'unit', qtyunit: 'qtyunit' };
const DETAIL_SELECT_FIELDS = new Set(['unit', 'qtyunit']);   // 기본값(KG·EA)이 있는 목록: 지우지 않는다
const resetDetailAmounts = (target) => {
  target.supplyamt = '';
  target.vat = '';
  target.supplyamt_manual = false;
  target.vat_manual = false;
};
// 자동계산을 되돌리는 칸을 먼저 처리해야 같은 범위의 공급가·부가세 직접 입력값이 남는다
const orderFillFields = (fields) => [
  ...fields.filter((field) => field === 'unit' || field === 'unitprice'),
  ...fields.filter((field) => field !== 'unit' && field !== 'unitprice'),
];
const copyDetailField = (target, source, field, pasteErrors) => {
  if (field === 'unitamt') return;
  if (field === 'itemname') {
    target.itemcode = source.itemcode || '';
    target.itemname = source.itemname || '';
  } else if (field === 'materialname' || field === 'surfacename') {
    const codeKey = field === 'materialname' ? 'materialcode' : 'surfacecode';
    target[codeKey] = source[codeKey] || '';
    target[field] = source[field] || '';
  } else if (field === 'unit' || field === 'unitprice') {
    target[field] = source[field] ?? '';
    resetDetailAmounts(target);
  } else if (field === 'supplyamt' || field === 'vat') {
    const manual = Boolean(source[`${field}_manual`]);
    target[field] = manual ? source[field] ?? '' : '';
    target[`${field}_manual`] = manual;
  } else target[field] = source[field] ?? '';
  const errorField = DETAIL_PASTE_ERROR_FIELD[field];
  if (errorField) {
    const sourceError = pasteErrors.get(masterPasteErrorKey(source.id, errorField));
    if (sourceError) pasteErrors.set(masterPasteErrorKey(target.id, errorField), sourceError);
    else pasteErrors.delete(masterPasteErrorKey(target.id, errorField));
  }
};
const clearDetailField = (target, field, pasteErrors) => {
  if (field === 'unitamt' || DETAIL_SELECT_FIELDS.has(field)) return;
  if (field === 'itemname') { target.itemcode = ''; target.itemname = ''; }
  else if (field === 'materialname') { target.materialcode = ''; target.materialname = ''; }
  else if (field === 'surfacename') { target.surfacecode = ''; target.surfacename = ''; }
  else if (field === 'unitprice') { target.unitprice = ''; resetDetailAmounts(target); }
  else if (field === 'supplyamt' || field === 'vat') { target[field] = ''; target[`${field}_manual`] = false; }   // 지우면 자동계산으로
  else target[field] = '';
  const errorField = DETAIL_PASTE_ERROR_FIELD[field];
  if (errorField) pasteErrors.delete(masterPasteErrorKey(target.id, errorField));
};
// 복사(Ctrl+C) 글자: 엑셀에 붙이거나 다시 이 표에 붙여넣을 수 있는 값 (단위는 코드명, 금액은 화면 값)
const detailCopyText = (row, field, unitOptions) => {
  let value;
  if (field === 'unit' || field === 'qtyunit') {
    const fallback = field === 'unit' ? 'KG' : 'EA';
    const options = field === 'unit' ? unitOptions.price : unitOptions.quantity;
    value = options.find((option) => option.code === resolveMasterCode(field, row[field] || fallback, unitOptions))?.name || row[field] || fallback;
  } else if (field === 'supplyamt') value = amountText(amountOf(row, unitOptions.price));
  else if (field === 'vat') value = amountText(vatOf(row, unitOptions.price));
  else if (field === 'unitamt') value = amountText(totalAmountOf(row, unitOptions.price));
  else value = row[field] ?? '';
  return String(value).replace(/[\t\r\n]+/g, ' ');
};
const parseClipboardMatrix = (text) => String(text || '').replace(/\r/g, '').split('\n')
  .filter((line, index, all) => line || index < all.length - 1).map((line) => line.split('\t'));
const isMultiCellText = (text) => /[\t\n]/.test(String(text || '').replace(/\r?\n$/, ''));

// 기타비용 표 칸 순서 (체크·No. 다음부터). 합계는 계산값이라 붙여넣기에서 건너뛴다.
const EXPENSE_GRID_FIELDS = ['costname', 'supplyamt', 'vat', 'total', 'customname', 'description'];
const EXPENSE_FIRST_FIELD_COLUMN = 2;
const EXPENSE_FOCUSABLE_INPUT = 'input:not([type="checkbox"]):not([disabled]):not([data-expense-skip])';
const expenseAutoVat = (supplyText) => amountText((Number(cleanNumericInput(supplyText)) || 0) * 0.1);
const expenseCellOf = (target) => {
  const cell = target?.closest?.('td');
  const row = cell?.parentElement;
  if (!cell || !row || row.parentElement?.tagName !== 'TBODY') return null;
  const field = EXPENSE_GRID_FIELDS[cell.cellIndex - EXPENSE_FIRST_FIELD_COLUMN];
  return field ? { index: row.sectionRowIndex, column: cell.cellIndex, field } : null;
};
// 한 칸 값을 옮긴다 — changeExpense 와 같은 규칙 (공급가 → 부가세 자동, 부가세 → 직접 입력, 비용구분·거래처는 코드와 이름 함께)
const copyExpenseField = (target, source, field) => {
  const next = { ...target, is_dirty: !target.is_new };
  if (field === 'costname') { next.costcode = source.costcode || ''; next.costname = source.costname || ''; }
  else if (field === 'customname') { next.customcode = source.customcode || ''; next.customname = source.customname || ''; }
  else if (field === 'supplyamt') {
    next.supplyamt = source.supplyamt ?? '';
    if (!target.vat_manual) next.vat = expenseAutoVat(next.supplyamt);
  } else if (field === 'vat') { next.vat = source.vat ?? ''; next.vat_manual = true; }
  else if (field === 'description') next.description = source.description || '';
  return next;
};
const findUniqueMatch = (list, text, keys) => {
  const normalized = String(text ?? '').trim().toLocaleLowerCase();
  if (!normalized) return null;
  const matches = list.filter((entry) => keys.some((key) => String(entry[key] ?? '').trim().toLocaleLowerCase() === normalized));
  return matches.length === 1 ? matches[0] : null;
};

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

const isReceiptConfirmed = (value) => ['Y', 'YES', '확정'].includes(String(value ?? '').trim().toUpperCase());
const CUSTOMER_PICKER_COLUMNS = [
  { key: 'customercode', label: '매입처코드', width: 130 },
  { key: 'customername', label: '매입처명', width: 260 },
  { key: 'ceoname', label: '대표자', width: 140 },
  { key: 'businessno', label: '사업자번호', width: 150 },
];
const ITEM_PICKER_COLUMNS = [
  { key: 'itemcode', label: '품목코드', width: 150 },
  { key: 'itemname', label: '품목명', width: 260 },
  { key: 'itemtype', label: '형태구분', width: 140, render: (item) => item.itemtypecodenm || item.itemtypecode || '' },
];
const CODE_PICKER_COLUMNS = [
  { key: 'code', label: '코드', width: 140 },
  { key: 'name', label: '코드명', width: 260 },
];
const CustomerPickerModal = memo(function CustomerPickerModal({ opened, onClose, onSelect }) {
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [customers, setCustomers] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const requestIdRef = useRef(0);

  const load = useCallback(async (nextPage, nextSearch) => {
    const requestId = ++requestIdRef.current;
    setLoading(true);
    try {
      const { data } = await axios.get('/api/list', {
        ...authConfig(),
        params: { search_keyword: nextSearch || undefined, status: 'Y', page: nextPage, page_size: 20, include_total: true },
      });
      if (requestId !== requestIdRef.current) return;
      setCustomers(data.data || []);
      setTotal(data.total || 0);
      setPage(nextPage);
      setSearch(nextSearch);
    } catch (error) {
      if (requestId === requestIdRef.current) notifications.show({ title: '매입처 조회 실패', message: errorMessage(error), color: 'red' });
    } finally {
      if (requestId === requestIdRef.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!opened) return;
    setSearchInput('');
    setCustomers([]);
    setTotal(0);
    void load(1, '');
  }, [opened, load]);

  const searchCustomers = useCallback(() => { void load(1, searchInput.trim()); }, [load, searchInput]);
  const changePage = useCallback((nextPage) => { void load(nextPage, search); }, [load, search]);
  const invalidatePending = useCallback(() => { requestIdRef.current += 1; onClose(); }, [onClose]);

  return <SelectPickerModal opened={opened} onClose={invalidatePending} size="lg"
    title="매입처 선택" description="입고 전표에 넣을 매입처를 고릅니다." icon={<IconBuildingStore size={21} stroke={1.8} />}
    searchValue={searchInput} onSearchChange={setSearchInput} onSearch={searchCustomers} searchPlaceholder="매입처코드 또는 매입처명 검색"
    listTitle="매입처" columns={CUSTOMER_PICKER_COLUMNS} rows={customers} rowKey={(customer) => customer.customercode} onSelect={onSelect}
    loading={loading} total={total} page={page} pageCount={Math.max(1, Math.ceil(total / 20))} onPageChange={changePage}
    emptyTitle="조회된 매입처가 없습니다" emptyDescription="매입처코드나 이름을 바꿔 다시 조회해 주세요." />;
});

const ItemPickerModal = memo(function ItemPickerModal({ opened, onClose, onSelect }) {
  const [searchInput, setSearchInput] = useState('');
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const requestIdRef = useRef(0);

  const loadItems = useCallback(async (nextPage, query) => {
    const requestId = ++requestIdRef.current;
    setLoading(true);
    try {
      const { data } = await axios.get('/api/item-master/items/picker', {
        ...authConfig(), params: { q: query, page: nextPage, page_size: 20 },
      });
      if (requestId !== requestIdRef.current) return;
      setItems(data.items || []);
      setTotal(data.total || 0);
      setPage(nextPage);
    } catch (error) {
      if (requestId === requestIdRef.current) notifications.show({ title: '품목 조회 실패', message: errorMessage(error), color: 'red' });
    } finally {
      if (requestId === requestIdRef.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (opened) {
      setSearchInput('');
      void loadItems(1, '');
    } else {
      requestIdRef.current += 1;
    }
  }, [opened, loadItems]);

  const close = () => { requestIdRef.current += 1; onClose(); };
  const search = () => { void loadItems(1, searchInput.trim()); };

  return <SelectPickerModal opened={opened} onClose={close} size="md"
    title="품목 선택" description="매입 상세에 넣을 품목을 고릅니다." icon={<IconBox size={21} stroke={1.8} />}
    searchValue={searchInput} onSearchChange={setSearchInput} onSearch={search} searchPlaceholder="품목코드, 품목명 또는 형태구분 검색"
    listTitle="품목" columns={ITEM_PICKER_COLUMNS} rows={items} rowKey={(item) => item.itemcode} onSelect={onSelect}
    loading={loading} total={total} page={page} pageCount={Math.max(1, Math.ceil(total / 20))} onPageChange={(nextPage) => { void loadItems(nextPage, searchInput.trim()); }}
    emptyTitle="조회된 품목이 없습니다" emptyDescription="품목코드나 품목명을 바꿔 다시 조회해 주세요." />;
});

const MasterOptionPickerModal = memo(function MasterOptionPickerModal({ opened, onClose, title, options, onSelect }) {
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const filteredOptions = useMemo(() => {
    const query = search.trim().toLocaleLowerCase();
    if (!query) return options;
    return options.filter((option) => `${option.code || ''} ${option.name || ''}`.toLocaleLowerCase().includes(query));
  }, [options, search]);
  const pageSize = 20;
  const pageCount = Math.max(1, Math.ceil(filteredOptions.length / pageSize));
  const visibleOptions = filteredOptions.slice((page - 1) * pageSize, page * pageSize);

  return <SelectPickerModal opened={opened} onClose={onClose} size="sm"
    title={title} description="사용 중인 코드 중에서 고릅니다." icon={<IconListDetails size={21} stroke={1.8} />}
    searchValue={search} onSearchChange={(value) => { setSearch(value); setPage(1); }} searchPlaceholder="코드 또는 코드명 검색"
    listTitle="코드" columns={CODE_PICKER_COLUMNS} rows={visibleOptions} rowKey={(option) => option.code} onSelect={onSelect}
    total={filteredOptions.length} page={page} pageCount={pageCount} onPageChange={setPage}
    emptyTitle="조회된 사용 중 코드가 없습니다" />;
});

const resolveMasterCode = (field, value, unitOptions) => {
  const text = String(value ?? '').trim().toLocaleLowerCase();
  if (!text) return '';
  const masterField = field === 'warehousecode' || field === 'warehousecodename' ? 'warehouse' : field;
  const options = masterField === 'unit' ? unitOptions.price
    : masterField === 'qtyunit' ? unitOptions.quantity
      : masterField === 'warehouse' ? unitOptions.warehouse
        : masterField === 'material' ? unitOptions.material
          : masterField === 'surface' ? unitOptions.surface : [];
  return options.find((option) => (
    String(option.code ?? '').trim().toLocaleLowerCase() === text
    || String(option.name ?? '').trim().toLocaleLowerCase() === text
    || `${String(option.code ?? '').trim()} - ${String(option.name ?? '').trim()}`.toLocaleLowerCase() === text
  ))?.code || '';
};

const ItemNameAutocompleteCell = memo(function ItemNameAutocompleteCell({ row, disabled, onChange, onPaste, onSelectItem, onFindItem, onFocusCell, registerCellInput }) {
  const [isEditing, setIsEditing] = useState(false);
  const [draft, setDraft] = useState(row.itemname || '');
  const [items, setItems] = useState([]);
  const [itemsQuery, setItemsQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(-1);
  const commitRequestRef = useRef(0);
  const pickerOpenRef = useRef(false);
  const skipBlurCommitRef = useRef(false);
  const hasEditedRef = useRef(false);
  const keyboardSelectionRef = useRef(false);
  // 목록은 글자를 쳤을 때만 연다: 값이 있는 칸에 들어오기만 해도 목록이 열려 방향키·Enter 가 행 이동 대신 목록을 움직이던 문제
  const [typed, setTyped] = useState(false);
  const query = String(draft || '').trim();
  const isOpen = isEditing && typed && !disabled && itemsQuery === query && items.length > 0;
  // 채우기(Ctrl+D)·범위 붙여넣기로 바깥에서 값이 바뀌면, 아직 손대지 않은 입력칸은 새 값을 따른다 (칸을 벗어날 때 옛 값으로 덮지 않게)
  const [syncedItemName, setSyncedItemName] = useState(row.itemname);
  if (syncedItemName !== row.itemname) {
    setSyncedItemName(row.itemname);
    if (isEditing) setDraft((current) => (current === (syncedItemName || '') ? row.itemname || '' : current));
  }

  useEffect(() => {
    if (!isEditing || !typed || disabled || !query) return undefined;
    const controller = new AbortController();
    const loadItems = async () => {
      try {
        const { data } = await axios.get('/api/item-master/items/suggest', {
          ...authConfig(), params: { q: query }, signal: controller.signal,
        });
        if (!controller.signal.aborted) {
          setItems(data.items || []);
          setItemsQuery(query);
        }
      } catch { /* the shape-style suggestion list stays closed on lookup failure */ }
    };
    const timer = window.setTimeout(() => { void loadItems(); }, 140);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [isEditing, typed, disabled, query]);

  const chooseItem = (item) => {
    onSelectItem(row.id, item);
    setTyped(false);
    hasEditedRef.current = false;
    keyboardSelectionRef.current = false;
    setDraft(item.itemname || '');
    setIsEditing(false);
    setActiveIndex(-1);
  };

  const openPicker = () => {
    pickerOpenRef.current = true;
    setIsEditing(false);
    onFindItem(row.id);
  };

  const commitExactMatch = async () => {
    const requestId = ++commitRequestRef.current;
    const normalized = query.toLocaleLowerCase();
    if (!normalized) {
      onChange(row.id, 'itemname', '');
      setIsEditing(false);
      return;
    }
    setIsEditing(false);
    let candidates = items;
    if (!candidates.some((item) => [item.itemname, item.itemcode].some((value) => String(value || '').trim().toLocaleLowerCase() === normalized))) {
      try {
        const { data } = await axios.get('/api/item-master/items/suggest', { ...authConfig(), params: { q: query } });
        candidates = data.items || [];
      } catch { /* keep the current item if lookup fails */ }
    }
    if (requestId !== commitRequestRef.current) return;
    const exact = candidates.filter((item) => [item.itemname, item.itemcode]
      .some((value) => String(value || '').trim().toLocaleLowerCase() === normalized));
    if (exact.length === 1) chooseItem(exact[0]);
    else {
      onChange(row.id, 'itemname', query);
      setIsEditing(false);
    }
  };

  return <Popover opened={isOpen} onChange={(nextOpened) => { if (!nextOpened) setIsEditing(false); }} position="bottom-start" width="target" withinPortal shadow="none" offset={0} zIndex={500} transitionProps={{ duration: 0 }}>
    <Popover.Target>
      <div className={classes.itemNameSearchTarget}>
        <input
          ref={(element) => registerCellInput(row.id, 'itemname', element)}
          className={`${codeClasses.cellInput} ${classes.itemCodePickerInput} ${classes.itemNameSearchInput}`}
          aria-label="품명"
          aria-haspopup="listbox"
          aria-expanded={isOpen}
          aria-controls={isOpen ? `item-suggestions-${row.id}` : undefined}
          data-row-id={row.id}
          data-field="itemname"
          value={isEditing ? draft : row.itemname || ''}
          maxLength={150}
          placeholder=""
          disabled={disabled}
          onFocus={(event) => {
            commitRequestRef.current += 1;
            pickerOpenRef.current = false;
            hasEditedRef.current = false;
            keyboardSelectionRef.current = false;
            onFocusCell(row.id, 'itemname');
            setDraft(row.itemname || '');
            setTyped(false);
            setIsEditing(true);
            event.currentTarget.select();
          }}
          onClick={(event) => {
            const bounds = event.currentTarget.getBoundingClientRect();
            if (!disabled && event.clientX >= bounds.right - 28) openPicker();
          }}
          onBlur={() => {
            if (skipBlurCommitRef.current) { skipBlurCommitRef.current = false; return; }
            // 손대지 않고 지나가기만 한 칸은 다시 확정하지 않는다 (지금 값 그대로)
            if (!hasEditedRef.current) { setIsEditing(false); return; }
            if (!pickerOpenRef.current) void commitExactMatch();
          }}
          onChange={(event) => { hasEditedRef.current = true; keyboardSelectionRef.current = false; setTyped(true); setDraft(event.currentTarget.value); setActiveIndex(-1); setIsEditing(true); }}
          onPaste={onPaste}
          onKeyDown={(event) => {
            if (event.key === 'F2' || (event.key === ' ' && !hasEditedRef.current)) {
              // 스페이스: 아직 글자를 치지 않았을 때만 품목 선택 창 (치는 중에는 띄어쓰기)
              event.preventDefault(); event.stopPropagation();
              if (!disabled) openPicker();
            } else if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && isOpen) {
              // 목록이 열려 있을 때만 목록 이동. 닫혀 있으면 표의 위/아래 행 이동으로 넘긴다
              event.preventDefault(); event.stopPropagation();
              keyboardSelectionRef.current = true;
              setActiveIndex((current) => event.key === 'ArrowDown'
                ? (current + 1) % items.length : (current - 1 + items.length) % items.length);
            } else if (event.key === 'Tab' && hasEditedRef.current) {
              // Tab: 고른 항목 → 정확히 같은 이름/코드 하나 → 후보가 하나뿐이면 그것.
              // 못 정하면 칸을 벗어날 때처럼 확정한다 (예전처럼 지우지 않음. 품목이 안 맞으면 저장할 때 걸러진다)
              const shown = isOpen ? items : [];
              const normalized = query.toLocaleLowerCase();
              const exact = shown.filter((item) => [item.itemname, item.itemcode].some((value) => String(value || '').trim().toLocaleLowerCase() === normalized));
              const item = keyboardSelectionRef.current && activeIndex >= 0 ? shown[activeIndex]
                : exact.length === 1 ? exact[0] : shown.length === 1 ? shown[0] : null;
              if (item) { skipBlurCommitRef.current = true; chooseItem(item); }
            } else if (event.key === 'Enter' && isOpen) {
              event.preventDefault(); event.stopPropagation();
              const chosen = items[activeIndex >= 0 ? activeIndex : 0];
              if (chosen) chooseItem(chosen);
            } else if (event.key === 'Escape') {
              event.preventDefault(); event.stopPropagation(); setDraft(row.itemname || ''); setIsEditing(false); setActiveIndex(-1);
              setTyped(false); hasEditedRef.current = false;
            }
          }}
          onDoubleClick={() => { if (!disabled) openPicker(); }}
        />
      </div>
    </Popover.Target>
    <Popover.Dropdown className={itemMasterClasses.shapeSuggestions}>
      <div id={`item-suggestions-${row.id}`} role="listbox" aria-label="품목 검색 결과">
        {items.map((item, index) => <button key={item.itemcode} type="button" role="option" aria-selected={index === activeIndex}
          className={itemMasterClasses.shapeSuggestion}
          style={index === activeIndex ? { background: 'var(--dk-bg-edf3f8, #edf3f8)' } : undefined}
          onMouseDown={(event) => event.preventDefault()}
          onMouseEnter={() => setActiveIndex(index)}
          onClick={() => chooseItem(item)}>
          <span>{item.itemname}</span>
        </button>)}
      </div>
    </Popover.Dropdown>
  </Popover>;
});

const CustomerNameAutocompleteCell = memo(function CustomerNameAutocompleteCell({ row, disabled, onChange, onPaste, onSelectCustomer, onFindCustomer, onFocusCell, registerCellInput }) {
  const [isEditing, setIsEditing] = useState(false);
  const [draft, setDraft] = useState(row.customname || '');
  const [customers, setCustomers] = useState([]);
  const [customersQuery, setCustomersQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(-1);
  const requestIdRef = useRef(0);
  const pickerOpenRef = useRef(false);
  const skipBlurCommitRef = useRef(false);
  const hasEditedRef = useRef(false);
  const keyboardSelectionRef = useRef(false);
  const query = String(draft || '').trim();
  const visibleCustomers = useMemo(() => {
    if (!query || !customersQuery || !query.toLocaleLowerCase().startsWith(customersQuery.toLocaleLowerCase())) return [];
    const keyword = query.toLocaleLowerCase();
    return customers.filter((customer) => [customer.customername, customer.customercode]
      .some((value) => String(value || '').toLocaleLowerCase().includes(keyword)));
  }, [customers, customersQuery, query]);
  const isOpen = isEditing && !disabled && visibleCustomers.length > 0;

  useEffect(() => {
    if (!isEditing || disabled || !query) return undefined;
    const controller = new AbortController();
    const loadCustomers = async () => {
      try {
        const { data } = await axios.get('/api/list', {
          ...authConfig(),
          params: { search_keyword: query, status: 'Y', page: 1, page_size: 8, include_total: false },
          signal: controller.signal,
        });
        if (!controller.signal.aborted) {
          setCustomers(data.data || []);
          setCustomersQuery(query);
        }
      } catch { /* keep the customer suggestion list closed on lookup failure */ }
    };
    const timer = window.setTimeout(() => { void loadCustomers(); }, 140);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [isEditing, disabled, query]);

  const chooseCustomer = (customer) => {
    requestIdRef.current += 1;
    hasEditedRef.current = false;
    keyboardSelectionRef.current = false;
    onSelectCustomer(row.id, customer);
    setDraft(customer.customername || '');
    setIsEditing(false);
    setActiveIndex(-1);
  };

  const commitExactMatch = async () => {
    const requestId = ++requestIdRef.current;
    const normalized = query.toLocaleLowerCase();
    if (!normalized) {
      onChange(row.id, 'customname', '');
      setIsEditing(false);
      return;
    }
    let candidates = customers;
    if (!candidates.some((customer) => [customer.customername, customer.customercode]
      .some((value) => String(value || '').trim().toLocaleLowerCase() === normalized))) {
      try {
        const { data } = await axios.get('/api/list', {
          ...authConfig(),
          params: { search_keyword: query, status: 'Y', page: 1, page_size: 8, include_total: false },
        });
        candidates = data.data || [];
      } catch { /* retain the entered text if lookup fails */ }
    }
    if (requestId !== requestIdRef.current) return;
    const exact = candidates.filter((customer) => [customer.customername, customer.customercode]
      .some((value) => String(value || '').trim().toLocaleLowerCase() === normalized));
    if (exact.length === 1) chooseCustomer(exact[0]);
    else {
      onChange(row.id, 'customname', query);
      setIsEditing(false);
    }
  };

  const openPicker = () => {
    pickerOpenRef.current = true;
    setIsEditing(false);
    onFindCustomer(row.id);
  };

  return <Popover opened={isOpen} onChange={(opened) => { if (!opened) setIsEditing(false); }} position="bottom-start" width="target" withinPortal shadow="none" offset={0} zIndex={500} transitionProps={{ duration: 0 }}>
    <Popover.Target>
      <div className={classes.itemNameSearchTarget}>
        <input
          ref={(element) => registerCellInput(row.id, 'customname', element)}
          className={`${codeClasses.cellInput} ${classes.itemCodePickerInput} ${classes.itemNameSearchInput}`}
          aria-label="매입처명"
          aria-haspopup="listbox"
          aria-expanded={isOpen}
          aria-controls={isOpen ? `customer-suggestions-${row.id}` : undefined}
          data-row-id={row.id}
          data-field="customname"
          value={isEditing ? draft : row.customname || ''}
          maxLength={100}
          placeholder=""
          disabled={disabled}
          onFocus={(event) => {
            requestIdRef.current += 1;
            pickerOpenRef.current = false;
            hasEditedRef.current = false;
            keyboardSelectionRef.current = false;
            onFocusCell(row.id, 'customname');
            setDraft(row.customname || '');
            setIsEditing(true);
            event.currentTarget.select();
          }}
          onClick={(event) => {
            const bounds = event.currentTarget.getBoundingClientRect();
            if (!disabled && event.clientX >= bounds.right - 28) openPicker();
          }}
          onBlur={() => {
            if (skipBlurCommitRef.current) { skipBlurCommitRef.current = false; return; }
            if (!pickerOpenRef.current) void commitExactMatch();
          }}
          onChange={(event) => { hasEditedRef.current = true; keyboardSelectionRef.current = false; setDraft(event.currentTarget.value); setActiveIndex(-1); setIsEditing(true); }}
          onPaste={onPaste}
          onKeyDown={(event) => {
            if (event.key === 'F2' || event.key === ' ') {
              event.preventDefault(); event.stopPropagation();
              if (!disabled) openPicker();
            } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
              if (!isOpen) return;
              event.preventDefault(); event.stopPropagation(); setIsEditing(true);
              keyboardSelectionRef.current = true;
              setActiveIndex((current) => event.key === 'ArrowDown'
                ? (current + 1) % visibleCustomers.length : (current - 1 + visibleCustomers.length) % visibleCustomers.length);
            } else if (event.key === 'Tab' && isOpen) {
              if (hasEditedRef.current) {
                const customer = keyboardSelectionRef.current && activeIndex >= 0 ? visibleCustomers[activeIndex] : null;
                skipBlurCommitRef.current = true;
                if (customer) chooseCustomer(customer);
                else { onChange(row.id, 'customname', ''); setDraft(''); setIsEditing(false); setActiveIndex(-1); hasEditedRef.current = false; keyboardSelectionRef.current = false; }
              }
            } else if (event.key === 'Tab' && hasEditedRef.current) {
              skipBlurCommitRef.current = true;
              onChange(row.id, 'customname', ''); setDraft(''); setIsEditing(false); setActiveIndex(-1); hasEditedRef.current = false; keyboardSelectionRef.current = false;
            } else if (event.key === 'Enter' && isOpen) {
              event.preventDefault(); event.stopPropagation();
              const customer = visibleCustomers[activeIndex >= 0 ? activeIndex : 0];
              if (customer) chooseCustomer(customer);
            } else if (event.key === 'Escape') {
              event.preventDefault(); event.stopPropagation(); setDraft(row.customname || ''); setIsEditing(false); setActiveIndex(-1);
            }
          }}
          onDoubleClick={() => { if (!disabled) openPicker(); }}
        />
      </div>
    </Popover.Target>
    <Popover.Dropdown className={itemMasterClasses.shapeSuggestions}>
      <div id={`customer-suggestions-${row.id}`} role="listbox" aria-label="매입처 검색 결과">
        {visibleCustomers.map((customer, index) => <button key={customer.customercode} type="button" role="option" aria-selected={index === activeIndex}
          className={itemMasterClasses.shapeSuggestion}
          style={index === activeIndex ? { background: 'var(--dk-bg-edf3f8, #edf3f8)' } : undefined}
          onMouseDown={(event) => event.preventDefault()}
          onMouseEnter={() => setActiveIndex(index)}
          onClick={() => chooseCustomer(customer)}>
          <span>{customer.customername}</span>
        </button>)}
      </div>
    </Popover.Dropdown>
  </Popover>;
});

const WarehouseNameAutocompleteCell = memo(function WarehouseNameAutocompleteCell({ row, options, disabled, onChange, onSelectWarehouse, onPaste, onFindMaster, onFocusCell, registerCellInput }) {
  const [isEditing, setIsEditing] = useState(false);
  const [draft, setDraft] = useState(row.warehousecodename || '');
  const [activeIndex, setActiveIndex] = useState(-1);
  const pickerOpenRef = useRef(false);
  const skipBlurCommitRef = useRef(false);
  const hasEditedRef = useRef(false);
  const keyboardSelectionRef = useRef(false);
  const query = String(draft || '').trim().toLocaleLowerCase();
  const matches = useMemo(() => query
    ? options.filter((option) => `${option.name || ''} ${option.code || ''}`.toLocaleLowerCase().includes(query)).slice(0, 8)
    : [], [options, query]);
  const isOpen = isEditing && !disabled && matches.length > 0;

  const choose = (option) => {
    onSelectWarehouse(row.id, option);
    hasEditedRef.current = false;
    keyboardSelectionRef.current = false;
    setDraft(option.name || '');
    setIsEditing(false);
    setActiveIndex(-1);
  };
  const commit = () => {
    const text = String(draft || '').trim();
    if (!text) {
      onChange(row.id, 'warehousecodename', '');
      setIsEditing(false);
      return;
    }
    const exact = options.filter((option) => [option.name, option.code]
      .some((value) => String(value || '').trim().toLocaleLowerCase() === text.toLocaleLowerCase()));
    if (exact.length === 1) choose(exact[0]);
    else {
      onChange(row.id, 'warehousecodename', text);
      setIsEditing(false);
    }
  };
  const openPicker = () => {
    pickerOpenRef.current = true;
    setIsEditing(false);
    onFindMaster(row.id, 'warehousecodename');
  };

  return <Popover opened={isOpen} onChange={(opened) => { if (!opened) setIsEditing(false); }} position="bottom-start" width="target" withinPortal shadow="none" offset={0} zIndex={500} transitionProps={{ duration: 0 }}>
    <Popover.Target>
      <div className={classes.itemNameSearchTarget}>
        <input
          ref={(element) => registerCellInput(row.id, 'warehousecodename', element)}
          className={`${codeClasses.cellInput} ${classes.itemCodePickerInput} ${classes.itemNameSearchInput}`}
          aria-label="창고명" aria-haspopup="listbox" aria-expanded={isOpen}
          data-row-id={row.id} data-field="warehousecodename"
          value={isEditing ? draft : row.warehousecodename || ''} maxLength={50}
          disabled={disabled}
          onFocus={(event) => {
            pickerOpenRef.current = false;
            hasEditedRef.current = false;
            keyboardSelectionRef.current = false;
            onFocusCell(row.id, 'warehousecodename');
            setDraft(row.warehousecodename || '');
            setIsEditing(true);
            event.currentTarget.select();
          }}
          onClick={(event) => {
            const bounds = event.currentTarget.getBoundingClientRect();
            if (!disabled && event.clientX >= bounds.right - 28) openPicker();
          }}
          onBlur={() => {
            if (skipBlurCommitRef.current) { skipBlurCommitRef.current = false; return; }
            if (!pickerOpenRef.current) commit();
          }}
          onChange={(event) => { hasEditedRef.current = true; keyboardSelectionRef.current = false; setDraft(event.currentTarget.value); setActiveIndex(-1); setIsEditing(true); }}
          onPaste={onPaste}
          onKeyDown={(event) => {
            if (event.key === 'F2' || event.key === ' ') {
              event.preventDefault(); event.stopPropagation();
              if (!disabled) openPicker();
            } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
              if (!matches.length) return;
              event.preventDefault(); event.stopPropagation(); setIsEditing(true);
              keyboardSelectionRef.current = true;
              setActiveIndex((current) => event.key === 'ArrowDown'
                ? (current + 1) % matches.length : (current - 1 + matches.length) % matches.length);
            } else if (event.key === 'Tab' && isOpen) {
              if (hasEditedRef.current) {
                const option = keyboardSelectionRef.current && activeIndex >= 0 ? matches[activeIndex] : null;
                skipBlurCommitRef.current = true;
                if (option) choose(option);
                else { onChange(row.id, 'warehousecodename', ''); setDraft(''); setIsEditing(false); setActiveIndex(-1); hasEditedRef.current = false; keyboardSelectionRef.current = false; }
              }
            } else if (event.key === 'Tab' && hasEditedRef.current) {
              skipBlurCommitRef.current = true;
              onChange(row.id, 'warehousecodename', ''); setDraft(''); setIsEditing(false); setActiveIndex(-1); hasEditedRef.current = false; keyboardSelectionRef.current = false;
            } else if (event.key === 'Enter' && isEditing) {
              event.preventDefault(); event.stopPropagation();
              const option = matches[activeIndex >= 0 ? activeIndex : 0];
              if (option) choose(option);
            } else if (event.key === 'Escape') {
              event.preventDefault(); event.stopPropagation(); setDraft(row.warehousecodename || ''); setIsEditing(false); setActiveIndex(-1);
            }
          }}
          onDoubleClick={() => { if (!disabled) openPicker(); }}
        />
      </div>
    </Popover.Target>
    <Popover.Dropdown className={itemMasterClasses.shapeSuggestions}>
      <div role="listbox" aria-label="창고명 검색 결과">
        {matches.map((option, index) => <button key={option.code} type="button" role="option" aria-selected={index === activeIndex}
          className={itemMasterClasses.shapeSuggestion}
          style={index === activeIndex ? { background: 'var(--dk-bg-edf3f8, #edf3f8)' } : undefined}
          onMouseDown={(event) => event.preventDefault()} onMouseEnter={() => setActiveIndex(index)} onClick={() => choose(option)}>
          <span>{option.name}</span>
        </button>)}
      </div>
    </Popover.Dropdown>
  </Popover>;
});

const GeneralCodeNameAutocompleteCell = memo(function GeneralCodeNameAutocompleteCell({ row, field, options, disabled, onChange, onSelectMaster, onPaste, onFindMaster, onFocusCell, registerCellInput }) {
  const nameKey = field === 'material' ? 'materialname' : 'surfacename';
  const [isEditing, setIsEditing] = useState(false);
  const [draft, setDraft] = useState(row[nameKey] || '');
  const [activeIndex, setActiveIndex] = useState(-1);
  const pickerOpenRef = useRef(false);
  const skipBlurCommitRef = useRef(false);
  const hasEditedRef = useRef(false);
  const keyboardSelectionRef = useRef(false);
  // 채우기·범위 붙여넣기로 바깥에서 값이 바뀌면, 아직 손대지 않은 입력칸은 새 값을 따른다
  // 목록은 글자를 쳤을 때만 연다 (품명 칸과 같음)
  const [typed, setTyped] = useState(false);
  const [syncedName, setSyncedName] = useState(row[nameKey]);
  if (syncedName !== row[nameKey]) {
    setSyncedName(row[nameKey]);
    if (isEditing) setDraft((current) => (current === (syncedName || '') ? row[nameKey] || '' : current));
  }
  const query = String(draft || '').trim().toLocaleLowerCase();
  const matches = useMemo(() => query
    ? options.filter((option) => `${option.name || ''} ${option.code || ''}`.toLocaleLowerCase().includes(query)).slice(0, 8)
    : [], [options, query]);
  const isOpen = isEditing && typed && !disabled && matches.length > 0;
  const choose = (option) => {
    onSelectMaster(row.id, field, option);
    setTyped(false);
    hasEditedRef.current = false;
    keyboardSelectionRef.current = false;
    setDraft(option.name || '');
    setIsEditing(false);
    setActiveIndex(-1);
  };
  const commit = () => {
    const text = String(draft || '').trim();
    if (!text) {
      onChange(row.id, nameKey, '');
      setIsEditing(false);
      return;
    }
    const exact = options.filter((option) => [option.name, option.code]
      .some((value) => String(value || '').trim().toLocaleLowerCase() === text.toLocaleLowerCase()));
    if (exact.length === 1) choose(exact[0]);
    else {
      onChange(row.id, nameKey, text);
      setIsEditing(false);
    }
  };
  const openPicker = () => {
    pickerOpenRef.current = true;
    setIsEditing(false);
    onFindMaster(row.id, field);
  };

  return <Popover opened={isOpen} onChange={(opened) => { if (!opened) setIsEditing(false); }} position="bottom-start" width="target" withinPortal shadow="none" offset={0} zIndex={500} transitionProps={{ duration: 0 }}>
    <Popover.Target>
      <div className={classes.itemNameSearchTarget}>
        <input
          ref={(element) => registerCellInput(row.id, nameKey, element)}
          className={`${codeClasses.cellInput} ${classes.itemCodePickerInput} ${classes.itemNameSearchInput}`}
          aria-label={field === 'material' ? '강종' : '표면'} aria-haspopup="listbox" aria-expanded={isOpen}
          data-row-id={row.id} data-field={nameKey}
          value={isEditing ? draft : row[nameKey] || ''} maxLength={100}
          disabled={disabled}
          onFocus={(event) => {
            pickerOpenRef.current = false;
            hasEditedRef.current = false;
            keyboardSelectionRef.current = false;
            onFocusCell(row.id, nameKey);
            setDraft(row[nameKey] || '');
            setTyped(false);
            setIsEditing(true);
            event.currentTarget.select();
          }}
          onBlur={() => {
            if (skipBlurCommitRef.current) { skipBlurCommitRef.current = false; return; }
            if (!hasEditedRef.current) { setIsEditing(false); return; }   // 손대지 않은 칸은 그대로
            if (!pickerOpenRef.current) commit();
          }}
          onChange={(event) => { hasEditedRef.current = true; keyboardSelectionRef.current = false; setTyped(true); setDraft(event.currentTarget.value); setActiveIndex(-1); setIsEditing(true); }}
          onPaste={onPaste}
          onKeyDown={(event) => {
            if (event.key === 'F2' || (event.key === ' ' && !hasEditedRef.current)) {
              event.preventDefault(); event.stopPropagation();
              if (!disabled) openPicker();
            } else if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && isOpen) {
              event.preventDefault(); event.stopPropagation();
              keyboardSelectionRef.current = true;
              setActiveIndex((current) => event.key === 'ArrowDown'
                ? (current + 1) % matches.length : (current - 1 + matches.length) % matches.length);
            } else if (event.key === 'Tab' && hasEditedRef.current) {
              // Tab: 고른 항목 → 후보가 하나뿐이면 그것. 못 정하면 칸을 벗어날 때처럼 확정 (정확히 같은 코드/이름이면 선택, 아니면 저장 때 코드 확인)
              const shown = isOpen ? matches : [];
              const option = keyboardSelectionRef.current && activeIndex >= 0 ? shown[activeIndex]
                : shown.length === 1 ? shown[0] : null;
              if (option) { skipBlurCommitRef.current = true; choose(option); }
            } else if (event.key === 'Enter' && isOpen) {
              event.preventDefault(); event.stopPropagation();
              const option = matches[activeIndex >= 0 ? activeIndex : 0];
              if (option) choose(option);
            } else if (event.key === 'Escape') {
              event.preventDefault(); event.stopPropagation(); setDraft(row[nameKey] || ''); setIsEditing(false); setActiveIndex(-1);
              setTyped(false); hasEditedRef.current = false;
            }
          }}
          onDoubleClick={() => { if (!disabled) openPicker(); }}
        />
      </div>
    </Popover.Target>
    <Popover.Dropdown className={itemMasterClasses.shapeSuggestions}>
      <div role="listbox" aria-label={`${field === 'material' ? '강종' : '표면'} 검색 결과`}>
        {matches.map((option, index) => <button key={option.code} type="button" role="option" aria-selected={index === activeIndex}
          className={itemMasterClasses.shapeSuggestion}
          style={index === activeIndex ? { background: 'var(--dk-bg-edf3f8, #edf3f8)' } : undefined}
          onMouseDown={(event) => event.preventDefault()} onMouseEnter={() => setActiveIndex(index)} onClick={() => choose(option)}>
          <span>{option.name}</span>
        </button>)}
      </div>
    </Popover.Dropdown>
  </Popover>;
});

const InboundDateSegments = memo(function InboundDateSegments({ row, disabled, label, onChange, onPaste, registerCellInput, onFocusCell }) {
  const inputRef = useRef(null);
  const activeSegmentRef = useRef(0);
  const segmentRanges = [[0, 4], [5, 7], [8, 10]];

  const selectSegment = (index) => {
    activeSegmentRef.current = index;
    const input = inputRef.current;
    if (!input) return;
    input.focus();
    input.setSelectionRange(...segmentRanges[index]);
  };

  const handleKeyDown = (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    if (event.key !== 'Tab') return;
    const nextIndex = activeSegmentRef.current + (event.shiftKey ? -1 : 1);
    if (nextIndex < 0 || nextIndex > 2) return;
    event.preventDefault();
    event.stopPropagation();
    selectSegment(nextIndex);
  };

  const handleDateChange = (event) => {
    const input = event.currentTarget;
    const raw = input.value;
    const digitsBeforeCaret = raw.slice(0, input.selectionStart || 0).replace(/\D/g, '').length;
    const digits = raw.replace(/\D/g, '').slice(0, 8);
    let formatted = digits;
    if (digits.length > 6) formatted = `${digits.slice(0, 4)}-${digits.slice(4, 6)}-${digits.slice(6)}`;
    else if (digits.length > 4) formatted = `${digits.slice(0, 4)}-${digits.slice(4)}`;
    else if (digits.length === 4 && activeSegmentRef.current === 0) formatted = `${digits}-`;
    else if (digits.length === 6 && activeSegmentRef.current === 1) formatted = `${digits.slice(0, 4)}-${digits.slice(4)}-`;
    const nextSegment = activeSegmentRef.current === 0 && digitsBeforeCaret >= 4 && digits.length >= 4
      ? 1
      : activeSegmentRef.current === 1 && digitsBeforeCaret >= 6 && digits.length >= 6 ? 2 : null;
    onChange(row.id, 'receptdate', formatted);
    if (nextSegment !== null) window.requestAnimationFrame(() => selectSegment(nextSegment));
  };

  return (
    <input
      ref={(element) => { inputRef.current = element; registerCellInput(row.id, 'receptdate', element); }}
      className={codeClasses.cellInput}
      aria-label={label}
      data-row-id={row.id}
      data-field="receptdate"
      type="text"
      inputMode="numeric"
      maxLength={10}
      placeholder="YYYY-MM-DD"
      value={row.receptdate || ''}
      disabled={disabled}
      onFocus={() => { onFocusCell(row.id, 'receptdate'); selectSegment(0); }}
      onClick={(event) => {
        const position = event.currentTarget.selectionStart || 0;
        selectSegment(position < 5 ? 0 : position < 8 ? 1 : 2);
      }}
      onChange={handleDateChange}
      onPaste={onPaste}
      onKeyDown={handleKeyDown}
    />
  );
});

const DetailCells = memo(function DetailCells({ row, index, selected, disabled, saved, unitOptions, onSelect, onChange, onPaste, registerCellInput, onSelectItem, onSelectCustomer, onSelectWarehouse, onSelectGeneralMaster, onFindItem, onFindCustomer, onFindMaster, onFocusCell }) {
  const displayValue = (key) => {
    if (key === 'qtyunit') return unitOptions.quantity.find((option) => option.code === resolveMasterCode('qtyunit', row.qtyunit, unitOptions))?.name || row.qtyunit || '';
    if (key === 'unit') return unitOptions.price.find((option) => option.code === resolveMasterCode('unit', row.unit || 'KG', unitOptions))?.name || row.unit || 'KG';
    if (key === 'unitamt') return formatNumericInput(amountText(totalAmountOf(row, unitOptions.price)));
    if (NUMERIC_FIELDS.has(key)) return formatNumericInput(row[key]);
    return row[key] ?? '';
  };
  const pasteHandler = (field) => (event) => {
    const text = event.clipboardData.getData('text/plain');
    if (field === 'unit' || field === 'qtyunit' || field === 'warehousecode' || field === 'warehousecodename' || field === 'customname') {
      event.preventDefault();
      onPaste(row.id, field, text);
      return;
    }
    if (text.includes('\t') || text.includes('\n')) {
      event.preventDefault();
      onPaste(row.id, field, text);
    }
  };
  return <>
    <Table.Td className={`${codeClasses.checkCol} ${saved ? classes.savedCell : ''}`} style={{ width: 42, minWidth: 42, padding: '0 3px' }}>
      <input type="checkbox" aria-label={`${row.itemcode || '매입 상세'} 선택`} checked={selected} disabled={disabled} onChange={(event) => onSelect(row.id, event.nativeEvent.shiftKey)} />
    </Table.Td>
    <Table.Td className={`${codeClasses.rowNumber} ${saved ? classes.savedCell : ''}`} style={{ width: 58, minWidth: 58 }}>{index + 1}</Table.Td>
    {DETAIL_FIELDS.map(({ key, label }) => (
      <Table.Td key={key} className={saved ? classes.savedCell : ''}>
        {saved ? (
          <span className={`${classes.savedCellText} ${NUMERIC_FIELDS.has(key) || key === 'unitamt' ? classes.savedCellNumber : ''}`} title={String(displayValue(key))}>
            {key === 'supplyamt' || key === 'vat'
              ? formatNumericInput(amountText(row[`${key}_manual`] ? row[key] : (key === 'vat' ? vatOf({ ...row, vat_manual: false }, unitOptions.price) : amountOf({ ...row, supplyamt_manual: false }, unitOptions.price))))
              : displayValue(key)}
          </span>
        ) : key === 'receptdate' ? (
          <InboundDateSegments row={row} disabled={disabled} label={label} onChange={onChange} onPaste={pasteHandler(key)} registerCellInput={registerCellInput} onFocusCell={onFocusCell} />
        ) : key === 'customname' ? (
          <CustomerNameAutocompleteCell row={row} disabled={disabled} onChange={onChange} onPaste={pasteHandler(key)}
            onSelectCustomer={onSelectCustomer} onFindCustomer={onFindCustomer} onFocusCell={onFocusCell} registerCellInput={registerCellInput} />
        ) : key === 'supplyamt' || key === 'vat' ? (
          <input
            ref={(element) => registerCellInput(row.id, key, element)}
            className={`${codeClasses.cellInput} ${classes.amountInput}`}
            aria-label={label}
            data-row-id={row.id}
            data-field={key}
            inputMode="decimal"
            value={formatNumericInput(row[`${key}_manual`] ? row[key] : amountText(key === 'vat' ? vatOf({ ...row, vat_manual: false }, unitOptions.price) : amountOf({ ...row, supplyamt_manual: false }, unitOptions.price)))}
            disabled={disabled}
            onFocus={() => onFocusCell(row.id, key)}
            onPaste={pasteHandler(key)}
            onChange={(event) => onChange(row.id, key, cleanAmountInput(event.currentTarget.value))}
          />
        ) : key === 'unitamt' ? (
          <input
            ref={(element) => registerCellInput(row.id, key, element)}
            className={`${codeClasses.cellInput} ${classes.amountInput}`}
            aria-label={label}
            data-row-id={row.id}
            data-field={key}
            value={displayValue(key)}
            readOnly
            onFocus={() => onFocusCell(row.id, key)}
          />
        ) : key === 'itemname' ? (
          <ItemNameAutocompleteCell row={row} disabled={disabled} onChange={onChange} onPaste={pasteHandler(key)}
            onSelectItem={onSelectItem} onFindItem={onFindItem} onFocusCell={onFocusCell} registerCellInput={registerCellInput} />
        ) : key === 'warehousecodename' ? (
          <WarehouseNameAutocompleteCell row={row} options={unitOptions.warehouse} disabled={disabled} onChange={onChange}
            onSelectWarehouse={onSelectWarehouse} onPaste={pasteHandler(key)} onFindMaster={onFindMaster}
            onFocusCell={onFocusCell} registerCellInput={registerCellInput} />
        ) : key === 'materialname' || key === 'surfacename' ? (
          <GeneralCodeNameAutocompleteCell row={row} field={key === 'materialname' ? 'material' : 'surface'}
            options={key === 'materialname' ? unitOptions.material : unitOptions.surface} disabled={disabled} onChange={onChange}
            onSelectMaster={onSelectGeneralMaster} onPaste={pasteHandler(key)} onFindMaster={onFindMaster}
            onFocusCell={onFocusCell} registerCellInput={registerCellInput} />
        ) : key === 'unit' || key === 'qtyunit' ? (
          <select
            ref={(element) => registerCellInput(row.id, key, element)}
            className={`${codeClasses.cellSelect} ${classes.priceUnitSelect}`}
            aria-label={label}
            data-row-id={row.id}
            data-field={key}
            value={resolveMasterCode(key, row[key] || (key === 'unit' ? 'KG' : 'EA'), unitOptions) || row[key] || (key === 'unit' ? 'KG' : 'EA')}
            disabled={disabled}
            onFocus={() => onFocusCell(row.id, key)}
            onPaste={pasteHandler(key)}
            onChange={(event) => onChange(row.id, key, event.currentTarget.value)}
          >
            {row[key] && !resolveMasterCode(key, row[key], unitOptions) && <option value={row[key]}>{inactiveUnitLabel(key, row[key], unitOptions) || row[key]}</option>}
            {(key === 'unit' ? unitOptions.price : unitOptions.quantity)
              .map((option) => <option key={option.code} value={option.code}>{option.name || option.code}</option>)}
          </select>
        ) : (
          <input
            ref={(element) => registerCellInput(row.id, key, element)}
            className={`${codeClasses.cellInput} ${NUMERIC_FIELDS.has(key) || key === 'unitamt' ? classes.numberInput : ''} ${key === 'productname' ? classes.fixedValueInput : ''} ${key === 'itemname' || key === 'warehousecodename' ? classes.autoFilledInput : ''} ${key === 'warehousecode' ? classes.itemCodePickerInput : ''}`}
            aria-label={label}
            title={key === 'warehousecode' ? `${label} - 더블클릭하여 마스터에서 선택` : undefined}
            data-row-id={row.id}
            data-field={key}
            inputMode={NUMERIC_FIELDS.has(key) ? 'decimal' : undefined}
            value={displayValue(key)}
            placeholder={row.is_new && (key === 'itemcode' || key === 'itemname') ? label : ''}
            readOnly={key === 'itemname' || key === 'warehousecodename'}
            disabled={disabled}
            onFocus={() => onFocusCell(row.id, key)}
            onDoubleClick={key === 'warehousecode' ? () => onFindMaster(row.id, key) : undefined}
            onPaste={pasteHandler(key)}
            onChange={(event) => onChange(row.id, key, NUMERIC_FIELDS.has(key) ? cleanNumericInput(event.currentTarget.value) : event.currentTarget.value)}
          />
        )}
      </Table.Td>
    ))}
  </>;
});

// 수량 합계를 수량단위별로 묶어 '10EA, 2BOX' 처럼 (소계 줄 · 하단 합계 줄 공용)
const quantityByUnit = (rows, unitOptions) => {
  const byUnit = new Map();
  rows.forEach((row) => {
    const unitCode = resolveMasterCode('qtyunit', row.qtyunit, unitOptions);
    const unit = unitOptions.quantity.find((option) => option.code === unitCode)?.name || row.qtyunit || 'EA';
    byUnit.set(unit, (byUnit.get(unit) || 0) + (Number(cleanNumericInput(row.qty)) || 0));
  });
  return [...byUnit.entries()].map(([unit, amount]) => `${amount.toLocaleString(undefined, { maximumFractionDigits: 2 })}${unit}`).join(', ');
};

// Footer totals live in their own component so the deferred re-render triggered by
// useDeferredValue only repaints this footer instead of the whole register page.
const InboundDetailSummary = memo(function InboundDetailSummary({ rows, unitOptions }) {
  const summaryRows = useDeferredValue(rows);
  const detailSubtotals = useMemo(() => summaryRows.reduce((totals, row) => {
    totals.weight += Number(cleanNumericInput(row.weight)) || 0;
    totals.amount += Number(amountOf(row, unitOptions.price)) || 0;
    totals.vat += Number(vatOf(row, unitOptions.price)) || 0;
    totals.total += Number(totalAmountOf(row, unitOptions.price)) || 0;
    return totals;
  }, { weight: 0, amount: 0, vat: 0, total: 0 }), [summaryRows, unitOptions.price]);
  const quantity = useMemo(() => quantityByUnit(summaryRows, unitOptions), [summaryRows, unitOptions]);
  // 반품 상세 하단과 같은 모양 (숫자만 굵게) · 수량은 수량단위별, 중량은 KG
  return (
    <Box className={classes.amountFooter}>
      <span>
        수량 <strong>{quantity || '0'}</strong>
        {' · '}중량 <strong>{detailSubtotals.weight.toLocaleString(undefined, { maximumFractionDigits: 2 })}KG</strong>
        {' · '}공급가 <strong>{formatAmount(detailSubtotals.amount.toFixed(2))}원</strong>
        {' · '}부가세 <strong>{formatAmount(detailSubtotals.vat.toFixed(2))}원</strong>
        {' · '}합계 <strong>{formatAmount(detailSubtotals.total.toFixed(2))}원</strong>
      </span>
    </Box>
  );
});

const InboundDetailRow = memo(function InboundDetailRow({ row, index, renderCells }) {
  return (
    <Table.Tr className={[row.is_new && codeClasses.newRow, row.is_new && classes.newRow].filter(Boolean).join(' ')}>
      {renderCells(index, row)}
    </Table.Tr>
  );
});

// Mantine <Table> hands a fresh context value to every Table.Td/Th whenever it re-renders,
// which forces all existing (memoized) rows to re-render on each row add. The table
// elements are therefore memoized and the row arrays reach the tbody through these
// contexts, so adding a row only renders the new row.
const DetailRowsContext = createContext([]);
const ExpenseRowsContext = createContext({ expenses: [], selectedExpenseSet: new Set() });

// 상세 표 맨 아래 고정 소계 줄. 행 입력이 끊기지 않도록 하단 합계와 같이 지연값으로 계산한다.
const InboundDetailSubtotalRow = memo(function InboundDetailSubtotalRow({ columns, unitOptions }) {
  const summaryRows = useDeferredValue(useContext(DetailRowsContext));
  const values = useMemo(() => {
    const base = detailSubtotalValues(summaryRows.reduce((totals, row) => {
      totals.qty += Number(cleanNumericInput(row.qty)) || 0;
      totals.weight += Number(cleanNumericInput(row.weight)) || 0;
      totals.amount += Number(amountOf(row, unitOptions.price)) || 0;
      totals.vat += Number(vatOf(row, unitOptions.price)) || 0;
      totals.total += Number(totalAmountOf(row, unitOptions.price)) || 0;
      return totals;
    }, { qty: 0, weight: 0, amount: 0, vat: 0, total: 0 }));
    // 수량은 수량단위별로 (10EA, 2BOX), 중량은 KG
    return { ...base, qty: quantityByUnit(summaryRows, unitOptions) || base.qty, weight: `${base.weight}KG` };
  }, [summaryRows, unitOptions]);
  return <DetailSubtotalRow columns={columns} values={values} split />;
});

const InboundDetailTableRows = memo(function InboundDetailTableRows({ renderCells }) {
  const rows = useContext(DetailRowsContext);
  return rows.map((row, index) => <InboundDetailRow key={row.id} row={row} index={index} renderCells={renderCells} />);
});

const InboundExpenseTableRows = memo(function InboundExpenseTableRows({
  disabled, options, getInputRef, onToggle, onChange, onOpenCustomerPicker, onSetCostPicker,
}) {
  const { expenses, selectedExpenseSet } = useContext(ExpenseRowsContext);
  if (!expenses.length) return null;
  return <Table.Tbody>{expenses.map((expense, index) => (
    <InboundExpenseRow key={expense.id} expense={expense} index={index} selected={selectedExpenseSet.has(expense.id)}
      disabled={disabled} options={options} inputRef={getInputRef(expense.id)}
      onToggle={onToggle} onChange={onChange} onOpenCustomerPicker={onOpenCustomerPicker}
      onSetCostPicker={onSetCostPicker} />
  ))}</Table.Tbody>;
});

const VirtualRow = ({ item, className, ...props }) => (
  <Table.Tr {...props} className={[className, item?.is_new && codeClasses.newRow, item?.is_new && classes.newRow].filter(Boolean).join(' ')} />
);

const DeferredHeaderTextInput = memo(function DeferredHeaderTextInput({ value, onCommit, onEditStart, disabled, maxLength, ariaLabel, title }) {
  const [draft, setDraft] = useState(value || '');
  const originalValueRef = useRef(value || '');
  const editStartedRef = useRef(false);

  return <TextInput
    aria-label={ariaLabel}
    title={title}
    value={draft}
    maxLength={maxLength}
    disabled={disabled}
    onChange={(event) => {
      const nextValue = event.currentTarget.value;
      setDraft(nextValue);
      if (!editStartedRef.current && nextValue !== originalValueRef.current) {
        editStartedRef.current = true;
        onEditStart();
      }
    }}
    onBlur={() => {
      if (draft !== (value || '')) onCommit(draft);
    }}
  />;
});

const virtuosoComponents = {
  Table: ({ style, ...props }) => <Table {...props} className={`${sharedClasses.table} ${codeClasses.codeTable}`} highlightOnHover withTableBorder withColumnBorders verticalSpacing="xs" horizontalSpacing={0} style={{ ...style, width: '100%', tableLayout: 'fixed' }} />,
  TableHead: Table.Thead,
  TableBody: Table.Tbody,
  TableRow: VirtualRow,
  TableFoot: DetailSubtotalFoot,
};

export default function InboundRegisterPage() {
  const pageActivation = usePageActivation(); // 탭에 돌아올 때마다 목록(코드·거래처)을 다시 불러온다
  const pageLayout = useContext(PageRibbonContext);
  const registerPageRibbon = pageLayout?.registerPageRibbon;
  const [receipts, setReceipts] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(15);
  const [filterInputs, setFilterInputs] = useState(createDefaultReceiptFilters);
  const [filters, setFilters] = useState(createDefaultReceiptFilters);
  const [filterOpen, setFilterOpen] = useState(true);
  const [header, setHeader] = useState(EMPTY_HEADER);
  const [rows, setRows] = useState([]);
  const detailRowsRef = useRef(rows);
  useLayoutEffect(() => { detailRowsRef.current = rows; }, [rows]);
  const [expenses, setExpenses] = useState([]);
  const expenseRowsRef = useRef(expenses);
  useLayoutEffect(() => { expenseRowsRef.current = expenses; }, [expenses]);
  const [expenseOptions, setExpenseOptions] = useState(() => activeCodeOptions(peekMaster('code-all:OTHER_COST')));
  const [expenseCostPickerId, setExpenseCostPickerId] = useState('');
  const [selectedExpenseIds, setSelectedExpenseIds] = useState([]);
  const [detailTab, setDetailTab] = useState('details');
  const [selectedReceiptno, setSelectedReceiptno] = useState('');
  const selectedReceiptnoRef = useRef('');
  useEffect(() => { selectedReceiptnoRef.current = selectedReceiptno; }, [selectedReceiptno]);
  // 다른 탭에서 매출 · 가공 · 재고이전 · 반품 · 월마감을 한 뒤 돌아오면, 열려 있는 전표의 수불 확정 · 삭제 불가 배지만 다시 읽는다
  // (입력 중인 내용 · 선택 · 스크롤은 그대로 둔다)
  // 열린 전표의 수불 확정 · 삭제 불가 배지만 다시 읽는다 ([조회] · 탭 복귀 때)
  const refreshLock = useCallback(() => {
    const receiptno = selectedReceiptnoRef.current;
    if (!receiptno) return;
    axios.get(`/api/inbound-register/receipts/${encodeURIComponent(receiptno)}`, authConfig())
      .then(({ data }) => {
        const receipt = data?.receipt;
        if (!receipt || selectedReceiptnoRef.current !== receiptno) return;
        setSubulyn(receipt.subulyn || 'N');
        setDeleteLock(receipt.delete_lock || '');
        setDeleteLockLabel(receipt.delete_lock_label || '');
        setDeleteLockDocs(receipt.delete_lock_docs || []);
      setEditLock(receipt.edit_lock || '');
      })
      .catch(() => {});
  }, []);
  usePageReactivated(refreshLock);
  const [subulyn, setSubulyn] = useState('N');
  const [deleteLock, setDeleteLock] = useState('');   // 삭제를 막는 사유 (반품 · 매출/가공/재고이전 사용 · 월마감) — 삭제 창에 띄운다
  const [deleteLockLabel, setDeleteLockLabel] = useState('');   // 같은 사유의 짧은 배지 문구
  const [deleteLockDocs, setDeleteLockDocs] = useState([]);   // 삭제를 막는 전표 [{ kind: '매출', nos: [...], count }] — 배지를 누르면 보여 준다
  const [editLock, setEditLock] = useState('');   // 담당자 칸을 잠그는 사유 (월마감 · 이 전표의 승인 대기 요청) — 서버가 담당자 수정도 막는 경우
  const [documentDirty, setDocumentDirty] = useState(false);
  const [selectedIds, setSelectedIds] = useState([]);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  // Receipt being fetched after a list click: highlighted immediately so the click gets
  // instant feedback; only the latest click's response is applied (see openReceipt).
  const [openingReceiptno, setOpeningReceiptno] = useState('');
  const openRequestRef = useRef({ id: 0, controller: null });
  const [saving, setSaving] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [columnWidths, setColumnWidths] = useState({});
  const [expenseWidths, setExpenseWidths] = useState({});   // 기타비용 표 열 너비 (끌어서 조절)
  const [receiptColumnWidths, setReceiptColumnWidths] = useState({});
  const [customerPickerOpen, setCustomerPickerOpen] = useState(false);
  const [customerPickerTarget, setCustomerPickerTarget] = useState(null);
  const [itemPickerTarget, setItemPickerTarget] = useState(null);
  const [masterPickerTarget, setMasterPickerTarget] = useState(null);
  const [receiptCustomers, setReceiptCustomers] = useState(() => peekMaster('customers:active') || []);
  const [unitOptions, setUnitOptions] = useState(cachedInboundUnitOptions);
  const virtuosoRef = useRef(null);
  const receiptTableRef = useRef(null);
  const receiptSubtotalRef = useRef(null);
  const cellInputsRef = useRef(new Map());
  const codeLookupTimersRef = useRef(new Map());
  const masterPasteErrorsRef = useRef(new Map());
  const activeCellRef = useRef(null);
  const pendingCellFocusRef = useRef(null);
  const pendingFocusIdRef = useRef('');
  const selectionAnchorRef = useRef('');
  const expenseSelectionAnchorRef = useRef('');
  const pendingExpenseFocusIdRef = useRef('');
  const expenseCostInputsRef = useRef(new Map());
  const locked = isReceiptConfirmed(subulyn);
  const readOnly = Boolean(selectedReceiptno) || locked;
  const hasManagerChanges = Boolean(selectedReceiptno) && documentDirty;
  const hasPendingChanges = useMemo(() => documentDirty || rows.some((row) => row.is_new || row.is_dirty) || expenses.some((row) => row.is_new || row.is_dirty), [documentDirty, rows, expenses]);
  useUnsavedChanges(hasPendingChanges);   // 탭 닫기 · 브라우저 닫기 전에 확인
  const requestKey = useRequestKey(!selectedReceiptno && hasPendingChanges);   // 새 전표 중복 저장 막기 (서버 request_key)
  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds]);
  const selectedExpenseSet = useMemo(() => new Set(selectedExpenseIds), [selectedExpenseIds]);
  const expenseTotals = useMemo(() => expenses.reduce((totals, row) => {
    totals.supply += Number(cleanNumericInput(row.supplyamt)) || 0;
    totals.vat += Number(cleanNumericInput(row.vat)) || 0;
    totals.total += (Number(cleanNumericInput(row.supplyamt)) || 0) + (Number(cleanNumericInput(row.vat)) || 0);
    return totals;
  }, { supply: 0, vat: 0, total: 0 }), [expenses]);
  const receiptAutoWidths = useMemo(
    () => Object.fromEntries(RECEIPT_COLUMNS.map((column) => [column.key, column.width])),
    [],
  );

  const resizeColumn = useCallback((event, key, defaultWidth, minWidth, tableWidth) => {
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = columnWidths[key] ?? defaultWidth;
    const root = event.currentTarget.closest(`.${codeClasses.tableWrap}`);
    const th = event.currentTarget.parentElement;
    let nextWidth = startWidth;
    const move = (pointerEvent) => {
      nextWidth = Math.max(minWidth, Math.min(1600, startWidth + pointerEvent.clientX - startX));
      if (th) th.style.width = `${nextWidth}px`;
      // 아래 소계 표(별도 표)의 같은 열도 끌 때 함께 움직인다
      root?.querySelectorAll(`col[data-subtotal-key="${key}"]`).forEach((col) => { col.style.width = `${nextWidth}px`; });
      root?.style.setProperty('--code-table-min-width', `${Math.max(900, tableWidth + nextWidth - startWidth)}px`);
    };
    const finish = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', finish);
      window.removeEventListener('pointercancel', finish);
      setColumnWidths((current) => ({ ...current, [key]: nextWidth }));
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', finish);
    window.addEventListener('pointercancel', finish);
  }, [columnWidths]);

  const resizeReceiptColumn = useCallback((event, key, defaultWidth, minWidth) => {
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const startWidth = receiptColumnWidths[key] ?? receiptAutoWidths[key] ?? defaultWidth;
    const tableWidth = RECEIPT_COLUMNS.reduce((sum, column) => sum + (receiptColumnWidths[column.key] ?? receiptAutoWidths[column.key] ?? column.width), 0);
    let nextWidth = startWidth;
    let animationFrame = 0;
    const applyWidth = () => {
      const nextTableWidth = tableWidth + nextWidth - startWidth;
      const tables = [
        receiptTableRef.current?.querySelector('table'),
        receiptSubtotalRef.current?.querySelector('table'),
      ].filter(Boolean);
      tables.forEach((table) => {
        const column = [...table.querySelectorAll('col[data-column-key]')]
          .find((element) => element.dataset.columnKey === key);
        if (column) column.style.width = `${nextWidth}px`;
        table.style.width = `${nextTableWidth}px`;
        table.style.minWidth = `${nextTableWidth}px`;
      });
      const scrollbarContent = receiptTableRef.current?.parentElement
        ?.querySelector(`.${classes.topReceiptHorizontalContent}`);
      if (scrollbarContent) scrollbarContent.style.width = `${nextTableWidth}px`;
    };
    const move = (pointerEvent) => {
      nextWidth = Math.max(minWidth, Math.min(1600, startWidth + pointerEvent.clientX - startX));
      if (!animationFrame) {
        animationFrame = window.requestAnimationFrame(() => {
          animationFrame = 0;
          applyWidth();
        });
      }
    };
    const finish = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', finish);
      window.removeEventListener('pointercancel', finish);
      if (animationFrame) window.cancelAnimationFrame(animationFrame);
      applyWidth();
      setReceiptColumnWidths((current) => ({ ...current, [key]: nextWidth }));
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', finish);
    window.addEventListener('pointercancel', finish);
  }, [receiptColumnWidths, receiptAutoWidths]);

  // focusReceiptno: 저장한 전표가 들어 있는 쪽으로 바로 연다 (서버가 쪽 번호를 계산)
  const loadReceipts = useCallback(async (nextPage = page, nextFilters = filters, nextPageSize = pageSize, focusReceiptno = '') => {
    setLoading(true);
    try {
      const { data } = await axios.get('/api/inbound-register/receipts', {
        ...authConfig(), params: {
          page: nextPage,
          page_size: nextPageSize,
          q: nextFilters.q || undefined,
          receiptno: nextFilters.receiptno || undefined,
          customer: nextFilters.customer || undefined,
          customcode: nextFilters.customcode || undefined,
          customname: nextFilters.customname || undefined,
          warehouse: nextFilters.warehouse || undefined,
          date_from: nextFilters.date_from || undefined,
          date_to: nextFilters.date_to || undefined,
          focus_receiptno: focusReceiptno || undefined,
        },
      });
      setReceipts(data.receipts || []);
      setTotal(data.total || 0);
      setPage(data.page || nextPage);
    } catch (error) {
      notifications.show({ title: '입고 목록 조회 실패', message: errorMessage(error), color: 'red' });
    } finally {
      setLoading(false);
    }
  }, [page, filters, pageSize]);

  const initialReceiptLoadRef = useRef(false);
  useEffect(() => {
    if (initialReceiptLoadRef.current) return;
    initialReceiptLoadRef.current = true;
    void loadReceipts(1, filters);
  }, [loadReceipts, filters]);

  // 코드 · 매입처 목록: 지난번 값(메모리 캐시)으로 화면을 바로 채우고, 서버 값으로 곧바로 바꾼다. 여러 쪽은 병렬로 받는다.
  const loadUnitOptions = useCallback((groupcode) => loadMaster(`code-all:${groupcode}`, async () => {
    const items = await fetchAllPages(async (pageNumber) => {
      const { data } = await axios.get(`/api/code-master/groups/${groupcode}/items`, {
        ...authConfig(), params: { page: pageNumber, page_size: 200, include_total: true },
      });
      return { items: data.items || [], total: data.total || 0 };
    }, 200);
    // 사용 중인 코드를 우선 (같은 코드가 겹치면 사용 중인 쪽), 사용중지 코드는 use=false 로 함께 둔다
    const uniqueOptions = new Map();
    [...items.filter((item) => item.use), ...items.filter((item) => !item.use)].forEach((item) => {
      const code = String(item.code || '').trim();
      const key = code.toLocaleUpperCase();
      if (code && !uniqueOptions.has(key)) uniqueOptions.set(key, { code, name: item.name || code, use: Boolean(item.use) });
    });
    return [...uniqueOptions.values()];
  }), []);

  const loadReceiptCustomers = useCallback(async () => {
    const customers = await loadMaster('customers:active', () => fetchAllPages(async (pageNumber) => {
      const { data } = await axios.get('/api/list', {
        ...authConfig(),
        params: { status: 'Y', page: pageNumber, page_size: 200, include_total: true },
      });
      return { items: data.data || [], total: data.total || 0 };
    }, 200));
    setReceiptCustomers(customers);
  }, []);

  useEffect(() => {
    let cancelled = false;
    Promise.all(INBOUND_CODE_GROUPS.map((groupcode) => loadUnitOptions(groupcode)))
      .then(([price, quantity, warehouse, material, surface, expensesList]) => {
        if (!cancelled) { setUnitOptions(buildInboundUnitOptions([price, quantity, warehouse, material, surface])); setExpenseOptions(activeCodeOptions(expensesList)); }
      })
      .catch((error) => {
        if (!cancelled) notifications.show({ title: '단위 코드 조회 실패', message: errorMessage(error), color: 'red' });
      });
    return () => { cancelled = true; };
  }, [loadUnitOptions, pageActivation]);

  useEffect(() => {
    void loadReceiptCustomers().catch((error) => {
      notifications.show({ title: '매입처 조회 실패', message: errorMessage(error), color: 'red' });
    });
  }, [loadReceiptCustomers, pageActivation]);

  useEffect(() => {
    const expenseId = pendingExpenseFocusIdRef.current;
    if (!expenseId) return;
    requestAnimationFrame(() => {
      expenseCostInputsRef.current.get(expenseId)?.current?.focus();
    });
    pendingExpenseFocusIdRef.current = '';
  }, [expenses.length]);

  const getExpenseCostInputRef = useCallback((id) => {
    if (!expenseCostInputsRef.current.has(id)) expenseCostInputsRef.current.set(id, { current: null });
    return expenseCostInputsRef.current.get(id);
  }, []);

  const addExpense = useCallback(() => {
    if (saving || readOnly) return;
    const expense = makeExpense();
    setExpenses((current) => [...current, expense]);
    setDocumentDirty(true);
    setDetailTab('expenses');
    pendingExpenseFocusIdRef.current = expense.id;
  }, [saving, readOnly]);

  const changeExpense = useCallback((id, key, value) => {
    if (saving || readOnly) return;
    setExpenses((current) => current.map((expense) => {
      if (expense.id !== id) return expense;
      const amountValue = key === 'supplyamt' || key === 'vat' ? cleanAmountInput(value) : value;
      const next = { ...expense, [key]: amountValue, is_dirty: !expense.is_new };
      if (key === 'supplyamt' && !expense.vat_manual) {
        const supply = Number(amountValue) || 0;
        next.vat = amountText(supply * 0.1);
      }
      if (key === 'vat') next.vat_manual = true;
      if (key === 'costcode') next.costname = expenseOptions.find((option) => option.code === value)?.name || '';
      if (key === 'customcode') next.customname = receiptCustomers.find((customer) => customer.customercode === value)?.customername || '';
      return next;
    }));
    setDocumentDirty(true);
  }, [saving, readOnly, expenseOptions, receiptCustomers]);

  const toggleExpenseSelection = useCallback((id, shiftKey = false) => {
    if (saving || readOnly) return;
    const currentExpenses = expenseRowsRef.current;
    setSelectedExpenseIds((current) => {
      const from = currentExpenses.findIndex((expense) => expense.id === expenseSelectionAnchorRef.current);
      const to = currentExpenses.findIndex((expense) => expense.id === id);
      if (shiftKey && from >= 0 && to >= 0) {
        expenseSelectionAnchorRef.current = id;
        return [...new Set([...current, ...currentExpenses.slice(Math.min(from, to), Math.max(from, to) + 1).map((expense) => expense.id)])];
      }
      expenseSelectionAnchorRef.current = id;
      return current.includes(id) ? current.filter((value) => value !== id) : [...current, id];
    });
  }, [saving, readOnly]);

  const toggleAllExpenses = useCallback((checked) => {
    if (saving || readOnly) return;
    setSelectedExpenseIds(checked ? expenseRowsRef.current.map((expense) => expense.id) : []);
    expenseSelectionAnchorRef.current = '';
  }, [saving, readOnly]);

  const removeSelectedExpenses = useCallback(() => {
    if (saving || readOnly || !selectedExpenseIds.length) return;
    const selected = new Set(selectedExpenseIds);
    const removedCount = expenses.filter((expense) => selected.has(expense.id)).length;
    setExpenses((current) => current.filter((expense) => !selected.has(expense.id)));
    setSelectedExpenseIds([]);
    expenseSelectionAnchorRef.current = '';
    setDocumentDirty(true);
    notifications.show({ title: '선택 행 제거 완료', message: `기타비용 ${removedCount}행을 제거했습니다. 저장하면 반영됩니다.`, color: 'teal' });
  }, [saving, readOnly, selectedExpenseIds, expenses]);

  // ── 기타비용 표 엑셀식 입력 ──
  // 칸(비고·거래처·비용구분)은 벗어날 때 값을 확정하므로, 값을 바꾸기 전에 먼저 포커스를 빼서 확정시키고 바꾼 뒤 다시 돌아온다.
  const expenseWrapRef = useRef(null);
  const focusExpenseCell = useCallback((index, column) => {
    requestAnimationFrame(() => {
      const input = expenseWrapRef.current?.querySelector('tbody')?.rows[index]?.cells[column]?.querySelector(EXPENSE_FOCUSABLE_INPUT);
      if (!input) return;
      input.focus();
      if (!input.readOnly) input.select?.();
    });
  }, []);

  // Ctrl+D: 체크한 행이 있으면 현재 칸 값을 그 아래 체크한 행들에, 없으면 바로 윗행 값을 현재 칸에
  const fillExpenseDown = useCallback((cell, element) => {
    if (saving || readOnly || cell.field === 'total') return;
    const list = expenseRowsRef.current;
    const selected = new Set(selectedExpenseIds);
    const useSelection = selected.size > 0;
    const sourceIndex = useSelection ? cell.index : cell.index - 1;
    const targets = useSelection
      ? new Set(list.map((expense, index) => (index > cell.index && selected.has(expense.id) ? index : -1)).filter((index) => index >= 0))
      : new Set([cell.index]);
    if (sourceIndex < 0 || !targets.size) return;
    element?.blur();
    setExpenses((current) => current.map((expense, index) => (targets.has(index) && current[sourceIndex]
      ? copyExpenseField(expense, current[sourceIndex], cell.field) : expense)));
    setDocumentDirty(true);
    focusExpenseCell(cell.index, cell.column);
    if (useSelection) notifications.show({ title: '아래로 채우기 완료', message: `기타비용 ${targets.size.toLocaleString()}개 행에 현재 칸의 값을 복사했습니다.`, color: 'teal' });
  }, [saving, readOnly, selectedExpenseIds, focusExpenseCell]);

  // Ctrl+Enter: 아래에 빈 행 · Ctrl+Shift+Enter: 현재 행 복제
  const insertExpenseBelow = useCallback((index, duplicate, element) => {
    if (saving || readOnly) return;
    if (duplicate) element?.blur();
    const fresh = makeExpense();
    setExpenses((current) => {
      const source = current[index];
      const row = duplicate && source
        ? makeExpense({
          id: fresh.id, costcode: source.costcode, costname: source.costname, supplyamt: source.supplyamt, vat: source.vat,
          vat_manual: source.vat_manual, customcode: source.customcode, customname: source.customname,
          purchaseyn: source.purchaseyn, description: source.description,
        })
        : fresh;
      const next = [...current];
      next.splice(Math.min(index + 1, next.length), 0, row);
      return next;
    });
    setDocumentDirty(true);
    pendingExpenseFocusIdRef.current = fresh.id;
  }, [saving, readOnly]);

  const handleExpenseKeyDown = useCallback((event) => {
    if (event.defaultPrevented || event.altKey || event.nativeEvent.isComposing || event.keyCode === 229) return;
    const cell = expenseCellOf(event.target);
    if (!cell) return;
    const ctrl = event.ctrlKey || event.metaKey;
    const { key } = event;
    if (ctrl && key.toLowerCase() === 'd') { event.preventDefault(); fillExpenseDown(cell, event.target); return; }
    if (ctrl && key === 'Enter') { event.preventDefault(); insertExpenseBelow(cell.index, event.shiftKey, event.target); return; }
    if (ctrl && !event.shiftKey && (key === 'ArrowUp' || key === 'ArrowDown')) {
      const count = expenseRowsRef.current.length;
      if (!count) return;
      event.preventDefault();
      focusExpenseCell(key === 'ArrowUp' ? 0 : count - 1, cell.column);
      return;
    }
    if (key === 'Enter' && !ctrl) {
      // Enter / Shift+Enter: 아래·위 행 같은 칸. 마지막 행에서 Enter 는 새 행을 붙인다.
      event.preventDefault();
      const nextIndex = cell.index + (event.shiftKey ? -1 : 1);
      if (nextIndex < 0) return;
      if (nextIndex >= expenseRowsRef.current.length) {
        if (!event.shiftKey) { event.target.blur?.(); addExpense(); }
        return;
      }
      focusExpenseCell(nextIndex, cell.column);
    }
  }, [fillExpenseDown, insertExpenseBelow, focusExpenseCell, addExpense]);

  // 엑셀 범위 붙여넣기: 현재 칸부터 오른쪽·아래로 (비용구분 · 공급가 · 부가세 · 합계(건너뜀) · 거래처 · 비고). 모자란 행은 새로 만든다.
  // 비용구분·거래처는 이름이나 코드가 정확히 하나로 맞을 때만 넣고, 못 찾으면 비워 두고 알려 준다.
  const handleExpensePasteCapture = useCallback((event) => {
    if (saving || readOnly) return;
    const text = event.clipboardData.getData('text/plain');
    if (!isMultiCellText(text)) return;   // 값 하나는 칸 기본 붙여넣기
    const cell = expenseCellOf(event.target);
    if (!cell) return;
    event.preventDefault();
    event.stopPropagation();
    const matrix = parseClipboardMatrix(text);
    if (cell.index + matrix.length > 1000) {
      notifications.show({ title: '붙여넣기 제한', message: '기타비용은 한 번에 최대 1,000행까지 입력할 수 있습니다.', color: 'orange' });
      return;
    }
    const startField = EXPENSE_GRID_FIELDS.indexOf(cell.field);
    const unresolved = [];
    const patches = matrix.map((line, offset) => {
      const patch = {};
      line.forEach((value, columnOffset) => {
        const field = EXPENSE_GRID_FIELDS[startField + columnOffset];
        const raw = String(value ?? '').trim();
        if (field === 'costname') {
          const option = findUniqueMatch(expenseOptions, raw, ['name', 'code']);
          patch.costcode = option?.code || '';
          patch.costname = option ? option.name || option.code || '' : '';
          if (raw && !option) unresolved.push(`${cell.index + offset + 1}행 비용구분: ${raw}`);
        } else if (field === 'customname') {
          const customer = findUniqueMatch(receiptCustomers, raw, ['customername', 'customercode']);
          patch.customcode = customer?.customercode || '';
          patch.customname = customer?.customername || '';
          if (raw && !customer) unresolved.push(`${cell.index + offset + 1}행 거래처: ${raw}`);
        } else if (field === 'supplyamt' || field === 'vat') patch[field] = cleanAmountInput(raw);
        else if (field === 'description') patch.description = String(value ?? '').slice(0, 500);
      });
      return patch;
    });
    event.target.blur?.();
    setExpenses((current) => {
      const next = [...current];
      patches.forEach((patch, offset) => {
        const index = cell.index + offset;
        const base = next[index] ? { ...next[index] } : makeExpense();
        Object.assign(base, patch);
        if ('vat' in patch) {
          // 부가세: 비우거나 공급가의 10% 와 같으면 자동계산, 다르면 직접 입력 (손으로 친 것과 같음)
          const autoVat = expenseAutoVat(base.supplyamt);
          base.vat_manual = patch.vat !== '' && Math.abs((Number(patch.vat) || 0) - Number(autoVat)) > 0.004;
          if (!base.vat_manual) base.vat = autoVat;
        } else if ('supplyamt' in patch && !base.vat_manual) base.vat = expenseAutoVat(base.supplyamt);
        base.is_dirty = !base.is_new;
        if (next[index]) next[index] = base;
        else next.push(base);
      });
      return next;
    });
    setDocumentDirty(true);
    focusExpenseCell(cell.index, cell.column);
    if (unresolved.length) {
      notifications.show({
        title: '코드 확인 필요',
        message: `${unresolved.slice(0, 5).join(' · ')}${unresolved.length > 5 ? ` 외 ${unresolved.length - 5}건` : ''}. 사용 중인 비용구분·거래처만 입력되어 해당 칸은 비워 두었습니다.`,
        color: 'orange',
        autoClose: 8000,
      });
    }
  }, [saving, readOnly, expenseOptions, receiptCustomers, focusExpenseCell]);

  const openCustomerPicker = useCallback((rowId) => {
    if (!readOnly && !saving) {
      setCustomerPickerTarget(rowId);
      setCustomerPickerOpen(true);
    }
  }, [readOnly, saving]);

  const selectCustomer = useCallback((customer) => {
    if (typeof customerPickerTarget === 'string' && customerPickerTarget.startsWith('expense::')) {
      const expenseId = customerPickerTarget.slice('expense::'.length);
      setExpenses((current) => current.map((expense) => expense.id === expenseId
        ? { ...expense, customcode: customer.customercode || '', customname: customer.customername || '' }
        : expense));
    } else if (customerPickerTarget === RECEIPT_HEADER_PICKER_ID) {
      const customcode = customer.customercode || '';
      const customname = customer.customername || '';
      setHeader((current) => ({ ...current, customcode, customname }));
      setRows((current) => applyReceiptHeaderToRows(current, { customcode, customname }));
    } else if (customerPickerTarget) {
      setRows((current) => current.map((row) => row.id === customerPickerTarget
        ? { ...row, customcode: customer.customercode || '', customname: customer.customername || '', is_dirty: !row.is_new }
        : row));
    } else {
      setHeader((current) => ({
        ...current,
        customcode: customer.customercode || '',
        customname: customer.customername || '',
      }));
    }
    setDocumentDirty(true);
    setCustomerPickerOpen(false);
    setCustomerPickerTarget(null);
  }, [customerPickerTarget]);

  const changeReceiptField = useCallback((key, value) => {
    if (key === 'receptdate') {
      setHeader((current) => ({ ...current, receptdate: value }));
      setRows((current) => applyReceiptHeaderToRows(current, { receptdate: value }));
    } else if (key === 'customname') {
      setHeader((current) => ({ ...current, customcode: '', customname: value }));
      setRows((current) => applyReceiptHeaderToRows(current, { customcode: '', customname: value }));
    } else if (key === 'warehousecodename') {
      const code = resolveMasterCode('warehouse', value, unitOptions);
      const selected = unitOptions.warehouse.find((option) => option.code === code);
      const warehousecode = selected?.code || '';
      const warehousecodename = selected?.name || String(value || '');
      setHeader((current) => ({ ...current, warehousecode, warehousecodename }));
      setRows((current) => applyReceiptHeaderToRows(current, { warehousecode, warehousecodename }));
    } else if (key === 'description') {
      setHeader((current) => ({ ...current, description: value }));
    } else if (key === 'manager') {
      setHeader((current) => ({ ...current, manager: value }));
    }
    setDocumentDirty(true);
  }, [unitOptions]);

  const commitReceiptManager = useCallback((value) => changeReceiptField('manager', value), [changeReceiptField]);
  const markHeaderTextEdited = useCallback(() => setDocumentDirty(true), []);

  const selectReceiptWarehouse = useCallback((id, option) => {
    if (id !== RECEIPT_HEADER_PICKER_ID) return;
    const warehousecode = option.code || '';
    const warehousecodename = option.name || '';
    setHeader((current) => ({ ...current, warehousecode, warehousecodename }));
    setRows((current) => applyReceiptHeaderToRows(current, { warehousecode, warehousecodename }));
    setDocumentDirty(true);
  }, []);

  const selectReceiptCustomer = useCallback((_id, customer) => {
    const customcode = customer.customercode || '';
    const customname = customer.customername || '';
    setHeader((current) => ({ ...current, customcode, customname }));
    setRows((current) => applyReceiptHeaderToRows(current, { customcode, customname }));
    setDocumentDirty(true);
  }, []);

  const selectCustomerForRow = useCallback((rowId, customer) => {
    setRows((current) => current.map((row) => row.id === rowId
      ? { ...row, customcode: customer.customercode || '', customname: customer.customername || '', is_dirty: !row.is_new }
      : row));
    setDocumentDirty(true);
  }, []);

  const selectItem = useCallback((rowId, item) => {
    setRows((current) => current.map((row) => row.id === rowId
      ? { ...row, itemcode: item.itemcode || '', itemname: item.itemname || '', is_dirty: !row.is_new }
      : row));
    setDocumentDirty(true);
  }, []);

  const openItemPicker = useCallback((rowId) => {
    if (!readOnly && !saving) setItemPickerTarget(rowId);
  }, [readOnly, saving]);

  const selectItemFromPicker = useCallback((item) => {
    if (itemPickerTarget) selectItem(itemPickerTarget, item);
    setItemPickerTarget(null);
  }, [itemPickerTarget, selectItem]);

  const lookupItemNames = useCallback(async (itemcodes) => {
    const codes = [...new Set(itemcodes.map((code) => String(code || '').trim()).filter(Boolean))];
    if (!codes.length) return {};
    const { data } = await axios.post('/api/item-master/items/lookup', { itemcodes: codes }, authConfig());
    return Object.fromEntries((data.items || []).map((item) => [item.itemcode, item.itemname]));
  }, []);

  const openReceipt = useCallback(async (receiptno, allowDiscard = false) => {
    if (hasPendingChanges && !allowDiscard) {
      notifications.show({ title: '저장되지 않은 변경사항', message: '현재 입고 내용을 먼저 저장해 주세요.', color: 'orange' });
      return false;
    }
    openRequestRef.current.controller?.abort();
    const controller = new AbortController();
    const requestId = openRequestRef.current.id + 1;
    openRequestRef.current = { id: requestId, controller };
    const isLatest = () => openRequestRef.current.id === requestId;
    setOpeningReceiptno(receiptno);
    setDetailLoading(true);
    try {
      const { data } = await axios.get(`/api/inbound-register/receipts/${encodeURIComponent(receiptno)}`, { ...authConfig(), signal: controller.signal });
      // A newer click (or 신규) superseded this request: drop the stale response.
      if (!isLatest()) return false;
      const receipt = data.receipt;
      setHeader({
        receiptno: receipt.receiptno || '',
        receptdate: String(receipt.receptdate || '').slice(0, 10),
        customcode: receipt.customcode || '',
        customname: receipt.customname || '',
        warehousecode: receipt.warehousecode || receipt.items?.[0]?.warehousecode || '',
        warehousecodename: receipt.warehousecodename || receipt.items?.[0]?.warehousecodename || '',
        manager: receipt.manager || '',
        description: receipt.description || '',
      });
      setRows((receipt.items || []).map((item) => {
        const detail = { ...item };
        delete detail.manager;
        return makeDetail({
          ...detail,
          receptdate: String(receipt.receptdate || item.receptdate || '').slice(0, 10),
          customcode: receipt.customcode || item.customcode || '',
          customname: receipt.customname || item.customname || '',
          warehousecode: receipt.warehousecode || item.warehousecode || '',
          warehousecodename: receipt.warehousecodename || item.warehousecodename || '',
        }, item.lineno);
      }));
      setExpenses((receipt.expenses || []).map((expense) => makeExpense({ ...expense, is_new: false, is_dirty: false })));
      setSelectedExpenseIds([]);
      expenseSelectionAnchorRef.current = '';
      setSelectedReceiptno(receipt.receiptno);
      setSubulyn(receipt.subulyn || 'N');
      setDeleteLock(receipt.delete_lock || '');
      setDeleteLockLabel(receipt.delete_lock_label || '');
      setDeleteLockDocs(receipt.delete_lock_docs || []);
        setEditLock(receipt.edit_lock || '');
      setDocumentDirty(false);
      setSelectedIds([]);
      setDetailTab('details');
      selectionAnchorRef.current = '';
      return true;
    } catch (error) {
      if (!isLatest()) return false;
      notifications.show({ title: '매입 상세 조회 실패', message: errorMessage(error), color: 'red' });
      return false;
    } finally {
      if (isLatest()) {
        openRequestRef.current.controller = null;
        setOpeningReceiptno('');
        setDetailLoading(false);
      }
    }
  }, [hasPendingChanges]);

  // Expense edits also rerender this page. Keep receipt-table callbacks stable so
  // its memoized rows are not rebuilt while the user is typing in other expenses.
  const openReceiptRef = useRef(openReceipt);
  useLayoutEffect(() => { openReceiptRef.current = openReceipt; }, [openReceipt]);
  const handleOpenReceipt = useCallback((...args) => openReceiptRef.current(...args), []);

  const createReceipt = useCallback(() => {
    if (hasPendingChanges) {
      notifications.show({ title: '저장되지 않은 변경사항', message: '현재 입고 내용을 먼저 저장해 주세요.', color: 'orange' });
      return false;
    }
    // Cancel a receipt still loading so its late response cannot overwrite the new draft.
    if (openRequestRef.current.controller) {
      openRequestRef.current.controller.abort();
      openRequestRef.current = { id: openRequestRef.current.id + 1, controller: null };
      setOpeningReceiptno('');
      setDetailLoading(false);
    }
    setHeader({ ...EMPTY_HEADER, receptdate: localDate() });
    setRows([]);
    setExpenses([]);
    setSelectedExpenseIds([]);
    expenseSelectionAnchorRef.current = '';
    setSelectedReceiptno('');
    setSubulyn('N');
    setDeleteLock(''); setDeleteLockLabel(''); setDeleteLockDocs([]); setEditLock('');
    setDocumentDirty(false);
    setSelectedIds([]);
    setDetailTab('details');
    selectionAnchorRef.current = '';
    return true;
  }, [hasPendingChanges]);

  useEffect(() => {
    if (!pendingFocusIdRef.current) return;
    // Both add and copy append their new row, so avoid scanning the full detail array.
    const rowIndex = rows.length - 1;
    // For virtualized rows, scroll first; registerCellInput applies the pending
    // focus when the target cell mounts. Regular table rows focus in their ref callback.
    if (rowIndex >= 100) requestAnimationFrame(() => virtuosoRef.current?.scrollToIndex({ index: rowIndex, align: 'end', behavior: 'auto' }));
    pendingFocusIdRef.current = '';
  }, [rows.length]);

  // ── 셀 범위 선택 (Shift+방향키 · Shift+클릭). 포커스는 시작 칸에 두고 범위만 칠한다 (다시 그리기 없이 DOM 클래스로) ──
  // rangeRef: { anchorId, anchorColumn, focusId, focusColumn } — 열 번호는 DETAIL_FIELDS 순서
  const rangeRef = useRef(null);
  const paintedCellsRef = useRef(new Set());
  const paintFrameRef = useRef(0);
  const cellByElementRef = useRef(new WeakMap());
  const getRangeBounds = useCallback(() => {
    const range = rangeRef.current;
    if (!range) return null;
    const currentRows = detailRowsRef.current;
    const anchorIndex = currentRows.findIndex((row) => row.id === range.anchorId);
    const focusIndex = range.focusId === range.anchorId ? anchorIndex : currentRows.findIndex((row) => row.id === range.focusId);
    if (anchorIndex < 0 || focusIndex < 0) return null;
    return {
      top: Math.min(anchorIndex, focusIndex), bottom: Math.max(anchorIndex, focusIndex),
      left: Math.min(range.anchorColumn, range.focusColumn), right: Math.max(range.anchorColumn, range.focusColumn),
      focusIndex,
    };
  }, []);
  const isMultiCellRange = useCallback((bounds = getRangeBounds()) => Boolean(bounds && (bounds.top !== bounds.bottom || bounds.left !== bounds.right)), [getRangeBounds]);
  const paintRange = useCallback(() => {
    paintFrameRef.current = 0;
    paintedCellsRef.current.forEach((cell) => cell.classList.remove(classes.rangeCell));
    paintedCellsRef.current.clear();
    const bounds = getRangeBounds();
    if (!isMultiCellRange(bounds)) return;
    const currentRows = detailRowsRef.current;
    for (let rowIndex = bounds.top; rowIndex <= bounds.bottom; rowIndex += 1) {
      for (let column = bounds.left; column <= bounds.right; column += 1) {
        const cell = cellInputsRef.current.get(`${currentRows[rowIndex].id}:${DETAIL_FIELDS[column].key}`)?.closest('td');
        if (cell) { cell.classList.add(classes.rangeCell); paintedCellsRef.current.add(cell); }
      }
    }
  }, [getRangeBounds, isMultiCellRange]);
  const schedulePaintRange = useCallback(() => {
    if (!paintFrameRef.current) paintFrameRef.current = requestAnimationFrame(paintRange);
  }, [paintRange]);
  const clearRange = useCallback(() => {
    if (!rangeRef.current && !paintedCellsRef.current.size) return;
    rangeRef.current = null;
    paintRange();
  }, [paintRange]);
  useEffect(() => { if (rangeRef.current) schedulePaintRange(); }, [rows, schedulePaintRange]);
  useEffect(() => () => { if (paintFrameRef.current) cancelAnimationFrame(paintFrameRef.current); }, []);

  const registerCellInput = useCallback((id, field, element) => {
    const key = `${id}:${field}`;
    if (element) {
      cellByElementRef.current.set(element, { id, field });
      if (rangeRef.current) schedulePaintRange();   // 가상 스크롤로 새로 그려진 칸도 범위 색을 입힌다
      cellInputsRef.current.set(key, element);
      if (pendingCellFocusRef.current?.key === key) {
        element.focus();
        pendingCellFocusRef.current = null;
      }
    } else cellInputsRef.current.delete(key);
  }, [schedulePaintRange]);

  const changeDetail = useCallback((id, key, value) => {
    if (key === 'itemname') {
      setRows((current) => current.map((row) => row.id === id
        ? { ...row, itemcode: '', itemname: value, is_dirty: !row.is_new }
        : row));
      setDocumentDirty(true);
      return;
    }
    if (key === 'customname') {
      setRows((current) => current.map((row) => row.id === id
        ? { ...row, customcode: '', customname: value, is_dirty: !row.is_new }
        : row));
      setDocumentDirty(true);
      return;
    }
    if (key === 'unit' || key === 'qtyunit') {
      masterPasteErrorsRef.current.delete(masterPasteErrorKey(id, key));
      const normalizedValue = resolveMasterCode(key, value, unitOptions) || value;
      setRows((current) => current.map((row) => row.id === id
        ? key === 'unit'
          ? { ...row, unit: normalizedValue, supplyamt: '', vat: '', supplyamt_manual: false, vat_manual: false, is_dirty: !row.is_new }
          : { ...row, [key]: normalizedValue, is_dirty: !row.is_new }
        : row));
      setDocumentDirty(true);
      return;
    }
    if (key === 'warehousecodename') {
      masterPasteErrorsRef.current.delete(masterPasteErrorKey(id, 'warehouse'));
      const normalizedValue = resolveMasterCode('warehouse', value, unitOptions);
      const option = unitOptions.warehouse.find((item) => item.code === normalizedValue);
      setRows((current) => current.map((row) => row.id === id
        ? { ...row, warehousecode: option?.code || '', warehousecodename: option?.name || String(value || ''), is_dirty: !row.is_new }
        : row));
      setDocumentDirty(true);
      return;
    }
    if (key === 'materialname' || key === 'surfacename') {
      const field = key === 'materialname' ? 'material' : 'surface';
      const codeKey = field === 'material' ? 'materialcode' : 'surfacecode';
      const nameKey = key;
      const code = resolveMasterCode(field, value, unitOptions);
      const options = field === 'material' ? unitOptions.material : unitOptions.surface;
      const option = options.find((item) => item.code === code);
      setRows((current) => current.map((row) => row.id === id
        ? { ...row, [codeKey]: option?.code || '', [nameKey]: option?.name || String(value || ''), is_dirty: !row.is_new }
        : row));
      setDocumentDirty(true);
      return;
    }
    if (key === 'supplyamt' || key === 'vat') {
      setRows((current) => current.map((row) => row.id === id
        ? { ...row, [key]: value, [`${key}_manual`]: true, is_dirty: !row.is_new }
        : row));
      setDocumentDirty(true);
      return;
    }
    if (key === 'unitprice') {
      setRows((current) => current.map((row) => row.id === id
        ? { ...row, unitprice: value, supplyamt: '', vat: '', supplyamt_manual: false, vat_manual: false, is_dirty: !row.is_new }
        : row));
      setDocumentDirty(true);
      return;
    }
    if (key !== 'itemcode') {
      setRows((current) => current.map((row) => row.id === id ? { ...row, [key]: value, is_dirty: !row.is_new } : row));
      setDocumentDirty(true);
      return;
    }

    const code = String(value || '').trim();
    setRows((current) => current.map((row) => row.id === id
      ? { ...row, itemcode: value, itemname: '', is_dirty: !row.is_new }
      : row));
    setDocumentDirty(true);
    const previousTimer = codeLookupTimersRef.current.get(id);
    if (previousTimer) clearTimeout(previousTimer);
    if (!code) { codeLookupTimersRef.current.delete(id); return; }

    const timer = setTimeout(async () => {
      codeLookupTimersRef.current.delete(id);
      try {
        const matches = await lookupItemNames([code]);
        const itemname = matches[code];
        if (!itemname) return;
        setRows((current) => current.map((row) => row.id === id && String(row.itemcode || '').trim() === code
          ? { ...row, itemname, is_dirty: !row.is_new }
          : row));
      } catch {
        // A code that is not in this company's item master stays blank for correction.
      }
    }, 180);
    codeLookupTimersRef.current.set(id, timer);
  }, [lookupItemNames, unitOptions]);

  const setActiveCell = useCallback((id, field) => {
    const previous = activeCellRef.current;
    activeCellRef.current = { id, field };
    if (previous?.id !== id || previous?.field !== field) clearRange();
  }, [clearRange]);

  // Ctrl+D 아래로 채우기 (엑셀과 같음)
  //  - 셀 범위가 여러 행이면: 범위 맨 윗행 값을 범위 안 아래 행들에 (열마다)
  //  - 체크한 행이 있으면: 현재 칸 값을 그 아래 체크한 행들에
  //  - 그 밖에는: 바로 윗행 값을 현재 칸에
  const fillDown = useCallback(() => {
    const activeCell = activeCellRef.current;
    if (!activeCell || readOnly || saving) return;
    const bounds = getRangeBounds();
    const activeIndex = rows.findIndex((row) => row.id === activeCell.id);
    if (activeIndex < 0) return;
    let sourceRow;
    let targetRows;
    let fields;
    let mode;
    if (bounds && bounds.bottom > bounds.top) {
      mode = 'range';
      sourceRow = rows[bounds.top];
      targetRows = rows.slice(bounds.top + 1, bounds.bottom + 1);
      fields = DETAIL_FIELDS.slice(bounds.left, bounds.right + 1).map(({ key }) => key);
    } else if (selectedIds.length) {
      mode = 'selected';
      sourceRow = rows[activeIndex];
      targetRows = rows.filter((row, index) => index > activeIndex && selectedSet.has(row.id));
      fields = bounds ? DETAIL_FIELDS.slice(bounds.left, bounds.right + 1).map(({ key }) => key) : [activeCell.field];
    } else {
      mode = 'above';
      sourceRow = rows[activeIndex - 1];
      targetRows = [rows[activeIndex]];
      fields = bounds ? DETAIL_FIELDS.slice(bounds.left, bounds.right + 1).map(({ key }) => key) : [activeCell.field];
    }
    fields = orderFillFields(fields.filter((field) => field !== 'unitamt' && DETAIL_FIELD_INDEX[field] !== undefined));
    if (!sourceRow || !targetRows.length || !fields.length) return;
    const pasteErrors = masterPasteErrorsRef.current;
    const updates = new Map(targetRows.map((row) => {
      const target = { ...row };
      fields.forEach((field) => copyDetailField(target, sourceRow, field, pasteErrors));
      target.is_dirty = !target.is_new;
      return [row.id, target];
    }));
    setRows((current) => current.map((row) => updates.get(row.id) || row));
    setDocumentDirty(true);
    if (mode !== 'above') {
      notifications.show({
        title: '아래로 채우기 완료',
        message: `${targetRows.length.toLocaleString()}개 행에 ${mode === 'range' ? '범위 맨 윗행' : '현재 칸'}의 값을 복사했습니다.`,
        color: 'teal',
      });
    }
  }, [readOnly, saving, selectedIds.length, rows, selectedSet, getRangeBounds]);

  // 범위 지우기 (Delete · 잘라내기). 단가기준·수량단위(기본값 있는 목록)와 합계금액은 그대로 둔다.
  const clearRangeCells = useCallback(() => {
    if (readOnly || saving) return;
    const bounds = getRangeBounds();
    if (!bounds) return;
    const fields = DETAIL_FIELDS.slice(bounds.left, bounds.right + 1).map(({ key }) => key);
    const targetIds = new Set(rows.slice(bounds.top, bounds.bottom + 1).map((row) => row.id));
    const pasteErrors = masterPasteErrorsRef.current;
    setRows((current) => current.map((row) => {
      if (!targetIds.has(row.id)) return row;
      const target = { ...row };
      fields.forEach((field) => clearDetailField(target, field, pasteErrors));
      target.is_dirty = !target.is_new;
      return target;
    }));
    setDocumentDirty(true);
  }, [readOnly, saving, rows, getRangeBounds]);

  const rangeCopyText = useCallback(() => {
    const bounds = getRangeBounds();
    if (!bounds) return '';
    return rows.slice(bounds.top, bounds.bottom + 1)
      .map((row) => DETAIL_FIELDS.slice(bounds.left, bounds.right + 1).map(({ key }) => detailCopyText(row, key, unitOptions)).join('\t'))
      .join('\n');
  }, [rows, unitOptions, getRangeBounds]);

  // 새 상세 행: 추가 버튼과 같은 값(매입일자·매입처·창고)으로 만든다
  const newDetailRow = useCallback(() => makeDetail({
    receptdate: header.receptdate, customcode: header.customcode, customname: header.customname,
    warehousecode: header.warehousecode, warehousecodename: header.warehousecodename,
  }), [header]);
  // 행 삽입 (Ctrl+Enter: 빈 행 · Ctrl+Shift+Enter: 현재 행 복제). 현재 행 바로 아래에 넣고 같은 칸으로 간다.
  const insertDetailBelow = useCallback((rowId, field, duplicate) => {
    if (readOnly || saving) return;
    const index = rows.findIndex((row) => row.id === rowId);
    if (index < 0) return;
    const row = duplicate
      ? makeDetail(Object.fromEntries(Object.entries(rows[index]).filter(([key]) => !['id', 'lineno', 'is_new', 'is_dirty'].includes(key))))
      : newDetailRow();
    pendingCellFocusRef.current = { key: `${row.id}:${field}` };
    setRows((current) => {
      const position = current.findIndex((item) => item.id === rowId);
      const next = [...current];
      next.splice(position < 0 ? next.length : position + 1, 0, row);
      return next;
    });
    setDocumentDirty(true);
    if (index + 1 >= 100) requestAnimationFrame(() => virtuosoRef.current?.scrollToIndex({ index: index + 1, align: 'center', behavior: 'auto' }));
  }, [readOnly, saving, rows, newDetailRow]);
  // 마지막 행에서 Enter: 새 행을 붙이고 같은 칸으로 간다
  const appendDetailRow = useCallback((field) => {
    if (readOnly || saving) return;
    const row = newDetailRow();
    pendingFocusIdRef.current = row.id;
    pendingCellFocusRef.current = { key: `${row.id}:${field}` };
    setRows((current) => [...current, row]);
    setDocumentDirty(true);
  }, [readOnly, saving, newDetailRow]);

  const focusGridCell = useCallback((rowId, field) => {
    const cellKey = `${rowId}:${field}`;
    const input = cellInputsRef.current.get(cellKey);
    if (input) {
      input.focus();
      return;
    }
    const rowIndex = rows.findIndex((row) => row.id === rowId);
    if (rowIndex < 0) return;
    pendingCellFocusRef.current = { key: cellKey };
    virtuosoRef.current?.scrollToIndex({ index: rowIndex, align: 'center', behavior: 'auto' });
  }, [rows]);

  const moveGridCell = useCallback((rowId, field, rowDelta, columnDelta) => {
    const rowIndex = rows.findIndex((row) => row.id === rowId);
    if (rowIndex < 0) return false;
    let columnIndex = NAVIGABLE_FIELDS.indexOf(field);
    if (columnIndex < 0) {
      const fieldPosition = DETAIL_FIELDS.findIndex((item) => item.key === field);
      columnIndex = NAVIGABLE_FIELDS.findIndex((key) => DETAIL_FIELDS.findIndex((item) => item.key === key) > fieldPosition);
      if (columnIndex < 0) columnIndex = NAVIGABLE_FIELDS.length - 1;
    }
    let nextRow = rowIndex + rowDelta;
    let nextColumn = columnIndex + columnDelta;
    if (nextColumn < 0) { nextRow -= 1; nextColumn = NAVIGABLE_FIELDS.length - 1; }
    if (nextColumn >= NAVIGABLE_FIELDS.length) { nextRow += 1; nextColumn = 0; }
    if (nextRow < 0 || nextRow >= rows.length) return false;
    focusGridCell(rows[nextRow].id, NAVIGABLE_FIELDS[nextColumn]);
    return true;
  }, [rows, focusGridCell]);

  // 엑셀식 단축키 — 칸 자체 처리(자동완성 목록 등)보다 먼저 받는다
  const handleTableKeyDownCapture = useCallback((event) => {
    if (event.nativeEvent.isComposing || event.keyCode === 229 || event.altKey) return;
    const activeCell = activeCellRef.current;
    if (!activeCell || !cellInputsRef.current.has(`${activeCell.id}:${activeCell.field}`)) return;
    const ctrl = event.ctrlKey || event.metaKey;
    const { key } = event;
    const arrow = key === 'ArrowUp' || key === 'ArrowDown' || key === 'ArrowLeft' || key === 'ArrowRight';
    const stop = () => { event.preventDefault(); event.stopPropagation(); };

    if (event.shiftKey && !ctrl && arrow) {
      // 좌/우는 글자 안에서 커서가 움직일 수 있으면 글자 선택으로 둔다 (이미 범위가 있거나 글자 끝·전체 선택일 때만 범위 확장)
      const target = event.target;
      if ((key === 'ArrowLeft' || key === 'ArrowRight') && !isMultiCellRange() && target instanceof HTMLInputElement && !target.readOnly && target.selectionStart !== null) {
        const { selectionStart: start, selectionEnd: end, value } = target;
        const allSelected = start === 0 && end === value.length;
        if (!allSelected && (key === 'ArrowLeft' ? start !== 0 : end !== value.length)) return;
      }
      const currentRows = detailRowsRef.current;
      const range = rangeRef.current || { anchorId: activeCell.id, anchorColumn: DETAIL_FIELD_INDEX[activeCell.field], focusId: activeCell.id, focusColumn: DETAIL_FIELD_INDEX[activeCell.field] };
      if (range.anchorColumn === undefined) return;
      const focusIndex = currentRows.findIndex((row) => row.id === range.focusId);
      if (focusIndex < 0) return;
      const nextIndex = Math.max(0, Math.min(currentRows.length - 1, focusIndex + (key === 'ArrowDown' ? 1 : key === 'ArrowUp' ? -1 : 0)));
      const nextColumn = Math.max(0, Math.min(DETAIL_FIELDS.length - 1, range.focusColumn + (key === 'ArrowRight' ? 1 : key === 'ArrowLeft' ? -1 : 0)));
      stop();
      rangeRef.current = { ...range, focusId: currentRows[nextIndex].id, focusColumn: nextColumn };
      paintRange();
      const focusCell = cellInputsRef.current.get(`${currentRows[nextIndex].id}:${DETAIL_FIELDS[nextColumn].key}`)?.closest('td');
      if (focusCell) focusCell.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      else virtuosoRef.current?.scrollToIndex({ index: nextIndex, align: 'center', behavior: 'auto' });
      return;
    }
    if (ctrl && !event.shiftKey && (key === 'ArrowUp' || key === 'ArrowDown')) {
      // Ctrl+위/아래: 맨 처음 / 마지막 행으로
      const currentRows = detailRowsRef.current;
      if (!currentRows.length) return;
      stop();
      focusGridCell(currentRows[key === 'ArrowUp' ? 0 : currentRows.length - 1].id, activeCell.field);
      return;
    }
    if (ctrl && key.toLowerCase() === 'd') { stop(); fillDown(); return; }
    if (ctrl && key === 'Enter') { stop(); insertDetailBelow(activeCell.id, activeCell.field, event.shiftKey); return; }
    if (key === 'Delete' && !ctrl && isMultiCellRange()) { stop(); clearRangeCells(); return; }
    if (key === 'Escape' && rangeRef.current) clearRange();   // 칸의 Esc(입력 취소)도 그대로 동작
  }, [isMultiCellRange, paintRange, focusGridCell, fillDown, insertDetailBelow, clearRangeCells, clearRange]);

  // Shift+클릭: 현재 칸부터 클릭한 칸까지 범위 선택 (포커스는 그대로). 그냥 클릭하면 범위를 푼다.
  const handleTableMouseDownCapture = useCallback((event) => {
    const element = event.target instanceof Element ? event.target.closest('input, select') : null;
    const cell = element ? cellByElementRef.current.get(element) : null;
    if (!event.shiftKey || !cell) { if (rangeRef.current) clearRange(); return; }
    const activeCell = activeCellRef.current;
    if (!activeCell || !cellInputsRef.current.has(`${activeCell.id}:${activeCell.field}`)) return;
    const anchorColumn = DETAIL_FIELD_INDEX[activeCell.field];
    const focusColumn = DETAIL_FIELD_INDEX[cell.field];
    if (anchorColumn === undefined || focusColumn === undefined) return;
    event.preventDefault();
    rangeRef.current = { anchorId: rangeRef.current?.anchorId || activeCell.id, anchorColumn: rangeRef.current?.anchorColumn ?? anchorColumn, focusId: cell.id, focusColumn };
    paintRange();
  }, [clearRange, paintRange]);

  // 범위 복사·잘라내기: 엑셀에 그대로 붙일 수 있는 탭 구분 글자
  const handleTableCopyCapture = useCallback((event) => {
    if (!isMultiCellRange()) return;
    event.preventDefault();
    event.clipboardData.setData('text/plain', rangeCopyText());
  }, [isMultiCellRange, rangeCopyText]);
  const handleTableCutCapture = useCallback((event) => {
    if (!isMultiCellRange()) return;
    event.preventDefault();
    event.clipboardData.setData('text/plain', rangeCopyText());
    clearRangeCells();
  }, [isMultiCellRange, rangeCopyText, clearRangeCells]);

  const handleTableKeyDown = useCallback((event) => {
    const target = event.target instanceof HTMLInputElement ? event.target : null;
    const activeCell = target?.dataset.rowId && target?.dataset.field
      ? { id: target.dataset.rowId, field: target.dataset.field }
      : activeCellRef.current;
    if (!activeCell) return;

    let rowDelta = 0;
    let columnDelta = 0;
    if (event.key === 'Enter') rowDelta = event.shiftKey ? -1 : 1;
    else if (event.key === 'Tab') columnDelta = event.shiftKey ? -1 : 1;
    else if (event.key === 'ArrowDown') rowDelta = 1;
    else if (event.key === 'ArrowUp') rowDelta = -1;
    else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      const atInput = target && target.selectionStart !== null;
      const hasSelection = atInput && target.selectionStart !== target.selectionEnd;
      const atBoundary = !atInput || target.readOnly || hasSelection
        ? !hasSelection
        : event.key === 'ArrowLeft' ? target.selectionStart === 0 : target.selectionEnd === target.value.length;
      if (!atBoundary) return;
      columnDelta = event.key === 'ArrowLeft' ? -1 : 1;
    } else return;

    if (moveGridCell(activeCell.id, activeCell.field, rowDelta, columnDelta)) event.preventDefault();
    else if (event.key === 'Enter' && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey
      && !event.nativeEvent.isComposing && detailRowsRef.current.at(-1)?.id === activeCell.id) {
      // 마지막 행에서 Enter: 새 행을 이어 붙인다 (엑셀처럼 계속 입력)
      event.preventDefault();
      appendDetailRow(activeCell.field);
    }
  }, [moveGridCell, appendDetailRow]);

  const selectMasterOption = useCallback((option) => {
    if (!masterPickerTarget) return;
    if (masterPickerTarget.id === RECEIPT_HEADER_PICKER_ID && masterPickerTarget.field === 'warehousecodename') {
      selectReceiptWarehouse(masterPickerTarget.id, option);
      setMasterPickerTarget(null);
      return;
    }
    if (masterPickerTarget.field === 'material' || masterPickerTarget.field === 'surface') {
      const field = masterPickerTarget.field;
      const codeKey = field === 'material' ? 'materialcode' : 'surfacecode';
      const nameKey = field === 'material' ? 'materialname' : 'surfacename';
      setRows((current) => current.map((row) => row.id === masterPickerTarget.id
        ? { ...row, [codeKey]: option.code || '', [nameKey]: option.name || '', is_dirty: !row.is_new }
        : row));
      setDocumentDirty(true);
    } else changeDetail(masterPickerTarget.id, masterPickerTarget.field, option.code);
    setMasterPickerTarget(null);
  }, [masterPickerTarget, changeDetail, selectReceiptWarehouse]);

  const selectWarehouse = useCallback((id, option) => {
    setRows((current) => current.map((row) => row.id === id
      ? { ...row, warehousecode: option.code || '', warehousecodename: option.name || '', is_dirty: !row.is_new }
      : row));
    masterPasteErrorsRef.current.delete(masterPasteErrorKey(id, 'warehouse'));
    setDocumentDirty(true);
  }, []);

  const selectGeneralMaster = useCallback((id, field, option) => {
    const codeKey = field === 'material' ? 'materialcode' : 'surfacecode';
    const nameKey = field === 'material' ? 'materialname' : 'surfacename';
    setRows((current) => current.map((row) => row.id === id
      ? { ...row, [codeKey]: option.code || '', [nameKey]: option.name || '', is_dirty: !row.is_new }
      : row));
    setDocumentDirty(true);
  }, []);

  const openMasterPicker = useCallback((id, field) => {
    if (field !== 'unit' && !readOnly && !saving) setMasterPickerTarget({ id, field });
  }, [readOnly, saving]);

  const addDetail = useCallback(() => {
    if (saving) return;
    const startingNewReceipt = Boolean(selectedReceiptno);
    if (startingNewReceipt && !createReceipt()) return;
    if (readOnly && !startingNewReceipt) return;
    const receiptValues = startingNewReceipt ? { ...EMPTY_HEADER, receptdate: localDate() } : header;
    const row = makeDetail({
      receptdate: receiptValues.receptdate,
      customcode: receiptValues.customcode,
      customname: receiptValues.customname,
      warehousecode: receiptValues.warehousecode,
      warehousecodename: receiptValues.warehousecodename,
    });
    pendingFocusIdRef.current = row.id;
    pendingCellFocusRef.current = { key: `${row.id}:productname` };
    setRows((current) => startingNewReceipt ? [row] : [...current, row]);
    if (startingNewReceipt) { setExpenses([]); setSelectedExpenseIds([]); expenseSelectionAnchorRef.current = ''; setDetailTab('details'); }
    setDocumentDirty(true);
    selectionAnchorRef.current = '';
  }, [saving, selectedReceiptno, createReceipt, readOnly, header]);

  const handleAddAction = useCallback(() => {
    if (selectedReceiptno) { addDetail(); return; }
    if (detailTab === 'expenses') addExpense();
    else addDetail();
  }, [selectedReceiptno, detailTab, addExpense, addDetail]);

  const toggleSelection = useCallback((id, shiftKey = false) => {
    const currentRows = detailRowsRef.current;
    setSelectedIds((current) => {
      const from = currentRows.findIndex((row) => row.id === selectionAnchorRef.current);
      const to = currentRows.findIndex((row) => row.id === id);
      if (shiftKey && from >= 0 && to >= 0) {
        selectionAnchorRef.current = id;
        return [...new Set([...current, ...currentRows.slice(Math.min(from, to), Math.max(from, to) + 1).map((row) => row.id)])];
      }
      selectionAnchorRef.current = id;
      return current.includes(id) ? current.filter((value) => value !== id) : [...current, id];
    });
  }, []);
  const toggleAll = useCallback((checked) => {
    setSelectedIds(checked ? detailRowsRef.current.map((row) => row.id) : []);
    selectionAnchorRef.current = '';
  }, []);

  const pasteRange = useCallback((startId, startField, pastedText) => {
    const matrix = pastedText.replace(/\r/g, '').split('\n').filter((line, index, all) => line || index < all.length - 1).map((line) => line.split('\t'));
    // startId 가 없으면 빈 표에 처음부터 붙여넣는다 (모든 행을 새로 만든다)
    const startIndex = startId == null && !rows.length ? 0 : rows.findIndex((row) => row.id === startId);
    const fieldIndex = EDITABLE_FIELDS.indexOf(startField);
    if (startIndex < 0 || fieldIndex < 0 || readOnly) return;
    if (startIndex + matrix.length > 10000) {
      notifications.show({ title: '붙여넣기 제한', message: '한 번에 최대 10,000행까지 입력할 수 있습니다.', color: 'orange' });
      return;
    }
    const next = [...rows];
    const append = [];
    const codeLookups = [];
    const itemNameLookups = [];
    matrix.forEach((line, offset) => {
        const target = next[startIndex + offset] ? { ...next[startIndex + offset] } : makeDetail();
        line.forEach((value, columnOffset) => {
          const key = EDITABLE_FIELDS[fieldIndex + columnOffset];
          if (key === 'itemcode') {
            target.itemcode = value;
            target.itemname = '';
            codeLookups.push({ id: target.id, code: String(value || '').trim() });
            const previousTimer = codeLookupTimersRef.current.get(target.id);
            if (previousTimer) clearTimeout(previousTimer);
            codeLookupTimersRef.current.delete(target.id);
          } else if (key === 'itemname') {
            const itemname = String(value || '').trim();
            target.itemcode = '';
            target.itemname = itemname;
            if (itemname) itemNameLookups.push({ id: target.id, itemname });
          } else if (key === 'unit') {
            const code = resolveMasterCode('unit', value, unitOptions);
            const rawValue = String(value ?? '').trim();
            target.unit = rawValue && !code ? '' : (code || rawValue);
            target.supplyamt = '';
            target.vat = '';
            target.supplyamt_manual = false;
            target.vat_manual = false;
            if (rawValue && !code) masterPasteErrorsRef.current.set(masterPasteErrorKey(target.id, 'unit'), rawValue);
            else masterPasteErrorsRef.current.delete(masterPasteErrorKey(target.id, 'unit'));
          } else if (key === 'materialname' || key === 'surfacename') {
            const masterField = key === 'materialname' ? 'material' : 'surface';
            const code = resolveMasterCode(masterField, value, unitOptions);
            const rawValue = String(value ?? '').trim();
            const option = (masterField === 'material' ? unitOptions.material : unitOptions.surface).find((item) => item.code === code);
            const codeKey = masterField === 'material' ? 'materialcode' : 'surfacecode';
            target[codeKey] = option?.code || '';
            target[key] = option?.name || rawValue;
            if (rawValue && !option) masterPasteErrorsRef.current.set(masterPasteErrorKey(target.id, masterField), rawValue);
            else masterPasteErrorsRef.current.delete(masterPasteErrorKey(target.id, masterField));
          } else if (key === 'qtyunit' || key === 'warehousecode' || key === 'warehousecodename') {
            const masterField = key === 'warehousecode' || key === 'warehousecodename' ? 'warehouse' : key;
            const errorField = masterField === 'warehouse' ? 'warehouse' : key;
            const code = resolveMasterCode(masterField, value, unitOptions);
            const rawValue = String(value ?? '').trim();
            if (rawValue && !code) {
              if (masterField === 'warehouse') {
                target.warehousecode = '';
                target.warehousecodename = '';
              } else target[key] = '';
              masterPasteErrorsRef.current.set(masterPasteErrorKey(target.id, errorField), rawValue);
            } else if (masterField === 'warehouse' && key === 'warehousecodename' && !rawValue) {
              // The warehouse name is derived from the code; a blank copied name must not erase a valid code.
            } else if (masterField === 'warehouse') {
              const option = unitOptions.warehouse.find((item) => item.code === code);
              target.warehousecode = code;
              target.warehousecodename = option?.name || '';
              masterPasteErrorsRef.current.delete(masterPasteErrorKey(target.id, errorField));
            } else {
              target[key] = code;
              masterPasteErrorsRef.current.delete(masterPasteErrorKey(target.id, errorField));
            }
          } else if (key && key !== 'unitamt') {
            target[key] = key === 'supplyamt' || key === 'vat' ? cleanAmountInput(value) : NUMERIC_FIELDS.has(key) ? cleanNumericInput(value) : value;
            if (key === 'supplyamt' || key === 'vat') target[`${key}_manual`] = true;
            if (key === 'unitprice') {
              target.supplyamt = '';
              target.vat = '';
              target.supplyamt_manual = false;
              target.vat_manual = false;
            }
          }
        });
        target.is_dirty = !target.is_new;
        if (next[startIndex + offset]) next[startIndex + offset] = target;
        else append.push(target);
    });
    setRows([...next, ...append]);
    setDocumentDirty(true);
    const codes = codeLookups.map(({ code }) => code);
    if (codes.some(Boolean)) {
      lookupItemNames(codes).then((matches) => {
        const namesByCode = new Map(Object.entries(matches).map(([code, name]) => [code.toLocaleLowerCase(), name]));
        const lookupsById = new Map(codeLookups.map((entry) => [entry.id, entry]));
        setRows((current) => current.map((row) => {
          const requested = lookupsById.get(row.id);
          if (!requested || String(row.itemcode || '').trim() !== requested.code) return row;
          const itemname = namesByCode.get(requested.code.toLocaleLowerCase());
          return itemname ? { ...row, itemname, is_dirty: !row.is_new } : row;
        }));
      }).catch(() => {});
    }
    if (itemNameLookups.length) {
      const uniqueNames = [...new Set(itemNameLookups.map(({ itemname }) => itemname.toLocaleLowerCase()))];
      Promise.all(uniqueNames.map(async (normalizedName) => {
        const itemname = itemNameLookups.find((entry) => entry.itemname.toLocaleLowerCase() === normalizedName)?.itemname || '';
        try {
          const { data } = await axios.get('/api/item-master/items/suggest', { ...authConfig(), params: { q: itemname } });
          const matches = (data.items || []).filter((item) => String(item.itemname || '').trim().toLocaleLowerCase() === normalizedName);
          return [normalizedName, matches.length === 1 ? matches[0] : null];
        } catch { return [normalizedName, null]; }
      })).then((resolved) => {
        const itemsByName = new Map(resolved);
        const lookupsById = new Map(itemNameLookups.map((entry) => [entry.id, entry]));
        setRows((current) => current.map((row) => {
          const requested = lookupsById.get(row.id);
          const item = requested && itemsByName.get(requested.itemname.toLocaleLowerCase());
          if (!item || String(row.itemname || '').trim() !== requested.itemname || row.itemcode) return row;
          return { ...row, itemcode: item.itemcode || '', itemname: item.itemname || requested.itemname, is_dirty: !row.is_new };
        }));
      });
    }
  }, [rows, readOnly, lookupItemNames, unitOptions]);

  // Keep the per-cell paste handler stable so adding a row does not invalidate
  // every memoized detail row just because pasteRange captured the latest rows.
  const pasteRangeRef = useRef(pasteRange);
  pasteRangeRef.current = pasteRange;
  const handlePasteRange = useCallback((...args) => pasteRangeRef.current(...args), []);

  // 범위를 고른 채 붙여넣기: 엑셀 범위는 범위 왼쪽 위부터, 값 하나는 범위 전체에 채운다
  const handleTablePasteCapture = useCallback((event) => {
    if (readOnly || saving || !isMultiCellRange()) return;
    const bounds = getRangeBounds();
    const text = event.clipboardData.getData('text/plain');
    event.preventDefault();
    event.stopPropagation();
    const startId = detailRowsRef.current[bounds.top].id;
    const startField = DETAIL_FIELDS[bounds.left].key;
    if (isMultiCellText(text)) { handlePasteRange(startId, startField, text); return; }
    const value = text.replace(/\r?\n$/, '');
    if (!value.trim()) { clearRangeCells(); return; }
    const line = Array(bounds.right - bounds.left + 1).fill(value).join('\t');
    handlePasteRange(startId, startField, Array(bounds.bottom - bounds.top + 1).fill(line).join('\n'));
  }, [readOnly, saving, isMultiCellRange, getRangeBounds, handlePasteRange, clearRangeCells]);

  // 빈 표에 엑셀 범위 붙여넣기 (제품번호 칸부터)
  const handleEmptyDetailPaste = useCallback((event) => {
    if (readOnly || saving || detailRowsRef.current.length) return;
    const text = event.clipboardData.getData('text/plain');
    if (!text.trim()) return;
    event.preventDefault();
    handlePasteRange(null, DETAIL_FIELDS[0].key, text);
  }, [readOnly, saving, handlePasteRange]);

  const deleteSelectedDetails = useCallback(() => {
    if (!selectedIds.length || readOnly) return;
    const deleteCount = selectedIds.length;
    const ids = new Set(selectedIds);
    setRows((current) => current.filter((row) => !ids.has(row.id)));
    setSelectedIds([]);
    selectionAnchorRef.current = '';
    setDocumentDirty(true);
    notifications.show({
      title: '상세 행 삭제 완료',
      message: `선택한 ${deleteCount.toLocaleString()}개 행을 입력 목록에서 제거했습니다. 저장해야 반영됩니다.`,
      color: 'teal',
    });
  }, [selectedIds, readOnly]);

  const validateDocument = useCallback(() => {
    if (rows.length && !isValidDateInput(header.receptdate)) {
      notifications.show({
        title: '매입일자 형식 확인',
        message: '매입일자를 YYYY-MM-DD 형식으로 입력해 주세요. 예: 2026-10-23',
        color: 'orange',
        autoClose: 8000,
      });
      return false;
    }
    const missing = [];
    if (selectedReceiptno && !header.receiptno.trim()) missing.push('입고전표번호');
    if (!rows.length) missing.push('상세 품목');
    if (!String(header.customcode || '').trim()) missing.push('매입처');
    if (!String(header.warehousecode || '').trim()) missing.push('창고');
    if (missing.length) {
      notifications.show({ title: '필수 항목을 입력해 주세요', message: missing.join(', '), color: 'orange' });
      return false;
    }
    const failures = rows.flatMap((row, index) => {
      const errors = [];
      if (!String(row.itemcode || '').trim()) errors.push('품목명 자동완성에서 품목을 선택해 주세요');
      if (!String(row.itemname || '').trim()) errors.push('품목명');
      if (!String(row.materialcode || '').trim()) errors.push('강종');
      if (!String(row.qtyunit || '').trim()) errors.push('수량단위');
      const qtyText = String(row.qty ?? '').trim();
      const qty = Number(qtyText);
      if (!qtyText || !Number.isFinite(qty) || qty <= 0) errors.push('수량(0 초과)');
      const weight = Number(row.weight);
      const unitprice = Number(row.unitprice);
      if (!Number.isFinite(weight) || weight <= 0) errors.push('입고중량(0 초과)');
      if (!String(row.unitprice || '').trim() || !Number.isFinite(unitprice) || unitprice <= 0) errors.push('매입단가(0 초과)');
      return errors.length ? [`${index + 1}행 ${errors.join(', ')}`] : [];
    });
    if (failures.length) {
      notifications.show({ title: '상세 입력을 확인해 주세요', message: failures.slice(0, 5).join(' / '), color: 'orange', autoClose: 8000 });
      return false;
    }
    const invalidExpenses = expenses.map((expense, index) => ({
      index: index + 1,
      missing: [
        !String(expense.costname || '').trim() && '비용구분',
        !String(expense.supplyamt ?? '').trim() && '공급가',
        !String(expense.vat ?? '').trim() && '부가세',
        !String(expense.customcode || '').trim() && '거래처',
      ].filter(Boolean),
    })).filter((entry) => entry.missing.length);
    if (invalidExpenses.length) {
      setDetailTab('expenses');
      notifications.show({
        title: '기타비용 입력 확인',
        message: invalidExpenses.slice(0, 5).map((entry) => `${entry.index}행 ${entry.missing.join(', ')}`).join(' · '),
        color: 'orange',
        autoClose: 8000,
      });
      return false;
    }
    return true;
  }, [header, rows, selectedReceiptno, expenses]);

  const validateDetailMasters = useCallback((sourceRows) => {
    const errors = [];
    sourceRows.forEach((row, index) => {
      const checks = [
        { field: 'unit', label: '단가기준', required: true, errorKey: 'unit' },
        { field: 'qtyunit', label: '수량단위', required: true, errorKey: 'qtyunit' },
        { field: 'warehousecode', label: '창고', required: true, errorKey: 'warehouse' },
      ];
      checks.forEach(({ field, label, required, errorKey }) => {
        const value = String(row[field] ?? '').trim();
        const pastedValue = masterPasteErrorsRef.current.get(masterPasteErrorKey(row.id, errorKey));
        const invalidValue = pastedValue || value;
        const invalid = pastedValue || (required && !value) || (value && !resolveMasterCode(field, value, unitOptions));
        if (invalid) errors.push(`${index + 1}행 ${label}: ${invalidValue || '미입력'}`);
      });
      [
        { code: row.materialcode, name: row.materialname, field: 'material', label: '강종' },
        { code: row.surfacecode, name: row.surfacename, field: 'surface', label: '표면' },
      ].forEach(({ code, name, field, label }) => {
        const value = String(code || name || '').trim();
        const pastedValue = masterPasteErrorsRef.current.get(masterPasteErrorKey(row.id, field));
        if (pastedValue || (value && !resolveMasterCode(field, value, unitOptions))) {
          errors.push(`${index + 1}행 ${label}: ${pastedValue || value}`);
        }
      });
    });
    if (errors.length) {
      const shownErrors = errors.slice(0, 5).join(' · ');
      const remainingCount = errors.length - 5;
      notifications.show({
        title: '코드 확인 필요',
        message: `${shownErrors}${remainingCount > 0 ? ` 외 ${remainingCount}건` : ''}. 사용 가능한 코드인지 확인해 주세요.`,
        color: 'orange',
        autoClose: 8000,
      });
      return false;
    }
    return true;
  }, [unitOptions]);

  const saveDocument = useCallback(async () => {
    if (selectedReceiptno && hasManagerChanges && !locked) {
      setSaving(true);
      try {
        const { data } = await axios.patch(
          '/api/inbound-register/receipts/' + encodeURIComponent(selectedReceiptno) + '/manager',
          { manager: String(header.manager || '').trim() },
          authConfig(),
        );
        if (isApprovalPending(data)) {
          notifyApprovalPending(data);
          await openReceipt(selectedReceiptno, true);
          return true;
        }
        await openReceipt(selectedReceiptno, true);
        notifications.show({
          title: '담당자 수정 완료',
          message: '입고전표 담당자를 수정했습니다. 관련 현재고·수불현황에도 반영했습니다.',
          color: 'teal',
        });
        return true;
      } catch (error) {
        notifications.show({ title: '담당자 수정 실패', message: errorMessage(error), color: 'red', autoClose: 9000 });
        return false;
      } finally {
        setSaving(false);
      }
    }
    if (selectedReceiptno) {
      notifications.show({ title: '저장된 전표', message: '저장된 전표는 수정할 수 없습니다. 상단 헤더의 추가를 눌러 새 전표를 시작해 주세요.', color: 'orange' });
      return false;
    }
    const sourceHeader = header;
    const sourceRows = rows;
    if (!validateDetailMasters(sourceRows)) return false;
    if (!validateDocument()) return false;
    setSaving(true);
    try {
      const payload = {
        ...sourceHeader,
        receptdate: sourceHeader.receptdate,
        customcode: sourceHeader.customcode,
        customname: sourceHeader.customname,
        warehousecode: sourceHeader.warehousecode,
        warehousecodename: sourceHeader.warehousecodename,
        manager: String(sourceHeader.manager || '').trim(),
        description: sourceHeader.description,
        is_new: !selectedReceiptno,
        ...(!selectedReceiptno ? { request_key: requestKey.take() } : {}),
        items: sourceRows.map((row) => ({
          receptdate: sourceHeader.receptdate,
          customcode: String(sourceHeader.customcode || '').trim(),
          customname: String(sourceHeader.customname || '').trim(),
          itemcode: String(row.itemcode || '').trim(), itemname: String(row.itemname || '').trim(),
          productname: String(row.productname || '').trim(),
          materialcode: String(row.materialcode || '').trim(), materialname: String(row.materialname || '').trim(),
          surfacecode: String(row.surfacecode || '').trim(), surfacename: String(row.surfacename || '').trim(),
          myrtle: String(row.myrtle ?? '').trim(),
          thickness: String(row.thickness ?? '').trim(), width: String(row.width ?? '').trim(), length: String(row.length ?? '').trim(),
          unit: unitOptions.price.find((option) => option.code === resolveMasterCode('unit', row.unit || 'KG', unitOptions))?.name || String(row.unit || 'KG').trim(),
          qty: String(row.qty ?? '').trim(), qtyunit: unitOptions.quantity.find((option) => option.code === resolveMasterCode('qtyunit', row.qtyunit, unitOptions))?.name || String(row.qtyunit || '').trim(),
          warehousecode: resolveMasterCode('warehouse', sourceHeader.warehousecode || sourceHeader.warehousecodename, unitOptions) || String(sourceHeader.warehousecode || '').trim(),
          warehousecodename: String(sourceHeader.warehousecodename || '').trim(),
          weight: String(row.weight || '').trim(), unitprice: String(row.unitprice || '').trim(),
          supplyamt: row.supplyamt_manual ? String(row.supplyamt || '0').trim() : '',
          vat: row.vat_manual ? String(row.vat || '0').trim() : '',
          description: String(row.description || '').trim(),
        })),
        expenses: expenses.map((expense) => ({
          costcode: String(expense.costcode || '').trim(),
          costname: String(expense.costname || '').trim(),
          supplyamt: expenseAmount2(expense.supplyamt),   // 서버: 소수 둘째 자리까지
          vat: expenseAmount2(expense.vat),
          customcode: String(expense.customcode || '').trim(),
          customname: String(expense.customname || '').trim(),
          description: String(expense.description || '').trim(),
        })),
      };
      const { data } = await axios.put('/api/inbound-register/receipts', payload, authConfig());
      requestKey.reset();
      masterPasteErrorsRef.current.clear();
      // 승인 통제: 승인요청으로 보관됨 → 입력칸을 비운다 (승인되면 전표가 생김)
      if (isApprovalPending(data)) {
        notifyApprovalPending(data);
        if (selectedReceiptno) await openReceipt(selectedReceiptno, true);
        else {
          setHeader({ ...EMPTY_HEADER, receptdate: localDate() });
          setRows([]); setExpenses([]); setSelectedExpenseIds([]); expenseSelectionAnchorRef.current = '';
          setSubulyn('N'); setDeleteLock(''); setDeleteLockLabel(''); setDeleteLockDocs([]); setEditLock(''); setDocumentDirty(false); setDetailTab('details');
        }
        return true;
      }
      notifications.show({
        title: '입고 저장 완료',
        message: `${data.saved_count}건을 매입일자·매입처·창고 기준 ${data.group_count || 1}개 전표로 나누어 저장했습니다.`,
        color: 'teal',
      });
      // 저장한 전표가 매입 기본에 보이게: 매입일자가 이번 달이 아니면 그 달로 조회하고, 그 전표가 있는 쪽을 연다
      const defaultFilters = createDefaultReceiptFilters();
      const savedDate = String(header.receptdate || rows[0]?.receptdate || '').slice(0, 10);
      if (savedDate && (savedDate < defaultFilters.date_from || savedDate > defaultFilters.date_to)) {
        const [year, month] = savedDate.split('-').map(Number);
        defaultFilters.date_from = `${savedDate.slice(0, 8)}01`;
        defaultFilters.date_to = `${savedDate.slice(0, 8)}${String(new Date(year, month, 0).getDate()).padStart(2, '0')}`;
      }
      setFilters(defaultFilters);
      setFilterInputs(defaultFilters);
      await loadReceipts(1, defaultFilters, pageSize, data.receiptno);
      await openReceipt(data.receiptno, true);
      return true;
    } catch (error) {
      notifications.show({ title: '입고 저장 실패', message: errorMessage(error), color: 'red', autoClose: 9000 });
      return false;
    } finally {
      setSaving(false);
    }
  }, [selectedReceiptno, hasManagerChanges, locked, rows, expenses, openReceipt, header, unitOptions, validateDetailMasters, validateDocument, loadReceipts, pageSize, requestKey]);

  const exportDocument = useCallback(async () => {
    if (!header.receiptno || !rows.length) {
      notifications.show({ title: '다운로드할 입고전표 없음', message: '먼저 저장된 입고전표를 선택해 주세요.', color: 'orange' });
      return;
    }
    setExporting(true);
    try {
      const XLSX = await loadXLSXOrNotify();
      if (!XLSX) return;
      const workbook = XLSX.utils.book_new();
      // 화면(매입 기본·매입 상세)과 같은 구성: 전표 정보 + 상세 칸 순서 그대로, 단위는 코드명
      const unitName = (key, value) => (key === 'unit' ? unitOptions.price : unitOptions.quantity)
        .find((option) => option.code === resolveMasterCode(key, value || (key === 'unit' ? 'KG' : 'EA'), unitOptions))?.name || value || '';
      const exportFields = [
        ['No.', (_, index) => index + 1],
        ['입고전표', () => header.receiptno || ''],
        ['매입일자', () => header.receptdate || ''],
        ['매입처', () => header.customname || ''],
        ['창고', () => header.warehousecodename || ''],
        ['담당자', () => header.manager || ''],
        ...DETAIL_FIELDS.map(({ key, label }) => [
          label,
          (row) => key === 'supplyamt'
            ? Number(amountText(amountOf(row, unitOptions.price))) || 0
            : key === 'vat'
              ? Number(amountText(vatOf(row, unitOptions.price))) || 0
              : key === 'unitamt'
                ? Number(amountText(totalAmountOf(row, unitOptions.price))) || 0
                : key === 'unit' || key === 'qtyunit'
                  ? unitName(key, row[key])
                  : row[key] ?? '',
        ]),
        ['등록일자', (row) => formatExcelDateTime(row.created_at)],
        ['등록자', (row) => row.created_by ?? ''],
        ['수정일자', (row) => formatExcelDateTime(row.updated_at)],
        ['수정자', (row) => row.updated_by ?? ''],
      ];
      const worksheet = XLSX.utils.aoa_to_sheet([
        exportFields.map(([label]) => label),
        ...rows.map((row, index) => exportFields.map(([, getValue]) => getValue(row, index))),
      ]);
      applyExcelHeaderStyle(worksheet, exportFields.length);
      worksheet['!cols'] = exportFields.map(([label]) => ({ wch: Math.min(28, Math.max(14, String(label).length + 4)) }));
      worksheet['!autofilter'] = { ref: XLSX.utils.encode_range({ s: { r: 0, c: 0 }, e: { r: rows.length, c: exportFields.length - 1 } }) };
      XLSX.utils.book_append_sheet(workbook, worksheet, '매입내역');
      // 기타비용 탭과 같은 칸으로 두 번째 시트
      if (expenses.length) {
        const expenseFields = [
          ['No.', (_, index) => index + 1],
          ['비용 구분', (expense) => expense.costname || ''],
          ['공급가', (expense) => Number(amountText(cleanNumericInput(expense.supplyamt))) || 0],
          ['부가세', (expense) => Number(amountText(cleanNumericInput(expense.vat))) || 0],
          ['합계금액', (expense) => Number(amountText((Number(cleanNumericInput(expense.supplyamt)) || 0) + (Number(cleanNumericInput(expense.vat)) || 0))) || 0],
          ['거래처', (expense) => expense.customname || ''],
          ['비고', (expense) => expense.description || ''],
        ];
        const expenseSheet = XLSX.utils.aoa_to_sheet([
          expenseFields.map(([label]) => label),
          ...expenses.map((expense, index) => expenseFields.map(([, getValue]) => getValue(expense, index))),
        ]);
        applyExcelHeaderStyle(expenseSheet, expenseFields.length);
        expenseSheet['!cols'] = expenseFields.map(([label]) => ({ wch: Math.min(28, Math.max(14, String(label).length + 4)) }));
        XLSX.utils.book_append_sheet(workbook, expenseSheet, '기타비용');
      }
      const safeFilePart = (value) => {
        const invalidCharacters = '<>:"/\\|?*';
        const safePart = [...String(value || '').trim()]
          .map((character) => character.charCodeAt(0) < 32 || invalidCharacters.includes(character) ? '_' : character)
          .join('')
          .replace(/\s+/g, '_');
        return safePart || '미입력';
      };
      XLSX.writeFile(workbook, `매입전표_${safeFilePart(header.customname || header.customcode)}_${safeFilePart(header.receptdate)}_${safeFilePart(header.receiptno)}.xlsx`);
    } finally { setExporting(false); }
  }, [header, rows, expenses, unitOptions]);

  const runSearch = useCallback(() => {
    const nextFilters = Object.fromEntries(Object.entries(filterInputs).map(([key, value]) => [key, String(value || '').trim()]));
    if (nextFilters.date_from && nextFilters.date_to && nextFilters.date_from > nextFilters.date_to) {
      notifications.show({ title: '날짜 범위 확인', message: '시작일이 종료일보다 뒤에 올 수 없습니다.', color: 'orange' });
      return;
    }
    setFilters(nextFilters);
    setPage(1);
    loadReceipts(1, nextFilters);
    refreshLock();
  }, [filterInputs, loadReceipts, refreshLock]);

  const copySelectedDetails = useCallback(() => {
    if (saving) return;
    if (selectedReceiptno) {
      // 매입 기본에서 고른 전표 → 매입 상세에 내용 그대로 새 매입으로 복사 (매입일자는 오늘, 저장 전까지 새 전표)
      const sourceHeader = header;
      const sourceRows = rows;
      if (!sourceRows.length) {
        notifications.show({ title: '복사할 상세 없음', message: '상세 내역이 있는 매입전표를 선택해 주세요.', color: 'orange' });
        return;
      }
      if (!createReceipt()) return;
      const today = localDate();
      const headerValues = {
        customcode: sourceHeader.customcode || '', customname: sourceHeader.customname || '',
        warehousecode: sourceHeader.warehousecode || '', warehousecodename: sourceHeader.warehousecodename || '',
      };
      const copiedRows = sourceRows.map((row) => {
        const values = Object.fromEntries(Object.entries(row).filter(([key]) =>
          !['id', 'lineno', 'is_new', 'is_dirty', 'receiptno', 'created_at', 'updated_at', 'created_by', 'updated_by'].includes(key)));
        // 저장된 금액이 단가 × 기준수량 계산값과 같으면 자동계산 행으로 (단가·중량을 고치면 다시 계산), 다르면 직접 입력한 금액 그대로
        const autoSupply = amountOf({ ...row, supplyamt_manual: false }, unitOptions.price);
        const supplyManual = Boolean(row.supplyamt_manual) && Math.abs(Number(row.supplyamt || 0) - Number(autoSupply || 0)) > 0.004;
        const autoVat = vatOf({ ...row, supplyamt: supplyManual ? row.supplyamt : '', supplyamt_manual: supplyManual, vat_manual: false }, unitOptions.price);
        const vatManual = Boolean(row.vat_manual) && Math.abs(Number(row.vat || 0) - Number(autoVat || 0)) > 0.004;
        return makeDetail({
          ...values, ...headerValues, receptdate: today,
          supplyamt: supplyManual ? amountText(row.supplyamt) : '', supplyamt_manual: supplyManual,
          vat: vatManual ? amountText(row.vat) : '', vat_manual: vatManual,
        });
      });
      setHeader({ ...EMPTY_HEADER, ...headerValues, receptdate: today, manager: sourceHeader.manager || '' });
      setRows(copiedRows);
      setDocumentDirty(true);
      notifications.show({ title: '매입전표 복사 완료', message: `${sourceHeader.receiptno} 전표의 상세 ${copiedRows.length}건을 새 매입으로 복사했습니다. 확인 후 저장해 주세요.`, color: 'teal' });
      return;
    }
    if (readOnly) return;
    if (selectedIds.length !== 1) {
    notifications.show({ title: '복사할 행 선택', message: '복사할 상세 행을 한 개만 선택해 주세요.', color: 'orange' });
      return;
    }
    const source = rows.find((row) => row.id === selectedIds[0]);
    if (!source) return;
    const sourceValues = Object.fromEntries(Object.entries(source)
      .filter(([key]) => !['id', 'lineno', 'is_new', 'is_dirty'].includes(key)));
    const copy = makeDetail(sourceValues);
    pendingFocusIdRef.current = copy.id;
    pendingCellFocusRef.current = { key: `${copy.id}:itemname` };
    setRows((current) => [...current, copy]);
    setSelectedIds([copy.id]);
    setDocumentDirty(true);
    notifications.show({ title: '상세 행 복사 완료', message: '선택한 행을 그대로 복사해 상세에 추가했습니다.', color: 'teal' });
  }, [readOnly, saving, rows, selectedIds, selectedReceiptno, header, createReceipt, unitOptions.price]);

  const [deleteBlocked, setDeleteBlocked] = useState('');   // 서버가 삭제를 거절한 사유 (삭제 창에 표시)
  const requestToolbarDelete = useCallback(() => {
    if (detailTab === 'expenses') {
      if (selectedExpenseIds.length && !readOnly) removeSelectedExpenses();
      else notifications.show({ title: '삭제할 행을 선택해 주세요', message: '기타비용 표에서 삭제할 행을 선택한 뒤 상단 삭제를 눌러 주세요.', color: 'orange' });
      return;
    }
    if (selectedIds.length && !readOnly) {
      deleteSelectedDetails();
      return;
    }
    if (!selectedReceiptno) {
      notifications.show({ title: '삭제할 항목 없음', message: '입고전표를 선택하거나 상세 행을 선택해 주세요.', color: 'orange' });
      return;
    }
    if (hasPendingChanges) {
      notifications.show({ title: '저장되지 않은 변경사항', message: '삭제 전에 현재 변경사항을 먼저 정리해 주세요.', color: 'orange' });
      return;
    }
    // 삭제 불가 전표: 확인 대신 바로 사유와 막는 전표를 보여 준다 (서버도 같은 조건으로 막는다)
    setDeleteBlocked(deleteLockDocs.length ? <>{deleteLock}<BlockingDocList docs={deleteLockDocs} /></> : deleteLock);
    setDeleteOpen(true);
  }, [detailTab, selectedExpenseIds.length, removeSelectedExpenses, selectedIds.length, readOnly, deleteSelectedDetails, selectedReceiptno, hasPendingChanges, deleteLock, deleteLockDocs]);

  const ribbonActionsRef = useRef({});
  ribbonActionsRef.current = { runSearch, handleAddAction, copySelectedDetails, exportDocument, saveDocument, requestToolbarDelete };
  const invokeRibbonAction = useCallback((action) => ribbonActionsRef.current[action]?.(), []);
  const hasExportableRows = Boolean(selectedReceiptno && rows.length);

  useEffect(() => {
    if (!registerPageRibbon) return undefined;
    registerPageRibbon(
      <Group className={classes.commandRibbon} justify="flex-start" wrap="nowrap" gap={2}>
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconSearch size={15} />} onClick={() => invokeRibbonAction('runSearch')} loading={loading}>조회</Button>
        <span className={classes.ribbonSeparator} />
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconPlus size={15} />} onClick={() => invokeRibbonAction('handleAddAction')} disabled={saving}>추가</Button>
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconCopy size={15} />} onClick={() => invokeRibbonAction('copySelectedDetails')} disabled={saving || (selectedReceiptno ? !rows.length : (readOnly || selectedIds.length !== 1))}>복사</Button>
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconDeviceFloppy size={15} />} onClick={() => invokeRibbonAction('saveDocument')} loading={saving} disabled={selectedReceiptno ? (locked || detailLoading || !hasManagerChanges) : (readOnly || detailLoading)}>저장</Button>
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconTrash size={15} />} onClick={() => invokeRibbonAction('requestToolbarDelete')} disabled={saving || (detailTab === 'expenses' ? (readOnly || !selectedExpenseIds.length) : (locked || (!selectedReceiptno && (!selectedIds.length || readOnly))))}>삭제</Button>
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconFileSpreadsheet size={15} />} onClick={() => invokeRibbonAction('exportDocument')} loading={exporting} disabled={!hasExportableRows || loading || detailLoading}>엑셀</Button>
        <Button className={classes.ribbonTool} variant="subtle" size="sm" leftSection={<IconPrinter size={15} />} disabled>인쇄</Button>
      </Group>,
    );
    return () => registerPageRibbon(null);
  }, [registerPageRibbon, invokeRibbonAction, loading, saving, readOnly, selectedIds.length, selectedExpenseIds.length, detailTab, exporting, hasExportableRows, detailLoading, selectedReceiptno, locked, hasManagerChanges, rows.length]);

  const requestDeleteReceipt = useCallback(async () => {
    if (!selectedReceiptno || locked) return;
    setSaving(true);
    try {
      const { data } = await axios.delete(`/api/inbound-register/receipts/${encodeURIComponent(selectedReceiptno)}`, authConfig());
      if (isApprovalPending(data)) {
        notifyApprovalPending(data);
        setDeleteOpen(false);
        return;
      }
      notifications.show({ title: '입고 삭제 완료', message: `${selectedReceiptno} 전표를 삭제했습니다.`, color: 'teal' });
      setDeleteOpen(false);
      setHeader({ ...EMPTY_HEADER, receptdate: localDate() });
      setRows([]); setExpenses([]); setSelectedExpenseIds([]); expenseSelectionAnchorRef.current = '';
      setSelectedReceiptno(''); setSubulyn('N'); setDeleteLock(''); setDeleteLockLabel(''); setDeleteLockDocs([]); setEditLock(''); setDocumentDirty(false); setDetailTab('details');
      await loadReceipts(page, filters);
    } catch (error) {
      setDeleteBlocked(errorMessage(error));   // 월마감 · 사용된 재고 등: 같은 창에서 사유를 보여 준다
    } finally { setSaving(false); }
  }, [selectedReceiptno, locked, loadReceipts, page, filters]);

  const rowContent = useCallback((index, row) => (
    <DetailCells row={row} index={index} selected={selectedSet.has(row.id)} disabled={saving || readOnly}
      saved={readOnly} unitOptions={unitOptions}
      onSelect={toggleSelection} onChange={changeDetail} onPaste={handlePasteRange}
      registerCellInput={registerCellInput} onSelectItem={selectItem} onSelectCustomer={selectCustomerForRow} onSelectWarehouse={selectWarehouse} onSelectGeneralMaster={selectGeneralMaster} onFindItem={openItemPicker}
      onFindCustomer={openCustomerPicker} onFindMaster={openMasterPicker} onFocusCell={setActiveCell} />
  ), [selectedSet, saving, readOnly, unitOptions, toggleSelection, changeDetail, handlePasteRange, registerCellInput, selectItem, selectCustomerForRow, selectWarehouse, selectGeneralMaster, openItemPicker, openCustomerPicker, openMasterPicker, setActiveCell]);

  const allRowsSelected = rows.length > 0 && selectedIds.length === rows.length;
  const noDetailRows = rows.length === 0;
  const headerColumns = useMemo(() => [
    // Disabled exactly like the row checkboxes (saved receipt = read-only), plus when there are no rows.
    { key: 'select', width: 42, minWidth: 42, className: codeClasses.checkCol, label: <input type="checkbox" aria-label="상세 전체 선택" checked={allRowsSelected} disabled={saving || readOnly || noDetailRows} onChange={(event) => toggleAll(event.currentTarget.checked)} /> },
    { key: 'number', width: 58, minWidth: 58, className: codeClasses.numberCol, label: 'No.' },
    ...DETAIL_FIELDS.map(({ key, label, width, minWidth, required }) => ({
      key, width, minWidth: minWidth || width,
      label: <>{label}{required && <span className={codeClasses.required}> *</span>}</>,
    })),
  ], [allRowsSelected, toggleAll, saving, readOnly, noDetailRows]);
  const tableWidth = useMemo(
    () => headerColumns.reduce((sum, column) => sum + (columnWidths[column.key] ?? column.width), 0),
    [headerColumns, columnWidths],
  );
  const renderHeader = useCallback((column) => (
    <Table.Th key={column.key} className={[codeClasses.resizableHeader, column.className].filter(Boolean).join(' ')} style={{ width: columnWidths[column.key] ?? column.width }}>
      <span style={{ whiteSpace: 'nowrap' }}>{column.label}</span><span className={codeClasses.columnResizeHandle} onPointerDown={(event) => resizeColumn(event, column.key, column.width, column.minWidth, tableWidth)} role="separator" aria-label={`${column.key} 열 너비 조절`} />
    </Table.Th>
  ), [columnWidths, resizeColumn, tableWidth]);
  const detailHeaderRow = useMemo(() => <Table.Tr>{headerColumns.map(renderHeader)}</Table.Tr>, [headerColumns, renderHeader]);
  const renderDetailHeaderRow = useCallback(() => detailHeaderRow, [detailHeaderRow]);
  const receiptTableWidth = RECEIPT_COLUMNS.reduce((sum, column) => sum + (receiptColumnWidths[column.key] ?? receiptAutoWidths[column.key] ?? column.width), 0);
  const receiptSubtotals = useMemo(() => receipts.reduce((totals, receipt) => {
    for (const key of ['line_count', 'total_qty', 'total_weight', 'supply_amount', 'vat_amount', 'total_amount', 'other_cost_amount']) {
      totals[key] += Number(receipt[key]) || 0;
    }
    return totals;
  }, { line_count: 0, total_qty: 0, total_weight: 0, supply_amount: 0, vat_amount: 0, total_amount: 0, other_cost_amount: 0 }), [receipts]);
  // 목록 소계 수량: 수량단위별로 '135.4EA, 2B/D' (상세 소계와 같은 표기). 한 전표에 단위가 섞여 있으면 나눌 수 없어 숫자만
  const receiptQtyText = useMemo(() => {
    if (receipts.some((receipt) => String(receipt.qtyunit || '').includes(','))) return '';
    const byUnit = new Map();
    receipts.forEach((receipt) => {
      const code = String(receipt.qtyunit || '').trim() || 'EA';
      const unit = unitOptions.quantity.find((option) => option.code === code)?.name || code;
      byUnit.set(unit, (byUnit.get(unit) || 0) + (Number(receipt.total_qty) || 0));
    });
    return [...byUnit.entries()].map(([unit, qty]) => `${qty.toLocaleString(undefined, { maximumFractionDigits: 2 })}${unit}`).join(', ');
  }, [receipts, unitOptions.quantity]);
  const syncReceiptScroll = useCallback((left) => {
    for (const element of [receiptTableRef.current, receiptSubtotalRef.current]) {
      if (element && Math.abs(element.scrollLeft - left) > 0.5) element.scrollLeft = left;
    }
  }, []);
  const renderReceiptHeader = useCallback((column) => (
    <Table.Th key={column.key} className={codeClasses.resizableHeader} ta={column.align} style={{ width: receiptColumnWidths[column.key] ?? receiptAutoWidths[column.key] ?? column.width }}>
      <span style={{ whiteSpace: 'nowrap' }}>{column.label}</span><span className={codeClasses.columnResizeHandle} onPointerDown={(event) => resizeReceiptColumn(event, column.key, column.width, column.minWidth)} role="separator" aria-label={`${column.label} 열 너비 조절`} />
    </Table.Th>
  ), [receiptColumnWidths, receiptAutoWidths, resizeReceiptColumn]);
  const receiptCustomerData = useMemo(() => {
    const options = receiptCustomers
      .map((customer) => ({ value: customer.customercode, label: customer.customername }))
      .filter((option) => option.value && option.label);
    if (header.customcode && !options.some((option) => option.value === header.customcode)) {
      options.unshift({ value: header.customcode, label: header.customname || header.customcode });
    }
    return options;
  }, [receiptCustomers, header.customcode, header.customname]);
  const receiptWarehouseData = useMemo(() => {
    const options = unitOptions.warehouse
      .map((warehouse) => ({ value: warehouse.code, label: warehouse.name }))
      .filter((option) => option.value && option.label);
    if (header.warehousecode && !options.some((option) => option.value === header.warehousecode)) {
      options.unshift({ value: header.warehousecode, label: header.warehousecodename || header.warehousecode });
    }
    return options;
  }, [unitOptions.warehouse, header.warehousecode, header.warehousecodename]);

  const closeCustomerPicker = useCallback(() => { setCustomerPickerOpen(false); setCustomerPickerTarget(null); }, []);
  const closeItemPicker = useCallback(() => setItemPickerTarget(null), []);
  const closeExpenseCostPicker = useCallback(() => setExpenseCostPickerId(''), []);
  const selectExpenseCostFromPicker = useCallback((option) => {
    if (expenseCostPickerId) changeExpense(expenseCostPickerId, 'costcode', option.code || '');
    setExpenseCostPickerId('');
  }, [expenseCostPickerId, changeExpense]);
  const closeMasterPicker = useCallback(() => setMasterPickerTarget(null), []);
  const masterPickerField = masterPickerTarget?.field;
  const masterPickerOptions = masterPickerField === 'qtyunit' ? unitOptions.quantity : masterPickerField === 'unit' ? unitOptions.price : masterPickerField === 'material' ? unitOptions.material : masterPickerField === 'surface' ? unitOptions.surface : unitOptions.warehouse;
  const allExpensesSelected = expenses.length > 0 && selectedExpenseIds.length === expenses.length;
  // 기타비용 표 열 너비 (상세 표와 같은 방식: 끄는 동안 머리글 · 아래 소계 열 · 표 너비를 함께 바꾸고, 놓을 때 저장)
  const expenseTableWidth = Math.max(1120, INBOUND_EXPENSE_SUBTOTAL_COLUMNS.reduce((sum, column) => sum + (expenseWidths[column.key] ?? column.width ?? 250), 0));
  const resizeExpenseColumn = useCallback((event, key, defaultWidth) => {
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = expenseWidths[key] ?? defaultWidth;
    const root = event.currentTarget.closest(`.${codeClasses.tableWrap}`);
    const th = event.currentTarget.parentElement;
    let nextWidth = startWidth;
    const move = (pointerEvent) => {
      nextWidth = Math.max(40, Math.min(1600, startWidth + pointerEvent.clientX - startX));
      if (th) th.style.width = `${nextWidth}px`;
      root?.querySelectorAll(`col[data-subtotal-key="${key}"]`).forEach((col) => { col.style.width = `${nextWidth}px`; });
      root?.querySelectorAll('table').forEach((table) => { table.style.minWidth = `${Math.max(1120, expenseTableWidth + nextWidth - startWidth)}px`; });
    };
    const finish = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', finish);
      window.removeEventListener('pointercancel', finish);
      setExpenseWidths((current) => ({ ...current, [key]: nextWidth }));
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', finish);
    window.addEventListener('pointercancel', finish);
  }, [expenseWidths, expenseTableWidth]);
  const expenseHeader = useMemo(() => {
    const th = (key, width, label, align) => (
      <Table.Th className={codeClasses.resizableHeader} style={{ width: expenseWidths[key] ?? width }} ta={align}>
        {label}<span className={codeClasses.columnResizeHandle} onPointerDown={(event) => resizeExpenseColumn(event, key, width)} role="separator" aria-label={`${key} 열 너비 조절`} />
      </Table.Th>
    );
    const required = <span className={codeClasses.required}> *</span>;
    return <Table.Thead><Table.Tr>
      <Table.Th className={codeClasses.checkCol} style={{ width: 42 }} ta="center"><input type="checkbox" aria-label="기타비용 전체 선택" disabled={saving || readOnly}
        checked={allExpensesSelected} onChange={(event) => toggleAllExpenses(event.currentTarget.checked)} /></Table.Th>
      {th('number', 52, 'No.')}
      {th('costcode', 160, <>비용 구분{required}</>)}
      {th('supplyamt', 145, <>공급가{required}</>, 'right')}
      {th('vat', 135, <>부가세{required}</>, 'right')}
      {th('total', 145, '합계금액', 'right')}
      {th('customcode', 190, <>거래처{required}</>)}
      <Table.Th>비고</Table.Th>
    </Table.Tr></Table.Thead>;
  }, [saving, readOnly, allExpensesSelected, toggleAllExpenses, expenseWidths, resizeExpenseColumn]);
  const detailTable = useMemo(() => (
    <Box className={classes.detailFillWrap}>
      <Table className={`${sharedClasses.table} ${codeClasses.codeTable}`} highlightOnHover withTableBorder withColumnBorders verticalSpacing="xs" horizontalSpacing={0}
        style={{ width: '100%', minWidth: 'var(--code-table-min-width)', tableLayout: 'fixed' }}>
        <Table.Thead>{detailHeaderRow}</Table.Thead>
        <Table.Tbody><InboundDetailTableRows renderCells={rowContent} /></Table.Tbody>
      </Table>
      <Table className={classes.detailSubtotalTable} withTableBorder withColumnBorders horizontalSpacing={0}
        style={{ width: '100%', minWidth: 'var(--code-table-min-width)', tableLayout: 'fixed' }}>
        <colgroup>{headerColumns.map((column) => <col key={column.key} data-subtotal-key={column.key} style={{ width: columnWidths[column.key] ?? column.width }} />)}</colgroup>
        <Table.Tbody><InboundDetailSubtotalRow columns={headerColumns} unitOptions={unitOptions} /></Table.Tbody>
      </Table>
    </Box>
  ), [detailHeaderRow, rowContent, headerColumns, columnWidths, unitOptions]);
  const expenseRowsValue = useMemo(() => ({ expenses, selectedExpenseSet }), [expenses, selectedExpenseSet]);
  const expenseTable = useMemo(() => (
    <Table className={`${sharedClasses.table} ${codeClasses.codeTable}`} withTableBorder withColumnBorders horizontalSpacing="xs" verticalSpacing="xs"
      style={{ width: '100%', minWidth: expenseTableWidth, tableLayout: 'fixed' }}>
      {expenseHeader}
      <InboundExpenseTableRows disabled={saving || readOnly} options={expenseOptions} getInputRef={getExpenseCostInputRef}
        onToggle={toggleExpenseSelection} onChange={changeExpense} onOpenCustomerPicker={openCustomerPicker}
        onSetCostPicker={setExpenseCostPickerId} />
    </Table>
  ), [expenseHeader, expenseTableWidth, saving, readOnly, expenseOptions, getExpenseCostInputRef, toggleExpenseSelection, changeExpense, openCustomerPicker]);
  const highlightedReceiptno = openingReceiptno || selectedReceiptno;
  // 저장 직후처럼 선택 전표가 목록 아래쪽에 있으면 보이는 곳까지 목록만 스크롤한다
  useEffect(() => {
    if (!selectedReceiptno) return;
    const row = receiptTableRef.current?.querySelector(`.${classes.receiptFinderRowActive}`);
    row?.scrollIntoView({ block: 'nearest' });
  }, [selectedReceiptno, receipts]);
  const receiptPanel = useMemo(() => (
    <Paper className={`${sharedClasses.panel} ${classes.topReceiptPanel}`} withBorder>
      <Group className={classes.topReceiptToolbar} justify="space-between" wrap="wrap">
        <Group gap={8}><Text className={classes.sectionTitle} fw={700}>매입 기본</Text><Badge color="gray" variant="light">{total.toLocaleString()}건</Badge></Group>
      </Group>
      <Box ref={receiptTableRef} className={classes.topReceiptTable}>
        <Table className={classes.receiptFinderTable} stickyHeader highlightOnHover withTableBorder withColumnBorders style={{ width: `${receiptTableWidth}px`, minWidth: `${receiptTableWidth}px`, tableLayout: 'fixed' }}>
          <colgroup>{RECEIPT_COLUMNS.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: `${receiptColumnWidths[column.key] ?? receiptAutoWidths[column.key] ?? column.width}px` }} />)}</colgroup>
          <Table.Thead><Table.Tr>{RECEIPT_COLUMNS.map(renderReceiptHeader)}</Table.Tr></Table.Thead>
          <Table.Tbody>
            <InboundReceiptRows receipts={receipts} selectedReceiptno={highlightedReceiptno} onOpenReceipt={handleOpenReceipt} />
          </Table.Tbody>
        </Table>
        {!receipts.length && <Box className={classes.topReceiptEmptyMessage}>{loading ? '조회 중입니다.' : '검색된 입고전표가 없습니다.'}</Box>}
      </Box>
      <Box className={classes.topReceiptBottom}>
        {!!receipts.length && <Box ref={receiptSubtotalRef} className={classes.topReceiptSubtotalViewport}>
          <Table className={`${classes.receiptFinderTable} ${classes.receiptSubtotalTable}`} withTableBorder withColumnBorders
            style={{ width: `${receiptTableWidth}px`, minWidth: `${receiptTableWidth}px`, tableLayout: 'fixed' }}>
            <colgroup>{RECEIPT_COLUMNS.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: `${receiptColumnWidths[column.key] ?? receiptAutoWidths[column.key] ?? column.width}px` }} />)}</colgroup>
            <Table.Tbody><Table.Tr>
              {RECEIPT_COLUMNS.map((column, index) => <Table.Td key={column.key} className={`${classes.topReceiptSubtotalCell} ${classes.simpleSubtotalCell} ${index === 0 ? classes.simpleSubtotalLabel : column.align === 'right' ? classes.topReceiptSubtotalNumber : ''}`} ta={index === 0 ? undefined : column.align}>
              {index === 0 ? '소계' : column.key === 'line_count' ? receiptSubtotals.line_count.toLocaleString()
                : column.key === 'total_qty' ? (receiptQtyText || receiptSubtotals.total_qty.toLocaleString(undefined, { maximumFractionDigits: 2 }))
                  : column.key === 'total_weight' ? `${receiptSubtotals.total_weight.toLocaleString(undefined, { maximumFractionDigits: 2 })}KG`
                  : ['supply_amount', 'vat_amount', 'total_amount', 'other_cost_amount'].includes(column.key) ? formatWon(String(receiptSubtotals[column.key])) : ''}
              </Table.Td>)}
            </Table.Tr></Table.Tbody>
          </Table>
        </Box>}
        <Box className={classes.topReceiptHorizontalScroll} onScroll={(event) => syncReceiptScroll(event.currentTarget.scrollLeft)} aria-label="매입 기본 가로 스크롤">
          <Box className={classes.topReceiptHorizontalContent} style={{ width: `max(100%, ${receiptTableWidth}px)` }} />
        </Box>
      </Box>
      <Group className={classes.topReceiptPagination} justify="space-between">
        <Group className={classes.topReceiptPageSize} gap="xs">
          <Select aria-label="페이지당 표시 건수" data={PAGE_SIZE_OPTIONS} value={String(pageSize)} w={100} size="xs"
            onChange={(value) => { if (value) { const nextPageSize = Number(value); setPageSize(nextPageSize); void loadReceipts(1, filters, nextPageSize); } }} />
        </Group>
        <Pagination size="sm" total={Math.max(1, Math.ceil(total / pageSize))} value={page} onChange={(value) => loadReceipts(value, filters)} withEdges color="red" disabled={loading || !total} />
      </Group>
    </Paper>
  ), [total, receiptTableWidth, receiptColumnWidths, receiptAutoWidths, renderReceiptHeader, receipts, highlightedReceiptno, handleOpenReceipt, loading, receiptSubtotals, receiptQtyText, syncReceiptScroll, pageSize, loadReceipts, filters, page]);
  const receiptHeaderFields = useMemo(() => (
    <Box className={classes.sharedReceiptFields}>
      <Box className={`${classes.sharedReceiptField} ${classes.pointerField}`}>
        <Text size="xs" fw={700} mb={4}>매입일자 <span className={codeClasses.required}>*</span></Text>
        <ErpDateInput type="date" aria-label="매입일자" value={header.receptdate || ''} disabled={readOnly || saving}
          onChange={(event) => changeReceiptField('receptdate', event.currentTarget.value)} />
      </Box>
      <Box className={`${classes.sharedReceiptField} ${classes.pointerField}`}>
        <Text size="xs" fw={700} mb={4}>매입처 <span className={codeClasses.required}>*</span></Text>
        <Select searchable autoSelectOnBlur aria-label="매입처" placeholder=""
          disabled={readOnly || saving} data={receiptCustomerData} value={header.customcode || null}
          onChange={(value) => {
            const customer = receiptCustomers.find((item) => item.customercode === value);
            selectReceiptCustomer(RECEIPT_HEADER_PICKER_ID, customer || {
              customercode: value || '', customername: receiptCustomerData.find((item) => item.value === value)?.label || '',
            });
          }} />
      </Box>
      <Box className={`${classes.sharedReceiptField} ${classes.pointerField}`}>
        <Text size="xs" fw={700} mb={4}>창고 <span className={codeClasses.required}>*</span></Text>
        <Select searchable autoSelectOnBlur aria-label="창고" placeholder=""
          disabled={readOnly || saving} data={receiptWarehouseData} value={header.warehousecode || null}
          onChange={(value) => {
            const warehouse = unitOptions.warehouse.find((item) => item.code === value);
            selectReceiptWarehouse(RECEIPT_HEADER_PICKER_ID, warehouse || {
              code: value || '', name: receiptWarehouseData.find((item) => item.value === value)?.label || '',
            });
          }} />
      </Box>
      <Box className={classes.sharedReceiptField}>
        <Text size="xs" fw={700} mb={4}>담당자</Text>
        <DeferredHeaderTextInput key={`${selectedReceiptno}:manager:${header.manager || ''}`} ariaLabel="담당자" value={header.manager || ''} maxLength={100} disabled={saving || locked || Boolean(editLock)} title={editLock || undefined} onEditStart={markHeaderTextEdited}
          onCommit={commitReceiptManager} />
      </Box>
    </Box>
  ), [header, readOnly, saving, locked, editLock, changeReceiptField, receiptCustomerData, receiptCustomers, selectReceiptCustomer, receiptWarehouseData, unitOptions.warehouse, selectReceiptWarehouse, selectedReceiptno, markHeaderTextEdited, commitReceiptManager]);
  const filterSidebar = useMemo(() => (
    <Paper component="aside" className={classes.receiptFilterSidebar} withBorder>
        <Group className={classes.receiptFilterHeader} justify="space-between" align="center">
          <Text fw={700}>조회조건</Text>
          <ActionIcon variant="subtle" color="gray" aria-label="조회조건 닫기" onClick={() => setFilterOpen(false)}>
            <IconX size={16} />
          </ActionIcon>
        </Group>
      <Stack gap="sm" className={classes.receiptFilterFields}>
        <Box>
          <Text size="xs" fw={700} mb={5}>입고기간</Text>
          <Stack gap={6}>
            <ErpDateInput type="date" aria-label="입고기간 시작일" value={filterInputs.date_from}
              onChange={(event) => { const { value: nextValue } = event.currentTarget; setFilterInputs((current) => ({ ...current, date_from: nextValue })); }} />
            <ErpDateInput type="date" aria-label="입고기간 종료일" value={filterInputs.date_to}
              onChange={(event) => { const { value: nextValue } = event.currentTarget; setFilterInputs((current) => ({ ...current, date_to: nextValue })); }} />
          </Stack>
        </Box>
        <TextInput label="매입처" placeholder="매입처코드 또는 매입처명" value={filterInputs.customer}
          onChange={(event) => { const { value: nextValue } = event.currentTarget; setFilterInputs((current) => ({ ...current, customer: nextValue })); }}
          onKeyDown={(event) => { if (event.key === 'Enter') runSearch(); }} />
        <TextInput label="창고" placeholder="창고코드 또는 창고명" value={filterInputs.warehouse}
          onChange={(event) => { const { value: nextValue } = event.currentTarget; setFilterInputs((current) => ({ ...current, warehouse: nextValue })); }}
          onKeyDown={(event) => { if (event.key === 'Enter') runSearch(); }} />
        <TextInput label="입고전표번호" placeholder="전표번호" value={filterInputs.receiptno}
          onChange={(event) => { const { value: nextValue } = event.currentTarget; setFilterInputs((current) => ({ ...current, receiptno: nextValue })); }}
          onKeyDown={(event) => { if (event.key === 'Enter') runSearch(); }} />
        </Stack>
    </Paper>
  ), [filterInputs, runSearch]);

  return (
    <Box className={`${sharedClasses.pageShell} ${classes.page} ${simpleTheme.simple}`}>
      <Box component="nav" aria-label="현재 위치" className={classes.pageBreadcrumb}>
        <Group className={classes.breadcrumbTrail} gap={7}>
          <Text component="span" className={classes.breadcrumbParent}>매입</Text>
          <Text component="span" className={classes.breadcrumbChevron}>›</Text>
          <Text component="span" className={classes.breadcrumbCurrent}>매입등록</Text>
        </Group>
        {!filterOpen && (
          <Button className={classes.receiptFilterToggle} variant="subtle" size="xs"
            leftSection={<IconFilter size={15} />} onClick={() => setFilterOpen(true)}>
            조회조건
          </Button>
        )}
      </Box>

      <Box className={`${classes.inboundWorkspace} ${!filterOpen ? classes.inboundWorkspaceExpanded : ''}`}>
        <Box className={classes.inboundPrimaryColumn}>

      {receiptPanel}

      <Box className={classes.workspace}>
        <Paper className={`${sharedClasses.panel} ${codeClasses.codePanel} ${classes.editorPanel}`} withBorder>
          <Group className={codeClasses.codeHeader} justify="space-between" align="center" wrap="wrap" gap="sm">
            <Group gap={9} align="center">
              <Text className={classes.sectionTitle} fw={700}>매입 상세</Text>
              <Badge color="gray" variant="light">{rows.length.toLocaleString()}행</Badge>
              {selectedReceiptno && <Badge color="gray" variant="light">{selectedReceiptno}</Badge>}
            </Group>
            <Group gap={8} align="center">
              {selectedReceiptno && !locked && deleteLock && deleteLockDocs.length > 0 ? (
                <Popover position="bottom-end" shadow="md" withArrow width={320}>
                  <Popover.Target>
                    <Badge component="button" type="button" color="orange" variant="light" className={classes.lockBadgeButton} title="눌러서 삭제를 막는 전표 보기">
                      {deleteLockLabel || '삭제 불가'} ▾
                    </Badge>
                  </Popover.Target>
                  <Popover.Dropdown>
                    <Text size="xs" fw={700} mb={4}>삭제를 막는 전표</Text>
                    <Text size="xs" c="dimmed" mb={6}>{deleteLock}</Text>
                    <BlockingDocList docs={deleteLockDocs} />
                  </Popover.Dropdown>
                </Popover>
              ) : selectedReceiptno && <Badge color={locked ? 'green' : deleteLock ? 'orange' : 'gray'} variant="light" title={!locked && deleteLock ? deleteLock : undefined}>
                {locked ? '수불 확정' : deleteLock ? (deleteLockLabel || '삭제 불가') : '저장됨 · 담당자 수정 가능'}
              </Badge>}
              {selectedIds.length > 0 && <Badge color="gray" variant="light">{selectedIds.length}개 선택</Badge>}
            </Group>
          </Group>

          {receiptHeaderFields}

          <Box className={outboundClasses.detailTabsBar} role="tablist" aria-label="매입 상세 구분">
            <button type="button" role="tab" aria-selected={detailTab === 'details'} className={detailTab === 'details' ? outboundClasses.detailTabActive : outboundClasses.detailTab}
              onClick={() => setDetailTab('details')}>매입 상세 {rows.length.toLocaleString()}건</button>
            <button type="button" role="tab" aria-selected={detailTab === 'expenses'} className={detailTab === 'expenses' ? outboundClasses.detailTabActive : outboundClasses.detailTab}
              onClick={() => setDetailTab('expenses')}>기타비용 {expenses.length.toLocaleString()}건</button>
          </Box>
          {detailTab === 'details' && <>
          <Box className={`${codeClasses.tableWrap} ${(rows.length <= 100 || (selectedReceiptno && rows.length <= 200)) ? classes.savedDetailScroller : ''} ${!detailLoading && !rows.length ? classes.emptyDetailWrap : ''}`} style={{ '--code-table-min-width': `${Math.max(1120, tableWidth)}px` }} onKeyDown={handleTableKeyDown}
            onKeyDownCapture={handleTableKeyDownCapture} onMouseDownCapture={handleTableMouseDownCapture}
            onCopyCapture={handleTableCopyCapture} onCutCapture={handleTableCutCapture} onPasteCapture={handleTablePasteCapture}>
            {detailLoading ? <Box className={classes.receiptLoading}><Loader size="sm" color="red" /></Box> : rows.length ? (
              (rows.length <= 100 || (selectedReceiptno && rows.length <= 200)) ? <>
                <DetailRowsContext.Provider value={rows}>{detailTable}</DetailRowsContext.Provider>
              </> : <DetailRowsContext.Provider value={rows}><TableVirtuoso ref={virtuosoRef} data={rows} style={{ height: '100%' }} components={virtuosoComponents} computeItemKey={(_index, row) => row.id} increaseViewportBy={{ top: 84, bottom: 84 }} fixedHeaderContent={renderDetailHeaderRow} fixedFooterContent={() => <InboundDetailSubtotalRow columns={headerColumns} unitOptions={unitOptions} />} itemContent={rowContent} /></DetailRowsContext.Provider>
            ) : (
              <Table className={`${sharedClasses.table} ${codeClasses.codeTable}`} highlightOnHover withTableBorder withColumnBorders verticalSpacing="xs" horizontalSpacing={0}
                style={{ width: '100%', minWidth: 'var(--code-table-min-width)', tableLayout: 'fixed' }}>
                <Table.Thead>{detailHeaderRow}</Table.Thead>
              </Table>
            )}
            {!detailLoading && !rows.length && (
              selectedReceiptno || readOnly ? (
                <Box className={classes.emptyDetailMessage}>매입 상세가 없습니다.</Box>
              ) : (
                <Box className={`${classes.emptyDetailMessage} ${classes.emptyPasteTarget}`} tabIndex={0} role="textbox" aria-label="매입 상세 붙여넣기" onPaste={handleEmptyDetailPaste}>
                  상단 헤더의 추가를 눌러 품목을 등록하거나, 여기를 클릭하고 엑셀 범위를 붙여넣으세요 (Ctrl+V · 제품번호 칸부터).
                </Box>
              )
            )}
          </Box>
          <InboundDetailSummary rows={rows} unitOptions={unitOptions} />
          </>}
          {detailTab === 'expenses' && <Box className={outboundClasses.expenseTabPanel}>
            <Box ref={expenseWrapRef} onKeyDownCapture={handleExpenseGridKeyDown} onKeyDown={handleExpenseKeyDown} onPasteCapture={handleExpensePasteCapture} className={`${codeClasses.tableWrap} ${outboundClasses.expenseTableWrap} ${expenses.length <= 100 ? classes.savedDetailScroller : ''} ${!expenses.length ? classes.emptyDetailWrap : ''}`}>
              <Box className={classes.detailFillWrap}>
                <ExpenseRowsContext.Provider value={expenseRowsValue}>{expenseTable}</ExpenseRowsContext.Provider>
                {expenses.length > 0 && <DetailSubtotalTable columns={INBOUND_EXPENSE_SUBTOTAL_COLUMNS} values={expenseSubtotalValues(expenseTotals)} widths={expenseWidths} minWidth={expenseTableWidth} split />}
              </Box>
              {!expenses.length && <Box className={classes.emptyDetailMessage}>등록된 기타비용이 없습니다.</Box>}
            </Box>
            <Box className={classes.amountFooter}>
              <span>공급가 <strong>{formatAmount(String(expenseTotals.supply))}원</strong>{' · '}부가세 <strong>{formatAmount(String(expenseTotals.vat))}원</strong>{' · '}합계 <strong>{formatAmount(String(expenseTotals.total))}원</strong></span>
            </Box>
          </Box>}
        </Paper>
      </Box>
        </Box>

        {filterOpen && filterSidebar}
      </Box>

      <ConfirmDeleteModal opened={deleteOpen} onClose={() => { setDeleteOpen(false); setDeleteBlocked(''); }} onConfirm={requestDeleteReceipt} loading={saving} blocked={deleteBlocked}
        title="입고전표를 삭제할까요?" target={selectedReceiptno} message="전표와 상세 내역이 모두 삭제되며" note="삭제한 전표는 복구할 수 없습니다." />

      <CustomerPickerModal opened={customerPickerOpen} onClose={closeCustomerPicker} onSelect={selectCustomer} />
      <MasterOptionPickerModal
        key={expenseCostPickerId || 'expense-cost-closed'}
        opened={Boolean(expenseCostPickerId)}
        onClose={closeExpenseCostPicker}
        title="비용 구분 선택"
        options={expenseOptions}
        onSelect={selectExpenseCostFromPicker}
      />
      <ItemPickerModal opened={itemPickerTarget !== null} onClose={closeItemPicker} onSelect={selectItemFromPicker} />
      <MasterOptionPickerModal
        key={masterPickerTarget ? `${masterPickerTarget.id}:${masterPickerTarget.field}` : 'closed'}
        opened={Boolean(masterPickerTarget)}
        onClose={closeMasterPicker}
        title={masterPickerField === 'qtyunit' ? '수량단위 선택' : masterPickerField === 'unit' ? '단가기준 선택' : masterPickerField === 'material' ? '강종 선택' : masterPickerField === 'surface' ? '표면 선택' : '창고 선택'}
        options={masterPickerOptions}
        onSelect={selectMasterOption}
      />
    </Box>
  );
}
