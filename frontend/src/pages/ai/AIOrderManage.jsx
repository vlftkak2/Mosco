import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import axios from 'axios';
import { ActionIcon, Autocomplete, Box, Button, Group, Modal as MantineModal, Pagination, Paper, Popover, Select, Stack, Text, TextInput } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import {
  IconAlertTriangle, IconCheck, IconCircleCheck, IconFileText, IconPencil, IconFilter, IconHelpCircle, IconListDetails, IconPackages,
  IconProgress, IconSearch, IconSparkles, IconX,
} from '@tabler/icons-react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import ErpDateInput from '../../components/common/ErpDateInput';
import PickerModal, { PickerEmpty, pickerClasses } from '../../components/common/PickerModal';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import usePageReactivated from '../../components/common/usePageReactivated';
import { clearAIOrderDraft, readAIOrderDraft, writeAIOrderDraft } from './AIOrderDraft';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import inboundClasses from '../../styles/pages/InboundRegister.module.css';
import classes from '../../styles/pages/AIOrderRegistry.module.css';
import { CodePickerModal, CodeSuggestInput, ItemNameAutocomplete, ItemNameSuggestInput, ItemPickerModal, findMasterItemName, loadCodeOptions } from './AIItemNameLookup';
import manageClasses from '../../styles/pages/AIOrderManage.module.css';
import ConfirmDeleteModal from '../../components/common/ConfirmDeleteModal';
import UnsavedConfirmModal from '../../components/common/UnsavedConfirmModal';
import confirmClasses from '../../styles/components/ConfirmDeleteModal.module.css';
import ConfirmActionModal from '../../components/common/ConfirmActionModal';
import { apiErrorMessage } from '../../utils/apiError';
import { kstDate } from '../../utils/dateFormat';
import { useUnsavedChanges } from '../../utils/dirtyRegistry';
import useExcelGrid from './useExcelGrid';
import { withJosa } from '../../utils/josa';

// 서버 목록 API 의 page_size 상한(200)과 맞춘다 (AIOrderManage_routes.list_confirmed)
const PAGE_SIZE_OPTIONS = [
  { value: '15', label: '15개씩' },
  { value: '50', label: '50개씩' },
  { value: '100', label: '100개씩' },
  { value: '200', label: '200개씩' },
];
const DETAIL_NAV_FIELDS = ['itemname', 'steelgrade', 'surface', 'thickness', 'width', 'length', 'quantity', 'weight_kg', 'notes'];
const ORDER_COLUMNS = [
  { key: 'orderdate', label: '주문일자', width: 105, minWidth: 78 },
  { key: 'orderid', label: '주문번호', width: 160, minWidth: 140 },
  { key: 'buyer', label: '발주처', width: 105, minWidth: 80 },
  { key: 'receiver', label: '수신처', width: 70, minWidth: 70 },
  { key: 'duedate', label: '납기일', width: 96, minWidth: 90 },
  { key: 'deliverylocation', label: '납품장소', width: 170, minWidth: 100 },
  { key: 'detailcount', label: '상세건수', width: 60, minWidth: 60 },
  { key: 'weight', label: '주문중량(KG)', width: 84, minWidth: 70 },
  { key: 'progress', label: '진행', width: 92, minWidth: 70 },
  { key: 'notes', label: '비고', width: 110, minWidth: 100 },
  { key: 'created_by', label: '등록자', width: 80, minWidth: 70 },
  { key: 'updated_by', label: '수정자', width: 80, minWidth: 70 },
];
const ORDER_TABLE_MIN_WIDTH = 1315;
const DETAIL_TABLE_MIN_WIDTH = 1120;
// 재고매칭(현재고 연결) 칼럼: 가공 최적화의 원자재 후보 추천으로 대신해서 숨김. 다시 쓰려면 true (소스는 그대로 둠)
const SHOW_STOCK_MATCH = false;
const DETAIL_COLUMNS_ALL = [
  { key: 'select', label: '', width: 40, minWidth: 34 },
  { key: 'lineno', label: '순번', width: 40, minWidth: 40 },
  { key: 'itemname', label: '품명', width: 75, minWidth: 75, required: true },
  { key: 'steelgrade', label: '강종', width: 70, minWidth: 55, required: true },
  { key: 'surface', label: '표면', width: 60, minWidth: 50 },
  { key: 'thickness', label: '두께', width: 50, minWidth: 50, required: true },
  { key: 'width', label: '폭', width: 50, minWidth: 50, required: true },
  { key: 'length', label: '길이', width: 50, minWidth: 50 },
  { key: 'quantity', label: '수량', width: 50, minWidth: 50, required: true },
  { key: 'weight_kg', label: '중량(KG)', width: 72, minWidth: 60, required: true },
  { key: 'stock', label: '재고매칭', width: 120, minWidth: 80 },
  { key: 'progress', label: '진행', width: 92, minWidth: 70 },
  { key: 'notes', label: '비고', width: 125, minWidth: 80 },
];
const DETAIL_COLUMNS = DETAIL_COLUMNS_ALL.filter((column) => SHOW_STOCK_MATCH || column.key !== 'stock');
const createDefaultOrderFilters = (orderNo = '', orderDate = '') => {
  const hasOrderDate = /^\d{4}-\d{2}-\d{2}$/.test(orderDate);
  return {
    // 일반 메뉴 진입은 날짜 제한 없이 전체 주문을 조회한다.
    // AI 주문확정에서 전달된 주문일은 시작일에 반영한다.
    from: hasOrderDate ? orderDate : '',
    to: '',
    customer: '',
    orderNo,
    progress: 'ALL',
  };
};
const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });

const dateText = (value) => value ? String(value).slice(0, 10) : '';
const number = (value) => Number(value || 0).toLocaleString('ko-KR');
const dimension = (value) => (value === null || value === undefined || value === ''
  ? '' : Number(value).toLocaleString('ko-KR', { maximumFractionDigits: 2 }));
const STOCK_MATCH_PAGE_SIZE = 50;
// Stock source type shown as 입고유형 (same wording as the outbound stock picker).
const STOCK_SOURCE_LABELS = { OPENING: '기초', INBOUND: '입고', PROCESS: '가공' };
// Stock matching modal search conditions (empty = not applied).
// nameExact: 품명 일치 검색 (창을 열 때 주문 품명 · 자동완성에서 고른 품명). 직접 고쳐 쓰면 포함 검색
const EMPTY_STOCK_FILTERS = { name: '', nameExact: false, productname: '', steelgrade: '', surface: '', thicknessFrom: '', thicknessTo: '', width: '', length: '', warehouse: '' };
const STOCK_MATCH_PAGE_OPTIONS = [
  { value: '25', label: '25개씩' }, { value: '50', label: '50개씩' }, { value: '100', label: '100개씩' },
];
// Stock matching modal columns (widths can be dragged; see resizeMatchColumn).
const MATCH_COLUMNS = [
  { key: 'select', label: '선택', width: 44, minWidth: 40, align: 'center' },
  { key: 'itemname', label: '품명', width: 130, minWidth: 70 },
  { key: 'productname', label: '제품명', width: 110, minWidth: 60 },
  { key: 'material', label: '강종', width: 80, minWidth: 50 },
  { key: 'surface', label: '표면', width: 80, minWidth: 50 },
  { key: 'thickness', label: '두께', width: 66, minWidth: 50, align: 'right' },
  { key: 'width', label: '폭', width: 76, minWidth: 50, align: 'right' },
  { key: 'length', label: '길이', width: 76, minWidth: 50, align: 'right' },
  { key: 'warehouse', label: '창고', width: 120, minWidth: 60 },
  { key: 'qty', label: '현재고 수량', width: 92, minWidth: 60, align: 'right' },
  { key: 'weight', label: '중량(KG)', width: 92, minWidth: 60, align: 'right' },
  { key: 'sourceno', label: '원천전표', width: 160, minWidth: 140 },
  { key: 'sourcetype', label: '입고유형', width: 70, minWidth: 50, align: 'center' },
  { key: 'receiptdate', label: '입고일자', width: 92, minWidth: 70, align: 'center' },
  { key: 'sourceline', label: '순번', width: 56, minWidth: 40, align: 'center' },
];
// 두께는 정수여도 소수 한 자리까지 보이게 (1 → 1.0)
const thicknessText = (value) => {
  if (value === null || value === undefined || value === '') return '';
  const text = String(value).replaceAll(',', '').trim();
  return /^\d+$/.test(text) ? `${text}.0` : text;
};
// 강종 · 표면 칸 → 공통코드 그룹 (자동맞춤 + 돋보기 선택 창)
const CODE_FIELDS = { steelgrade: { group: 'MATERIAL', title: '강종 선택' }, surface: { group: 'SURFACE', title: '표면 선택' } };
const formatNumericValue = (value) => {
  const raw = String(value ?? '');
  if (!raw) return '';
  const [integer, fraction] = raw.split('.');
  const grouped = integer.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return fraction === undefined ? grouped : `${grouped}.${fraction}`;
};
const errorMessage = (error, fallback) => apiErrorMessage(error, fallback);
const stockKey = (source) => [source.sourcetype, source.sourceno, source.sourceline].join('|');
// 시트 주문 품목에 이 재고를 가공할 수 없으면 이유 (서버 stock_fit_problem 과 같은 규칙)
// 기본: 제품 폭 ≤ 재고 폭 · 제품 길이 ≤ 재고 길이 / 90도 회전: 제품 폭 ≤ 재고 길이 · 제품 길이 ≤ 재고 폭
// 코일 주문(길이 없음)은 검사하지 않고, 코일 재고(길이 없음)는 폭만 본다
const mmText = (value) => Number(value).toLocaleString('ko-KR', { maximumFractionDigits: 1 });
const stockFitProblem = (item, stock) => {
  const iw = Number(item?.width) || 0;
  const il = Number(item?.length) || 0;
  const sw = Number(stock?.width) || 0;
  const sl = Number(stock?.length) || 0;
  const eps = 1e-6;
  if (iw <= 0 || il <= 0) return null;
  if (sl <= 0) return sw + eps >= iw ? null : `재고 폭 ${mmText(sw)}mm가 제품 폭 ${mmText(iw)}mm보다 좁아 가공할 수 없습니다`;
  if ((iw <= sw + eps && il <= sl + eps) || (iw <= sl + eps && il <= sw + eps)) return null;
  const parts = [];
  if (iw > sw + eps) parts.push(`재고 폭 ${mmText(sw)}mm가 제품 폭 ${mmText(iw)}mm보다 좁아`);
  if (il > sl + eps) parts.push(`재고 길이 ${mmText(sl)}mm가 제품 길이 ${mmText(il)}mm보다 짧아`);
  return `${parts.join(' · ') || '90도 회전해도 제품이 들어가지 않아'} 가공할 수 없습니다`;
};
const stockSize = (source) => [source.thickness, source.width, source.length]
  .filter((value, index) => value !== null && value !== undefined && value !== '' && !(index === 2 && Number(value) === 0))
  .map(dimension)
  .join(' × ');
// 주문 진행 (품목 진행상태를 모은 값) · 품목 진행상태는 가공 최적화가 관리한다
const DRAFT_ID = '__draft__';
// 주문 상세 캐시 (주문 클릭 시 바로 표시 · 뒤에서 다시 받아 갱신)
// 캐시 주인 = 회사 + 로그인 사용자: 로그아웃 뒤 다른 사용자로 로그인하면 이전 캐시를 버린다 (모듈 변수라 화면을 닫아도 남으므로)
const orderDetailCache = new Map();
const detailInflight = new Map();     // orderid → 받는 중인 요청 (미리 받기 · 선택 · 마우스 올림이 같은 요청을 함께 기다린다)
const detailFetchedAt = new Map();    // orderid → 서버에서 받은 시각 (방금 받았으면 선택할 때 다시 받지 않음)
const DETAIL_FRESH_MS = 3000;
const cacheOwner = () => {
  try { return `${localStorage.getItem('user_company') || ''}|${localStorage.getItem('user_email') || ''}`; } catch { return ''; }
};
let detailCacheOwner = null;
const detailCache = () => {
  const owner = cacheOwner();
  if (owner !== detailCacheOwner) {
    orderDetailCache.clear();
    detailInflight.clear();
    detailFetchedAt.clear();
    detailCacheOwner = owner;
  }
  return orderDetailCache;
};
// 주문 상세 받기: 같은 주문을 받는 중이면 그 요청을 같이 쓴다 (중복 GET 없음).
// fresh = 저장 · 보내기 등 바꾼 직후: 바꾸기 전에 시작한 요청을 쓰지 않고 새로 받는다
const fetchOrderDetail = (orderid, { fresh = false } = {}) => {
  const cache = detailCache();
  const running = detailInflight.get(orderid);
  if (running && !fresh) return running;
  const owner = detailCacheOwner;
  const promise = axios.get(`/api/ai-order/confirmed/${encodeURIComponent(orderid)}`, authConfig())
    .then(({ data }) => {
      // 받는 사이 로그인 사용자가 바뀌었거나 더 새 요청이 시작됐으면 캐시에 넣지 않는다
      if (detailCacheOwner === owner && detailInflight.get(orderid) === promise) {
        cache.set(orderid, data);
        detailFetchedAt.set(orderid, Date.now());
      }
      return data;
    })
    .finally(() => { if (detailInflight.get(orderid) === promise) detailInflight.delete(orderid); });
  detailInflight.set(orderid, promise);
  return promise;
};
// 주문 상세 미리 받기 (이미 받았거나 받는 중이면 건너뜀). 누르면 캐시로 바로 보인다.
const prefetchOrderDetail = (orderid) => {
  if (!orderid || orderid === DRAFT_ID || detailCache().has(orderid) || detailInflight.has(orderid)) return;
  fetchOrderDetail(orderid).catch(() => { /* 누를 때 다시 받는다 */ });
};
const PREFETCH_DETAIL_COUNT = 4;   // 많이 받으면 사용자가 바로 누른 상세가 그 뒤에 줄을 선다 (나머지는 행에 마우스를 올릴 때 받음)
const buildItemDrafts = (orderid, detail) => (detail?.header?.orderid === orderid && Array.isArray(detail.items)
  ? detail.items.map((item, index) => ({ ...toItemDraft(item), _rowKey: item.lineno ? `saved-${orderid}-${item.lineno}` : `draft-${index}` }))
  : []);
const ORDER_PROGRESS = {
  DRAFT: { label: '저장 전', tone: 'amber' },
  NONE: { label: '미전송', tone: 'gray' }, PARTIAL: { label: '일부 전송', tone: 'amber' },
  SENT: { label: '최적화 진행', tone: 'blue' }, DONE: { label: '가공 완료', tone: 'green' },
};
// 위 상태 카드 (누르면 그 상태만 조회): 전체 · 미전송 · 일부 전송 · 최적화 진행 · 가공 완료
const PROGRESS_CARDS = [
  { key: 'ALL', label: '전체 주문', icon: IconListDetails },
  { key: 'NONE', label: '미전송', icon: IconFileText },
  { key: 'PARTIAL', label: '일부 전송', icon: IconProgress },
  { key: 'SENT', label: '최적화 진행', icon: IconSparkles },
  { key: 'DONE', label: '가공 완료', icon: IconCircleCheck },
];
const LINE_PROGRESS = {
  WAITING: { label: '최적화 대기', tone: 'blue' }, PLANNED: { label: '계획확정', tone: 'violet' }, DONE: { label: '가공완료', tone: 'green' },
};
const isLocked = (item) => Boolean(item?.optimize_status && item.optimize_status !== 'NONE');
const EDIT_KEYS = ['itemname', 'steelgrade', 'surface', 'thickness', 'width', 'length', 'quantity', 'weight_kg', 'notes'];
// 저장하지 않은 상세 변경: 화면에 처음 만든 품목 행(base)과 지금 행(drafts) 비교 (DB 원값과 비교하면 원문 수량 등이 변경으로 잘못 잡힌다)
// 고치지 않았으면 같은 배열이라 바로 false (행마다 비교하지 않음)
const draftsChanged = (drafts, base) => {
  if (drafts === base) return false;
  if (drafts.length !== base.length) return true;
  const saved = new Map(base.map((row) => [row._rowKey, row]));
  return drafts.some((row) => {
    const original = row.lineno ? saved.get(row._rowKey) : null;
    return !original || EDIT_KEYS.some((key) => String(row[key] ?? '') !== String(original[key] ?? ''));
  });
};
// 주문 삭제 불가 사유 (서버 cancel_order 와 같은 규칙: 미전송(NONE)이 아닌 품목이 하나라도 있으면 삭제 불가)
// 목록의 주문 진행(progress)은 품목 상태를 모은 값이라 NONE 이 아니면 곧 보낸 품목이 있다는 뜻. 상세를 받았으면 상세 품목도 본다
const orderDeleteBlockReason = (order, items) => {
  if (!order || order.isDraft) return '';
  const sent = (order.progress && order.progress !== 'NONE') || (items || []).some((row) => row.optimize_status && row.optimize_status !== 'NONE');
  return sent ? '가공 최적화로 보낸 품목이 있어 주문을 삭제할 수 없습니다. 품목을 모두 [보내기 취소]한 뒤 삭제해 주세요.' : '';
};
// 저장된 품목 → 화면 편집값 (수량·중량은 숫자가 없으면 원문 값을 보여준다)
const toItemDraft = (item) => ({
  ...item,
  itemname: item.itemname || '',
  steelgrade: item.steelgrade || '',
  surface: item.surface || '',
  size: item.size || '',
  thickness: thicknessText(item.thickness),
  width: item.width ?? '',
  length: item.length ?? '',
  quantity: item.quantity ?? item.quantity_raw ?? '',
  quantity_unit: item.quantity_unit || '',
  weight_kg: item.weight_kg ?? item.weight_raw ?? '',
  notes: item.notes || '',
  stock_matches: Array.isArray(item.stock_matches) ? item.stock_matches : [],
  optimize_status: item.optimize_status || 'NONE',
});

function Badge({ value, tone = 'blue' }) {
  return <span className={`${manageClasses.status} ${manageClasses[`status_${tone}`] || manageClasses.status_gray}`}>{value}</span>;
}

// 진행 상태 안내 (서버 상태 변경 규칙 기준: AIOrderManage.py · AIOrderOptimization.py)
const LINE_PROGRESS_GUIDE = [
  { tone: 'gray', label: '미전송', desc: '가공 최적화 요청 전 품목',
    lines: ['품목 정보 수정, 삭제를 할 수 있습니다.', <><b>[가공 최적화로 보내기]</b> 시 최적화 대기로 전환됩니다.</>] },
  { tone: 'blue', label: '최적화 대기', desc: '가공 최적화 요청 완료, 계획 수립 대기',
    lines: ['품목 정보가 잠기며 수정할 수 없습니다.',
      <><b>[보내기 취소]</b> 또는 가공 최적화의 <b>[돌려보내기]</b> 시 미전송으로 전환됩니다. 계획에 포함된 품목은 계획을 먼저 삭제해야 합니다.</>,
      <>가공 최적화에서 <b>[계획 확정]</b> 시 계획확정으로 전환됩니다. 임시저장은 상태를 변경하지 않습니다.</>] },
  { tone: 'violet', label: '계획확정', desc: '가공 계획 확정 및 원자재 배정 완료',
    lines: [<>가공 최적화에서 <b>[계획 취소]</b> 시 최적화 대기로 전환되며, 배정된 원자재는 해제됩니다.</>] },
  { tone: 'green', label: '가공완료', desc: '가공 작업 완료',
    lines: ['자동 전환 기능은 준비 중입니다.'] },
];
const ORDER_PROGRESS_GUIDE = [
  { tone: 'amber', label: '저장 전', desc: 'AI 주문서인식 결과, 저장 전',
    lines: [<><b>[저장]</b> 시 주문번호가 발급되고 미전송으로 등록됩니다.</>] },
  { tone: 'gray', label: '미전송', desc: '모든 품목이 미전송', lines: ['주문을 삭제할 수 있습니다.'] },
  { tone: 'amber', label: '일부 전송', desc: '일부 품목만 가공 최적화 요청', lines: ['요청된 품목이 있으면 주문을 삭제할 수 없습니다.'] },
  { tone: 'blue', label: '최적화 진행', desc: '모든 품목 가공 최적화 요청', lines: [<><b>[가공 최적화 이동]</b>으로 해당 품목을 바로 확인할 수 있습니다.</>] },
  { tone: 'green', label: '가공 완료', desc: '모든 품목 가공 완료', lines: [] },
];
function ProgressGuideList({ items }) {
  return items.map((item) => <div key={item.label} className={manageClasses.guideItem}>
    <div className={manageClasses.guideHead}>
      <span className={`${manageClasses.status} ${manageClasses[`status_${item.tone}`]}`}>{item.label}</span>
      <span>{item.desc}</span>
    </div>
    {item.lines.length > 0 && <ul className={manageClasses.guideBox}>{item.lines.map((line, index) => <li key={index}>{line}</li>)}</ul>}
  </div>);
}
function ProgressGuideModal({ onClose }) {
  return <Modal title="진행 상태 안내" onClose={onClose} className={manageClasses.guideModal}
    actions={<button type="button" className={`${manageClasses.btn} ${manageClasses.btnLine}`} onClick={onClose}>닫기</button>}>
    <div className={manageClasses.guideSection}>
      <h3 className={manageClasses.guideSectionTitle}>품목 (주문 상세)</h3>
      <p className={manageClasses.guideHint}>미전송 → 최적화 대기 → 계획확정 → 가공완료</p>
      <ProgressGuideList items={LINE_PROGRESS_GUIDE} />
    </div>
    <div className={manageClasses.guideSection}>
      <h3 className={manageClasses.guideSectionTitle}>주문 (주문 기본)</h3>
      <p className={manageClasses.guideHint}>주문 상태는 품목 상태에 따라 자동으로 결정됩니다.</p>
      <ProgressGuideList items={ORDER_PROGRESS_GUIDE} />
    </div>
  </Modal>;
}

function Modal({ title, subtitle, children, actions, onClose, className = '' }) {
  useEffect(() => {
    const handleKeyDown = (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onClose]);

  // body 로 띄워서 화면 전체(사이드바·헤더 위) 기준 가운데에 오게 한다
  return createPortal(<div className={manageClasses.backdrop} onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <section className={`${manageClasses.modal} ${className}`} role="dialog" aria-modal="true" aria-label={title}>
      <header className={manageClasses.modalHeader}>
        <div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>
        <button type="button" className={manageClasses.modalClose} aria-label="닫기" onClick={onClose}><IconX size={18} /></button>
      </header>
      <div className={manageClasses.modalBody}>{children}</div>
      {actions && <footer className={manageClasses.modalFooter}>{actions}</footer>}
    </section>
  </div>, document.body);
}

export default function AIOrderManage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const initialOrderId = searchParams.get('orderid')?.trim() || '';
  const initialOrderDate = searchParams.get('orderdate')?.trim() || '';
  const [orders, setOrders] = useState([]);
  const [itemPickerRowKey, setItemPickerRowKey] = useState('');
  const [codeOptions, setCodeOptions] = useState({ steelgrade: [], surface: [] }); // 강종 · 표면 공통코드
  const [codePicker, setCodePicker] = useState(null); // { rowKey, field }
  useEffect(() => {
    let alive = true;
    Promise.all([loadCodeOptions(CODE_FIELDS.steelgrade.group), loadCodeOptions(CODE_FIELDS.surface.group)])
      .then(([steel, surface]) => { if (alive) setCodeOptions({ steelgrade: steel, surface }); })
      .catch(() => { /* 코드 목록을 못 받아도 직접 입력은 된다 */ });
    return () => { alive = false; };
  }, []);
  const [guideOpen, setGuideOpen] = useState(false);
  const [total, setTotal] = useState(0);
  const [selectedId, setSelectedId] = useState('');
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [itemDrafts, setItemDrafts] = useState([]);
  // 상세에서 처음 만든 품목 행 (저장하지 않은 변경 비교 기준 · itemDrafts 와 항상 같이 바꾼다)
  const [draftBase, setDraftBase] = useState(itemDrafts);
  const [selectedItemKeys, setSelectedItemKeys] = useState([]);
  const nextDraftKey = useRef(1);
  const itemSelectionAnchor = useRef(null);
  const ordersScrollRef = useRef(null);
  const ordersHorizontalScrollRef = useRef(null);
  const [orderColumnWidths, setOrderColumnWidths] = useState({});
  const [detailColumnWidths, setDetailColumnWidths] = useState({});
  const [matchColumnWidths, setMatchColumnWidths] = useState({});
  const [filterOpen, setFilterOpen] = useState(true);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(15);
  const [applied, setApplied] = useState(() => createDefaultOrderFilters(initialOrderId, initialOrderDate));
  const [progressCounts, setProgressCounts] = useState(null);   // 상태 카드 건수 (진행상태 조건만 뺀 같은 조건)
  const [draftFilters, setDraftFilters] = useState(() => createDefaultOrderFilters(initialOrderId, initialOrderDate));
  const [modal, setModal] = useState(null);
  // AI 주문서인식에서 넘어온 저장 전 주문 (저장하면 사라진다)
  const [orderDraft, setOrderDraft] = useState(() => readAIOrderDraft());
  const draftRow = useMemo(() => orderDraft ? {
    orderid: DRAFT_ID, isDraft: true, progress: 'DRAFT',
    orderdate: orderDraft.header?.order_date || '', duedate: orderDraft.header?.due_date || '',
    buyer: orderDraft.header?.buyer || '', recipient: orderDraft.header?.recipient || '',
    deliverylocation: orderDraft.header?.delivery_location || '',
    item_count: orderDraft.items.length,
    total_weight: orderDraft.items.reduce((sum, item) => sum + (Number(item.weight_kg) || 0), 0),
  } : null, [orderDraft]);
  const displayOrders = useMemo(() => (draftRow ? [draftRow, ...orders] : orders), [draftRow, orders]);
  const selectedOrder = displayOrders.find(({ orderid }) => orderid === selectedId) || null;
  const isDraftSelected = Boolean(selectedOrder?.isDraft);
  // 저장 전 주문을 고치는 동안 내용을 보관 → 다른 화면에 다녀와도 그대로 (탭을 닫으면 지워짐)
  useEffect(() => {
    if (selectedId !== DRAFT_ID || !orderDraft || detail?.header?.orderid !== DRAFT_ID) return;
    writeAIOrderDraft({
      ...orderDraft,
      items: itemDrafts.map((row) => ({
        source_product_name: row.itemname || null, steel_grade: row.steelgrade || null, surface: row.surface || null,
        spec_raw: row.size || null, thickness: row.thickness, width: row.width, length: row.length,
        quantity: row.quantity, quantity_unit: row.quantity_unit || null, weight_kg: row.weight_kg,
        notes: row.notes || null, quantity_raw: row.quantity_raw ?? null, weight_raw: row.weight_raw ?? null,
      })),
    });
  }, [itemDrafts, selectedId, orderDraft, detail]);
  // 보내기 / 보내기 취소 대상: 체크한 품목(없으면 전체) 중 해당 상태인 품목이 있을 때만 버튼을 켠다
  const optimizeTargets = useMemo(() => {
    const picked = selectedItemKeys.length ? itemDrafts.filter((row) => selectedItemKeys.includes(row._rowKey)) : itemDrafts;
    return {
      send: picked.some((row) => row.lineno && row.optimize_status === 'NONE'),
      // 가공 최적화에서 임시저장 · 계획확정한 계획에 들어간 품목은 되돌릴 수 없다 (계획을 먼저 삭제 · 취소)
      recall: picked.some((row) => row.lineno && row.optimize_status === 'WAITING' && !row.plan),
      recallInPlan: picked.some((row) => row.lineno && row.optimize_status === 'WAITING' && row.plan),
    };
  }, [itemDrafts, selectedItemKeys]);
  const detailWeight = useMemo(() => itemDrafts.reduce((sum, item) => {
    const value = Number(item.weight_kg || 0);
    return Number.isFinite(value) ? sum + value : sum;
  }, 0), [itemDrafts]);
  // The bottom scrollbar drives the table (the table itself hides its horizontal scrollbar).
  // The table position we last applied is remembered, so the table's resulting scroll event is
  // recognised as our own and never written back to the scrollbar. Writing it back interrupted
  // the browser's smooth scroll when the scrollbar track was clicked, and fought with dragging.
  // The table only updates the scrollbar when it moved by itself (e.g. Tab focus into a cell).
  const appliedTableScrollLeftRef = useRef(0);
  const syncOrdersFromScrollbar = (event) => {
    const table = ordersScrollRef.current;
    if (!table) return;
    table.scrollLeft = event.currentTarget.scrollLeft;
    appliedTableScrollLeftRef.current = table.scrollLeft;
  };
  const syncScrollbarFromOrders = (event) => {
    const table = event.currentTarget;
    if (Math.abs(table.scrollLeft - appliedTableScrollLeftRef.current) <= 1) return;
    appliedTableScrollLeftRef.current = table.scrollLeft;
    const scrollbar = ordersHorizontalScrollRef.current;
    if (scrollbar) scrollbar.scrollLeft = table.scrollLeft;
  };
  const resizeTableColumn = (event, tableType, column) => {
    event.preventDefault();
    event.stopPropagation();
    const columns = tableType === 'orders' ? ORDER_COLUMNS : DETAIL_COLUMNS;
    const widthState = tableType === 'orders' ? orderColumnWidths : detailColumnWidths;
    const setWidthState = tableType === 'orders' ? setOrderColumnWidths : setDetailColumnWidths;
    // 그릴 때와 같은 최소 너비 (다르면 끌기 시작하는 순간 표 전체가 갑자기 커진다)
    const minTableWidth = tableType === 'orders' ? ORDER_TABLE_MIN_WIDTH : DETAIL_TABLE_MIN_WIDTH;
    const startX = event.clientX;
    const startWidth = widthState[column.key] ?? column.width;
    const table = event.currentTarget.closest('table');
    const widthOf = (item) => widthState[item.key] ?? item.width;
    const startTableWidth = Math.max(minTableWidth, columns.reduce((sum, item) => sum + widthOf(item), 0), table?.clientWidth || 0);
    let nextWidth = startWidth;
    let animationFrame = 0;

    const applyWidth = () => {
      const tableWidth = Math.max(minTableWidth, startTableWidth + nextWidth - startWidth);
      const targetColumn = table?.querySelector(`col[data-column-key="${column.key}"]`);
      if (targetColumn) targetColumn.style.width = `${nextWidth}px`;
      if (table) {
        table.style.width = `max(100%, ${tableWidth}px)`;
        table.style.minWidth = `${tableWidth}px`;
      }
      if (tableType === 'orders' && ordersHorizontalScrollRef.current?.firstElementChild) {
        ordersHorizontalScrollRef.current.firstElementChild.style.width = `${Math.max(tableWidth, ordersScrollRef.current?.clientWidth || 0)}px`;
      }
    };
    const move = (pointerEvent) => {
      nextWidth = Math.max(column.minWidth, Math.min(1200, startWidth + pointerEvent.clientX - startX));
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
      setWidthState((current) => ({ ...current, [column.key]: nextWidth }));
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', finish);
    window.addEventListener('pointercancel', finish);
  };
  const resizeMatchColumn = (event, column) => {
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const startWidth = matchColumnWidths[column.key] ?? column.width;
    const table = event.currentTarget.closest('table');
    const otherWidth = MATCH_COLUMNS.reduce((sum, item) => (item.key === column.key ? sum : sum + (matchColumnWidths[item.key] ?? item.width)), 0);
    let nextWidth = startWidth;
    let frame = 0;
    const apply = () => {
      const col = table?.querySelector(`col[data-column-key="${column.key}"]`);
      if (col) col.style.width = `${nextWidth}px`;
      if (table) table.style.width = `${otherWidth + nextWidth}px`;
    };
    const move = (pointerEvent) => {
      nextWidth = Math.max(column.minWidth, Math.min(600, startWidth + pointerEvent.clientX - startX));
      if (!frame) frame = window.requestAnimationFrame(() => { frame = 0; apply(); });
    };
    const finish = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', finish);
      window.removeEventListener('pointercancel', finish);
      if (frame) window.cancelAnimationFrame(frame);
      apply();
      setMatchColumnWidths((current) => ({ ...current, [column.key]: nextWidth }));
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', finish);
    window.addEventListener('pointercancel', finish);
  };
  const matchTableWidth = MATCH_COLUMNS.reduce((sum, column) => sum + (matchColumnWidths[column.key] ?? column.width), 0);
  const orderTableWidth = Math.max(ORDER_TABLE_MIN_WIDTH, ORDER_COLUMNS.reduce((sum, column) => sum + (orderColumnWidths[column.key] ?? column.width), 0));
  const detailTableWidth = Math.max(DETAIL_TABLE_MIN_WIDTH, DETAIL_COLUMNS.reduce((sum, column) => sum + (detailColumnWidths[column.key] ?? column.width), 0));

  // 상세 → 품목 편집 행. 주문을 누를 때(selectOrder)는 같은 렌더에서 바로 만들어 두므로 여기서는 건너뛴다 (렌더 1번으로 표시)
  const draftSourceRef = useRef({ id: undefined, detail: undefined });
  // 품목 행을 만든 상세의 버전: 저장할 때 보내 그 사이 다른 사람이 바꿨으면 서버가 막는다 (주문 정보만 바꾼 경우는 그대로)
  const draftVersionRef = useRef(null);
  useEffect(() => {
    if (draftSourceRef.current.id === selectedId && draftSourceRef.current.detail === detail) return;
    draftSourceRef.current = { id: selectedId, detail };
    draftVersionRef.current = detail?.version ?? null;
    setSelectedItemKeys([]);
    const rows = buildItemDrafts(selectedId, detail);
    setItemDrafts(rows);
    setDraftBase(rows);
  }, [selectedId, detail]);
  // 저장하지 않은 상세 변경 (저장 전 주문은 내용을 따로 보관하므로 제외) · 품목 행이 바뀔 때만 다시 계산
  const itemsDirty = useMemo(() => selectedId !== DRAFT_ID && draftsChanged(itemDrafts, draftBase), [selectedId, itemDrafts, draftBase]);
  useUnsavedChanges(itemsDirty);   // 탭 닫기 · 브라우저 닫기 · 새로고침 전에 확인
  // 주문 삭제 불가 사유 (불러온 품목 기준 · 없으면 '')
  const deleteBlockReason = useMemo(() => orderDeleteBlockReason(selectedOrder, draftBase), [selectedOrder, draftBase]);
  // 저장하지 않은 상세 변경이 있으면 묻고, [이동]을 누르면 action 실행 (변경이 없으면 바로 실행 → 추가 렌더 없음)
  const [discardAsk, setDiscardAsk] = useState(null);   // { message, action }
  const withDiscardCheck = (action, message = '다른 주문으로 이동하면 고친 상세 품목이 사라집니다.') => {
    if (!itemsDirty) { action(); return; }
    setDiscardAsk({ message, action });
  };
  // 주문 행 클릭: 선택 · 상세(캐시) · 품목 행을 한 번에 바꿔 누르자마자 보이게 (최신 상세는 뒤에서 받아 바뀐 경우만 다시 그림)
  const switchOrder = (orderid) => {
    const cached = detailCache().get(orderid) || null;
    draftSourceRef.current = { id: orderid, detail: cached };
    draftVersionRef.current = cached?.version ?? null;
    setSelectedId(orderid);
    setDetail(cached);
    setDetailLoading(!cached);
    setSelectedItemKeys([]);
    const rows = buildItemDrafts(orderid, cached);
    setItemDrafts(rows);
    setDraftBase(rows);
  };
  const selectOrder = (orderid) => {
    if (orderid === selectedId) return;
    withDiscardCheck(() => switchOrder(orderid));
  };
  const notify = useCallback((message, title, color = 'orange') => {
    notifications.show({ title, message, color });
  }, []);
  // 저장 직후 보여 줄 주문: 전체 목록(조회조건 그대로)에서 그 주문이 있는 쪽으로 가서 선택 · 스크롤
  const focusOrderRef = useRef('');
  const scrollToOrderRef = useRef('');
  const loadOrders = useCallback(async () => {
    setLoading(true);
    const focus = focusOrderRef.current;
    focusOrderRef.current = '';
    try {
      const params = Object.fromEntries(Object.entries({
        start_date: applied.from,
        end_date: applied.to,
        buyer: applied.customer,
        orderid: applied.orderNo,
        progress: applied.progress && applied.progress !== 'ALL' ? applied.progress : '',
      }).filter(([, value]) => value));
      const { data } = await axios.get('/api/ai-order/confirmed', {
        ...authConfig(), params: { ...params, page, page_size: pageSize, ...(focus ? { focus } : {}) },
      });
      const rows = Array.isArray(data?.items) ? data.items : [];
      setOrders(rows);
      setTotal(Number(data?.total || 0));
      setProgressCounts(data?.progress_counts || null);
      if (focus && rows.some((row) => row.orderid === focus)) {
        if (Number(data?.page) && Number(data.page) !== page) setPage(Number(data.page));
        setSelectedId(focus);
        scrollToOrderRef.current = focus;
        return;
      }
      setSelectedId((current) => (current === DRAFT_ID && readAIOrderDraft()) || rows.some((row) => row.orderid === current)
        ? current : (readAIOrderDraft() ? DRAFT_ID : (rows[0]?.orderid || '')));
    } catch (error) {
      notify(errorMessage(error, '확정 주문을 불러오지 못했습니다. 다시 조회해 주세요.'), '확정 주문 조회 실패', 'red');
      setOrders([]);
      setTotal(0);
      setProgressCounts(null);   // 상태 카드도 비운다 ('-' 표시 · 이전 조회 건수가 남지 않게)
      setSelectedId('');
    } finally {
      setLoading(false);
    }
  }, [applied, page, pageSize, notify]);

  useEffect(() => { void loadOrders(); }, [loadOrders]);
  // 목록을 받으면 브라우저가 한가할 때 앞쪽 주문 상세를 미리 받아 둔다 (처음 눌러도 바로 보이게)
  useEffect(() => {
    if (!orders.length) return undefined;
    const ids = orders.slice(0, PREFETCH_DETAIL_COUNT).map((order) => order.orderid);
    const run = () => ids.forEach(prefetchOrderDetail);
    if (typeof window.requestIdleCallback === 'function') {
      const id = window.requestIdleCallback(run, { timeout: 2000 });
      return () => window.cancelIdleCallback(id);
    }
    const id = window.setTimeout(run, 300);
    return () => window.clearTimeout(id);
  }, [orders]);
  // 포커스할 주문 행이 그려지면 보이게 스크롤
  useEffect(() => {
    const target = scrollToOrderRef.current;
    if (!target) return;
    const row = document.querySelector(`tr[data-orderid="${CSS.escape(target)}"]`);
    if (row) { row.scrollIntoView({ block: 'nearest' }); scrollToOrderRef.current = ''; }
  }, [orders, selectedId]);
  // 다른 탭(가공 최적화 등)에서 상태가 바뀌었을 수 있으니 돌아오면 다시 불러온다
  usePageReactivated(() => {
    void loadOrders();
    if (selectedId && selectedId !== DRAFT_ID && !itemsDirty) {
      fetchOrderDetail(selectedId, { fresh: true })
        .then((data) => setDetail(data))
        .catch(() => {});
    }
  });

  useEffect(() => {
    if (!selectedId) { setDetail(null); return undefined; }
    if (selectedId === DRAFT_ID) {
      // 저장 전 주문: AI 인식 결과를 주문 상세 모양으로 바꿔 보여준다 (lineno 없음 = 새 행)
      const draft = readAIOrderDraft();
      setDetail(draft ? {
        header: { orderid: DRAFT_ID },
        items: draft.items.map((item) => ({
          lineno: null, itemname: item.source_product_name, steelgrade: item.steel_grade, surface: item.surface,
          size: item.spec_raw, thickness: item.thickness, width: item.width, length: item.length,
          quantity: item.quantity, quantity_unit: item.quantity_unit, weight_kg: item.weight_kg, notes: item.notes,
          quantity_raw: item.quantity_raw, weight_raw: item.weight_raw, optimize_status: 'NONE', stock_matches: [],
        })),
      } : null);
      setDetailLoading(false);
      return undefined;
    }
    let active = true;
    // 한 번 본 주문은 바로 보여 주고(빈 화면 없음) 뒤에서 최신으로 다시 받는다 (방금 받은 상세면 다시 받지 않음)
    const cached = detailCache().get(selectedId);
    setDetail(cached || null);
    if (cached && Date.now() - (detailFetchedAt.get(selectedId) || 0) < DETAIL_FRESH_MS) {
      setDetailLoading(false);
      return undefined;
    }
    setDetailLoading(!cached);
    fetchOrderDetail(selectedId)
      .then((data) => {
        // 캐시와 내용이 같으면 다시 그리지 않는다 (누를 때마다 표가 한 번 더 그려지던 것)
        const same = cached && JSON.stringify(cached) === JSON.stringify(data);
        if (active && !same) setDetail(data);
      })
      .catch((error) => { if (active) notify(errorMessage(error, '주문 상세를 불러오지 못했습니다.'), '주문 상세 조회 실패', 'red'); })
      .finally(() => { if (active) setDetailLoading(false); });
    return () => { active = false; };
  }, [selectedId, notify]);

  // beforeApply: 확인 후 함께 바꿀 것 (상태 카드: 조회조건의 진행상태 칸)
  function applySearch(criteria = draftFilters, beforeApply) {
    if (criteria.from && criteria.to && criteria.from > criteria.to) {
      notify('주문 시작일은 종료일보다 늦을 수 없습니다.', '날짜 범위 확인');
      return;
    }
    withDiscardCheck(() => {
      beforeApply?.();
      setPage(1);
      setSelectedId('');
      setApplied({ ...criteria, customer: criteria.customer.trim(), orderNo: criteria.orderNo.trim() });
    }, '다시 조회하면 고친 상세 품목이 사라집니다.');
  }
  // 페이지 · 페이지당 건수를 바꾸면 목록이 바뀌어 선택 주문이 바뀔 수 있으므로 같은 확인
  const changePage = (next) => withDiscardCheck(() => setPage(next), '다른 페이지로 이동하면 고친 상세 품목이 사라집니다.');

  const openEdit = () => {
    if (!selectedOrder) return notify('주문을 먼저 선택해 주세요.', '주문 선택 확인');
    setModal({ type: 'edit', buyer: selectedOrder.buyer || '', recipient: selectedOrder.recipient || '', orderDate: dateText(selectedOrder.orderdate), due: dateText(selectedOrder.duedate), place: selectedOrder.deliverylocation || '' });
  };

  // Current stock list for the person in charge to pick from. Filters entered in the modal:
  // 품명 (LIKE %품명%, empty = all) and optional thickness from / to (no default range).
  const loadStockCandidates = async (lineno, query = {}) => {
    const page = query.page || 1;
    const pageSize = query.pageSize || STOCK_MATCH_PAGE_SIZE;
    const filters = { ...EMPTY_STOCK_FILTERS, ...(query.filters || {}) };
    const text = (value) => String(value ?? '').trim();
    const params = { page, page_size: pageSize, itemname: text(filters.name) };
    if (filters.nameExact && text(filters.name)) params.name_exact = true;
    // Optional filters are sent only when entered.
    if (text(filters.productname)) params.productname = text(filters.productname);
    if (text(filters.steelgrade)) params.steelgrade = text(filters.steelgrade);
    if (text(filters.surface)) params.surface = text(filters.surface);
    if (text(filters.thicknessFrom)) params.thickness_from = text(filters.thicknessFrom);
    if (text(filters.thicknessTo)) params.thickness_to = text(filters.thicknessTo);
    if (text(filters.width)) params.width = text(filters.width);
    if (text(filters.length)) params.length = text(filters.length);
    if (text(filters.warehouse)) params.warehouse = text(filters.warehouse);
    setModal((current) => current?.type === 'stock-match' && current.lineno === lineno ? { ...current, loading: true } : current);
    try {
      const { data } = await axios.get(`/api/ai-order/confirmed/${encodeURIComponent(selectedId)}/items/${lineno}/stock-candidates`, { ...authConfig(), params });
      setModal((current) => current?.type === 'stock-match' && current.lineno === lineno
        ? {
          ...current,
          loading: false,
          candidates: Array.isArray(data?.candidates) ? data.candidates : [],
          total: Number(data?.total_candidates || 0),
          page,
          pageSize,
          // The filters actually queried (paging keeps using them even if the inputs are edited).
          appliedFilters: filters,
        }
        : current);
      return true;
    } catch (error) {
      setModal((current) => current?.type === 'stock-match' && current.lineno === lineno ? { ...current, loading: false } : current);
      notify(errorMessage(error, '현재고 후보를 불러오지 못했습니다.'), '재고 후보 조회 실패', 'red');
      return false;
    }
  };

  const openStockMatcher = async (item) => {
    if (!item.lineno) return notify('상세를 먼저 저장한 뒤 재고를 연결해 주세요.', '상세 저장 필요');
    // Selected sources are kept by key across pages (and include links saved earlier).
    const selectedSources = Object.fromEntries((item.stock_matches || []).map((match) => [stockKey(match), { ...match }]));
    // 주문 품목 값으로 조회조건을 미리 채운다 (품명 · 두께만). 폭 · 길이는 비워 두어 다른 폭의 원자재도 보이게 한다.
    const filled = (value) => (value === null || value === undefined || value === '' || Number(value) === 0 ? '' : String(value));
    const initialFilters = { ...EMPTY_STOCK_FILTERS, name: String(item.itemname || '').trim(), nameExact: true,
      thicknessFrom: filled(item.thickness), thicknessTo: filled(item.thickness) };
    setModal({
      type: 'stock-match', lineno: item.lineno, loading: true, saving: false, candidates: [],
      selectedKeys: Object.keys(selectedSources), selectedSources,
      savedKeys: Object.keys(selectedSources),   // 저장돼 있던 연결 (확정 계획이 잡은 공유 재고도 그대로 둘 수 있음)
      filters: initialFilters, appliedFilters: initialFilters,
      page: 1, pageSize: STOCK_MATCH_PAGE_SIZE, total: 0,
    });
    const loaded = await loadStockCandidates(item.lineno, { filters: initialFilters });
    if (!loaded) setModal(null);
  };

  const changeStockCandidatePage = (page, pageSize) => {
    if (modal?.type !== 'stock-match' || modal.loading) return;
    void loadStockCandidates(modal.lineno, { filters: modal.appliedFilters, page, pageSize: pageSize || modal.pageSize });
  };

  const searchStockCandidates = () => {
    if (modal?.type !== 'stock-match' || modal.loading) return;
    const filters = modal.filters || EMPTY_STOCK_FILTERS;
    const numeric = { thicknessFrom: '두께 시작', thicknessTo: '두께 끝', width: '폭', length: '길이' };
    for (const [field, label] of Object.entries(numeric)) {
      const value = String(filters[field] ?? '').trim();
      if (value && (!Number.isFinite(Number(value)) || Number(value) < 0)) {
        notify(`${withJosa(label, '은/는')} 0 이상의 숫자로 입력해 주세요.`, '조회조건 확인');
        return;
      }
    }
    const from = String(filters.thicknessFrom ?? '').trim();
    const to = String(filters.thicknessTo ?? '').trim();
    if (from && to && Number(from) > Number(to)) {
      notify('두께 시작값이 끝값보다 클 수 없습니다.', '조회조건 확인');
      return;
    }
    void loadStockCandidates(modal.lineno, { filters, page: 1, pageSize: modal.pageSize });
  };

  const toggleStockCandidate = (candidate) => {
    const key = stockKey({ sourcetype: candidate.stocksourcetype, sourceno: candidate.stocksourceno, sourceline: candidate.stocksourceline });
    // 제품이 들어가지 않는 재고는 선택하지 않는다 (이미 연결된 것은 해제만 가능)
    const fitProblem = stockFitProblem(itemDrafts.find((item) => item.lineno === modal?.lineno), candidate);
    if (fitProblem && !modal?.selectedKeys?.includes(key)) {
      notify(`${fitProblem}.`, '가공할 수 없습니다', 'red');
      return;
    }
    // 확정 가공계획이 잡은 재고는 새로 연결하지 않는다 (연결하면 그 계획의 재고가공등록이 막힘)
    if (candidate.planned_by && !modal?.selectedKeys?.includes(key) && !modal?.savedKeys?.includes(key)) {
      notify(`가공계획 ${candidate.planned_by}에 확정된 재고라 연결할 수 없습니다. 계획을 재고가공등록하거나 취소한 후 연결해 주세요.`, '연결할 수 없는 재고', 'red');
      return;
    }
    setModal((current) => {
      if (current?.type !== 'stock-match') return current;
      const selected = new Set(current.selectedKeys);
      const sources = { ...(current.selectedSources || {}) };
      if (selected.has(key)) {
        selected.delete(key);
        delete sources[key];
      } else {
        selected.add(key);
        sources[key] = {
          ...candidate,
          sourcetype: candidate.stocksourcetype,
          sourceno: candidate.stocksourceno,
          sourceline: candidate.stocksourceline,
        };
      }
      return { ...current, selectedKeys: [...selected], selectedSources: sources };
    });
  };

  // 주문 상세의 연결 재고 한 건 해제 (재고매칭 저장 API 그대로: 남은 연결만 다시 저장 → 서버의 잠금 · 재고 검사 동일)
  const [unlinkingKey, setUnlinkingKey] = useState(null);
  const [openMatchKey, setOpenMatchKey] = useState(null);   // 연결 재고 팝오버 (한 번에 하나)
  const unlinkStockMatch = async (item, match) => {
    if (!selectedId || !item?.lineno || isLocked(item) || unlinkingKey !== null) return;
    const removeKey = stockKey(match);
    const remaining = (item.stock_matches || []).filter((row) => stockKey(row) !== removeKey);
    setUnlinkingKey(removeKey);
    try {
      const { data } = await axios.put(`/api/ai-order/confirmed/${encodeURIComponent(selectedId)}/items/${item.lineno}/stock-matches`, {
        sources: remaining.map((row) => ({ sourcetype: row.sourcetype, sourceno: row.sourceno, sourceline: row.sourceline })),
      }, authConfig());
      const stockMatches = remaining.map((row, index) => ({ ...row, matchlineno: index + 1 }));
      setItemDrafts((rows) => rows.map((row) => row.lineno === item.lineno ? { ...row, stock_matches: stockMatches } : row));
      setDetail((current) => current ? ({ ...current, version: data?.version ?? current.version, items: current.items.map((row) => row.lineno === item.lineno ? { ...row, stock_matches: stockMatches } : row) }) : current);
      notify(`${match.itemname || match.sourceno}${stockSize(match) ? ` ${stockSize(match)}` : ''} 연결을 해제했습니다.`, '연결 해제 완료', 'teal');
    } catch (error) {
      notify(errorMessage(error, '연결 해제에 실패했습니다.'), '연결 해제 실패', 'red');
    } finally {
      setUnlinkingKey(null);
    }
  };

  // reset = 연결 초기화 (빈 목록 저장)
  const saveStockLinks = async (reset = false) => {
    if (modal?.type !== 'stock-match' || modal.saving) return;
    // Every selected source on any page (not only the rows of the current page).
    const selected = reset ? [] : modal.selectedKeys.map((key) => modal.selectedSources?.[key]).filter(Boolean);
    if (!reset && !selected.length) return notify('연결할 현재고를 선택해 주세요.', '재고 선택 확인');
    if (!reset) {
      const target = itemDrafts.find((item) => item.lineno === modal.lineno);
      const bad = selected.find((source) => stockFitProblem(target, source));
      if (bad) return notify(`${bad.sourceno}-${bad.sourceline}: ${stockFitProblem(target, bad)}. 선택을 해제해 주세요.`, '가공할 수 없습니다', 'red');
    }
    setModal((current) => ({ ...current, saving: true }));
    try {
      const { data } = await axios.put(`/api/ai-order/confirmed/${encodeURIComponent(selectedId)}/items/${modal.lineno}/stock-matches`, {
        sources: selected.map((source) => ({
          sourcetype: source.sourcetype,
          sourceno: source.sourceno,
          sourceline: source.sourceline,
        })),
      }, authConfig());
      const stockMatches = selected.map((candidate, index) => ({
        ...candidate,
        matchlineno: index + 1,
      }));
      setItemDrafts((rows) => rows.map((row) => row.lineno === modal.lineno ? { ...row, stock_matches: stockMatches } : row));
      setDetail((current) => current ? ({ ...current, version: data?.version ?? current.version, items: current.items.map((row) => row.lineno === modal.lineno ? { ...row, stock_matches: stockMatches } : row) }) : current);
      setModal(null);
      notify(reset ? '재고 연결을 초기화했습니다.' : `현재고 ${selected.length}건을 연결했습니다.`, '재고매칭 저장 완료', 'teal');
    } catch (error) {
      setModal((current) => current?.type === 'stock-match' ? { ...current, saving: false } : current);
      notify(errorMessage(error, '재고매칭 저장에 실패했습니다.'), '재고매칭 저장 실패', 'red');
    }
  };

  // 선택한 품목(없으면 전체)을 가공 최적화로 보내기 / 보내기 취소 (저장 안 된 상세 변경이 있으면 먼저 저장하도록 한다)
  const changeOptimizeStatus = async (send) => {
    if (!selectedOrder || saving || detailLoading) return;
    if (itemsDirty) return notify('저장하지 않은 상세 변경이 있습니다. 먼저 저장해 주세요.', '상세 저장 필요');
    const picked = selectedItemKeys.length ? itemDrafts.filter((row) => selectedItemKeys.includes(row._rowKey)) : itemDrafts;
    const targets = picked.filter((row) => row.lineno && row.optimize_status === (send ? 'NONE' : 'WAITING') && (send || !row.plan));
    if (!targets.length) {
      return notify(send ? '보낼 수 있는 품목이 없습니다. (이미 보낸 품목은 제외됩니다)' : '되돌릴 수 있는 품목이 없습니다. 최적화 대기 품목만 되돌릴 수 있습니다.', '품목 확인');
    }
    setSaving(true);
    try {
      const { data } = await axios.post(`/api/ai-order/confirmed/${encodeURIComponent(selectedOrder.orderid)}/${send ? 'send-to-optimization' : 'recall-from-optimization'}`,
        { linenos: targets.map((row) => row.lineno) }, authConfig());
      setSelectedItemKeys([]);
      // 서버가 실제로 바꾼 품목 수 (다른 사용자 · 탭에서 먼저 보냈으면 0 → 보냈다고 안내하지 않는다)
      const changedCount = Array.isArray(data?.changed) ? data.changed.length : targets.length;
      if (send && changedCount) setModal({ type: 'sent-next', orderid: selectedOrder.orderid, count: changedCount });
      else if (send) notify('이미 가공 최적화로 보낸 품목입니다. 최신 상태로 다시 불러왔습니다.', '변경 없음');
      else notify(`${number(data?.changed?.length)}개 품목을 되돌렸습니다.`, '보내기 취소 완료', 'teal');
      await loadOrders();
      setDetail(await fetchOrderDetail(selectedOrder.orderid, { fresh: true }));
    } catch (error) {
      notify(errorMessage(error, send ? '가공 최적화로 보내지 못했습니다.' : '보내기 취소에 실패했습니다.'), '저장 실패', 'red');
    } finally {
      setSaving(false);
    }
  };

  const saveEdit = async () => {
    if (!selectedOrder || !modal || saving) return;
    // 납기일은 선택 · 둘 다 있으면 납기일이 발주일자보다 빠를 수 없다 (서버도 같은 검사)
    if (modal.due && modal.orderDate && modal.due < modal.orderDate) return notify('납기일자는 발주일자보다 빠를 수 없습니다.', '날짜 확인');
    if (selectedOrder.isDraft) {
      const next = { ...orderDraft, header: { ...orderDraft.header, buyer: modal.buyer.trim() || null, recipient: modal.recipient.trim() || null,
        order_date: modal.orderDate || null, due_date: modal.due || null, delivery_location: modal.place.trim() || null } };
      writeAIOrderDraft(next);
      setOrderDraft(next);
      setModal(null);
      return notify('주문 정보를 바꿨습니다. [저장]하면 주문과 함께 저장됩니다.', '주문 정보 변경', 'teal');
    }
    setSaving(true);
    try {
      await axios.put(`/api/ai-order/confirmed/${encodeURIComponent(selectedOrder.orderid)}`, {
        buyer: modal.buyer.trim() || null,
        recipient: modal.recipient.trim() || null,
        order_date: modal.orderDate || null,
        due_date: modal.due || null,
        delivery_location: modal.place.trim() || null,
      }, authConfig());
      setModal(null);
      notify('주문 정보가 저장되었습니다.', '주문 정보 저장 완료', 'teal');
      await loadOrders();
      const data = await fetchOrderDetail(selectedOrder.orderid, { fresh: true });
      // 주문 정보만 바꿨으므로 고치던 상세 품목(저장 전)은 그대로 둔다 (상세로 품목 행을 다시 만들지 않음)
      if (itemsDirty && data?.header?.orderid === selectedId) draftSourceRef.current = { id: selectedId, detail: data };
      setDetail(data);
    } catch (error) {
      notify(errorMessage(error, '주문 정보를 저장하지 못했습니다.'), '주문 정보 저장 실패', 'red');
    } finally {
      setSaving(false);
    }
  };

  // AI 주문서 인식 없이 수기로 주문 시작 (리본 [추가]): '저장 전 · 수기' 주문을 만들고 주문 정보 창을 연다.
  // 품목은 주문 상세 [+ 품목 추가]로 넣고 [저장]하면 /api/ai-order/confirmed/manual 로 저장된다 (이후 흐름은 AI 주문과 같음)
  const startManualOrder = () => withDiscardCheck(() => {
    if (orderDraft) {
      setSelectedId(DRAFT_ID);
      return notify('저장하지 않은 주문이 있습니다. 먼저 [저장]하거나 [삭제]로 취소한 뒤 새 주문을 추가해 주세요.', '저장 전 주문 확인');
    }
    const now = kstDate();
    const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
    const draft = { manual: true, header: { order_date: today, buyer: null, recipient: null, due_date: null, delivery_location: null },
      items: [{ source_product_name: '', steel_grade: '', surface: '', spec_raw: '', thickness: null, width: null, length: null,
        quantity: null, quantity_unit: '', weight_kg: null, notes: '' }] };
    writeAIOrderDraft(draft);
    setOrderDraft(draft);
    setSelectedItemKeys([]);
    setSelectedId(DRAFT_ID);
    setModal({ type: 'edit', buyer: '', recipient: '', orderDate: today, due: '', place: '' });
    notify('주문 정보를 입력한 뒤 품목을 넣고 [저장]해 주세요.', '수기 주문 추가', 'teal');
  }, '새 주문을 추가하면 고친 상세 품목이 사라집니다.');

  const addItemDraft = () => {
    if (!selectedOrder) return notify('주문을 먼저 선택해 주세요.', '주문 선택 확인');
    const _rowKey = `new-${selectedId}-${nextDraftKey.current++}`;
    setItemDrafts((rows) => [...rows, {
      _rowKey, lineno: null, itemname: '', steelgrade: '', surface: '', size: '', thickness: '',
      width: '', length: '', quantity: '', quantity_unit: '', weight_kg: '', notes: '',
    }]);
  };

  // 칸을 고쳐도 AI 원문(quantity_raw · weight_raw)은 그대로 둔다 → 저장 때 숫자는 숫자 칸으로, 빈칸이면 둘 다 지운다
  const changeItemDraft = (_rowKey, key, value) => {
    setItemDrafts((rows) => rows.map((row) => row._rowKey === _rowKey ? { ...row, [key]: value } : row));
  };

  const toggleItemSelection = (_rowKey, shiftKey = false) => {
    const index = itemDrafts.findIndex((row) => row._rowKey === _rowKey);
    setSelectedItemKeys((keys) => {
      if (shiftKey && itemSelectionAnchor.current !== null) {
        const start = Math.min(index, itemSelectionAnchor.current);
        const end = Math.max(index, itemSelectionAnchor.current);
        const range = itemDrafts.slice(start, end + 1).map((row) => row._rowKey);
        return [...new Set([...keys, ...range])];
      }
      itemSelectionAnchor.current = index;
      return keys.includes(_rowKey) ? keys.filter((key) => key !== _rowKey) : [...keys, _rowKey];
    });
  };

  const toggleAllItemSelection = () => {
    setSelectedItemKeys((keys) => keys.length === itemDrafts.length ? [] : itemDrafts.map((row) => row._rowKey));
  };

  const deleteSelectedItemDrafts = () => {
    if (!selectedItemKeys.length) return;
    const selected = new Set(selectedItemKeys);
    if (itemDrafts.some((row) => selected.has(row._rowKey) && isLocked(row))) {
      notify('가공 최적화로 보낸 품목은 삭제할 수 없습니다.', '삭제 불가');
      return;
    }
    setItemDrafts((rows) => rows.filter((row) => !selected.has(row._rowKey)));
    setSelectedItemKeys([]);
  };

  // ── 상세 품목 엑셀식 입력 (매입등록과 같음) ──
  // 값 쓰기는 직접 입력과 같은 규칙: 숫자 칸은 숫자만(소수 셋째 자리) · 쉼표 제거, 수량·중량을 바꾸면 원문(_raw)을 비우고,
  // 두께는 칸을 벗어날 때처럼 소수 한 자리 표시(1 → 1.0). 가공 최적화로 보낸 품목(잠김)은 쓰지 않는다. 연결 재고(stock_matches)는 그대로.
  const detailGridRef = useRef(null);
  const blankItemDraft = () => ({
    _rowKey: `new-${selectedId}-${nextDraftKey.current++}`, lineno: null, itemname: '', steelgrade: '', surface: '', size: '', thickness: '',
    width: '', length: '', quantity: '', quantity_unit: '', weight_kg: '', notes: '',
  });
  const NUMERIC_ITEM_KEYS = new Set(['thickness', 'width', 'length', 'quantity', 'weight_kg']);
  const NUMERIC_ITEM_LABELS = { thickness: '두께', width: '폭', length: '길이', quantity: '수량', weight_kg: '중량' };
  const writeItemCells = (cells) => {
    if (!selectedOrder) return;
    const normalized = [];
    for (const cell of cells) {
      if (!DETAIL_NAV_FIELDS.includes(cell.field)) continue;
      let value = String(cell.text ?? '');
      if (NUMERIC_ITEM_KEYS.has(cell.field)) {
        value = value.replaceAll(',', '').trim();
        if (value !== '' && !/^\d*(?:\.\d{0,3})?$/.test(value)) {
          notify(`${cell.rowNumber}행 ${NUMERIC_ITEM_LABELS[cell.field]}은 숫자만 입력해 주세요. 소수점은 셋째 자리까지 가능합니다.`, '숫자 입력 확인');
          return;
        }
        if (cell.field === 'thickness') value = thicknessText(value);
      }
      normalized.push({ ...cell, value });
    }
    if (!normalized.length) return;
    setItemDrafts((rows) => {
      const next = [...rows];
      normalized.forEach(({ rowKey, field, value, append }) => {
        let index = next.findIndex((row) => row._rowKey === rowKey);
        if (index < 0 && append) { next.push({ ...blankItemDraft(), _rowKey: rowKey }); index = next.length - 1; }
        if (index < 0 || isLocked(next[index])) return;
        next[index] = { ...next[index], [field]: value };
      });
      return next;
    });
  };
  const itemRowKeys = itemDrafts.map((row) => row._rowKey);
  const itemCellText = (rowKey, field) => String(itemDrafts.find((row) => row._rowKey === rowKey)?.[field] ?? '');
  // 붙여넣기: 현재 칸부터 오른쪽 · 아래로, 모자란 행은 새 품목 행으로 붙인다
  const pasteItemText = (rowKey, field, text) => {
    const startIndex = itemDrafts.findIndex((row) => row._rowKey === rowKey);
    const startColumn = DETAIL_NAV_FIELDS.indexOf(field);
    if (startIndex < 0 || startColumn < 0) return;
    const matrix = String(text || '').replace(/\r/g, '').split('\n').filter((line, index, all) => line || index < all.length - 1).map((line) => line.split('\t'));
    if (startIndex + matrix.length > itemDrafts.length + 1000) return notify('한 번에 최대 1,000행까지 붙여넣을 수 있습니다.', '붙여넣기 제한');
    const cells = matrix.flatMap((line, rowOffset) => {
      const index = startIndex + rowOffset;
      let key = itemDrafts[index]?._rowKey;
      const append = !key;
      if (append) key = `new-${selectedId}-${nextDraftKey.current++}`;
      return line.map((value, columnOffset) => ({ rowKey: key, rowNumber: index + 1, field: DETAIL_NAV_FIELDS[startColumn + columnOffset], text: value, append }))
        .filter((cell) => cell.field);
    });
    writeItemCells(cells);
  };
  const insertItemDraft = (rowKey, field, duplicate) => {
    if (!selectedOrder) return;
    const row = blankItemDraft();
    setItemDrafts((rows) => {
      const index = rows.findIndex((item) => item._rowKey === rowKey);
      if (index < 0) return rows;
      // 복제: 입력 칸 값만 (주문 순번 · 최적화 상태 · 연결 재고는 새 행에 옮기지 않는다)
      const copy = duplicate ? { ...row, ...Object.fromEntries(EDIT_KEYS.map((key) => [key, rows[index][key] ?? ''])), quantity_unit: rows[index].quantity_unit ?? '', size: rows[index].size ?? '' } : row;
      const next = [...rows];
      next.splice(index + 1, 0, copy);
      return next;
    });
    requestAnimationFrame(() => detailGridRef.current?.querySelector(`[data-grid-row="${row._rowKey}"][data-grid-field="${field}"]`)?.focus());
  };
  const appendItemDraft = (field) => {
    if (!selectedOrder) return;
    const row = blankItemDraft();
    setItemDrafts((rows) => [...rows, row]);
    requestAnimationFrame(() => detailGridRef.current?.querySelector(`[data-grid-row="${row._rowKey}"][data-grid-field="${field}"]`)?.focus());
  };
  const { gridProps: detailGridProps } = useExcelGrid({
    wrapRef: detailGridRef, rowKeys: itemRowKeys, fields: DETAIL_NAV_FIELDS,
    getCellText: itemCellText,
    canWrite: (field) => DETAIL_NAV_FIELDS.includes(field),
    writeCells: (cells) => writeItemCells(cells.map((cell) => ({ ...cell, rowNumber: itemRowKeys.indexOf(cell.rowKey) + 1 }))),
    pasteText: pasteItemText, insertRow: insertItemDraft, appendRow: appendItemDraft, enterMoves: true,
    checkedRowKeys: selectedItemKeys, disabled: !selectedOrder || saving || detailLoading, rangeClass: classes.rangeCell,
  });

  const requestDelete = () => {
    if (selectedItemKeys.length) {
      deleteSelectedItemDrafts();
      return;
    }
    if (!selectedOrder || saving) return;
    // 삭제할 수 없는 주문은 확인 창을 열지 않는다 (버튼도 미리 꺼 둠 · 최종 판단은 서버)
    if (deleteBlockReason) return notify(deleteBlockReason, '주문 삭제 불가');
    setModal({ type: 'delete-order' });
  };

  const deleteOrder = async () => {
    const target = selectedOrder;
    if (!target || saving) return;
    if (target.isDraft) {
      clearAIOrderDraft();
      setOrderDraft(null);
      setModal(null);
      setDetail(null);
      setItemDrafts([]);
      setSelectedItemKeys([]);
      setSelectedId(orders[0]?.orderid || '');
      return notify('저장 전 주문을 취소했습니다.', '주문 취소', 'teal');
    }
    setSaving(true);
    try {
      await axios.delete(`/api/ai-order/confirmed/${encodeURIComponent(target.orderid)}`, authConfig());
      detailCache().delete(target.orderid);
      setModal(null);
      setDetail(null);
      setItemDrafts([]);
      setDraftBase([]);
      setSelectedItemKeys([]);
      notify(`${target.orderid} 주문을 삭제했습니다.`, '주문 삭제 완료', 'teal');
      await loadOrders();
    } catch (error) {
      notify(errorMessage(error, '주문 삭제에 실패했습니다.'), '주문 삭제 실패', 'red');
    } finally {
      setSaving(false);
    }
  };

  // forceNew: 같은 발주서로 이미 저장된 주문이 있어도 새 주문번호로 저장 (중복 안내 창의 [새 주문으로 저장])
  const saveItemEdits = async (forceNew = false) => {
    if (!selectedOrder || saving) return;
    const numericFields = ['thickness', 'width', 'length', 'quantity', 'weight_kg'];
    const rows = [];
    const activeDrafts = itemDrafts.filter((row) => row.lineno || ['itemname', 'steelgrade', 'surface', 'thickness', 'width', 'length', 'quantity', 'weight_kg', 'notes']
      .some((key) => String(row[key] ?? '').trim()));
    // 추가했는데 아무것도 입력하지 않은 행: 조용히 빼고 저장하지 않고 막는다
    const blankRows = itemDrafts.filter((row) => !activeDrafts.includes(row)).map((row) => `${itemDrafts.indexOf(row) + 1}행`);
    if (blankRows.length) return notify(`${blankRows.slice(0, 5).join(', ')}${blankRows.length > 5 ? ` 외 ${blankRows.length - 5}건` : ''}이 비어 있습니다. 값을 입력하거나 행을 삭제해 주세요.`, '빈 품목 행');
    // 필수값: 품명 · 강종 · 수량 · 중량 (보낸 품목은 잠겨 있어 제외)
    const missingRows = activeDrafts.filter((row) => !isLocked(row)).map((row) => {
      const missing = [['itemname', '품명'], ['steelgrade', '강종'], ['quantity', '수량'], ['weight_kg', '중량']]
        .filter(([key]) => !String(row[key] ?? '').trim()).map(([, label]) => label);
      return missing.length ? `${itemDrafts.indexOf(row) + 1}행 ${missing.join(', ')}` : null;
    }).filter(Boolean);
    if (missingRows.length) return notify(missingRows.slice(0, 5).join(' / '), '필수값을 입력해 주세요');
    // 품명은 품목 마스터에 있는 이름만 저장 (매입등록과 같은 기준)
    const editableNames = [...new Set(activeDrafts.filter((row) => !isLocked(row)).map((row) => String(row.itemname || '').trim()))];
    let unknownNames;
    try {
      const found = await Promise.all(editableNames.map(findMasterItemName));
      unknownNames = new Set(editableNames.filter((name, index) => !found[index]));
    } catch (error) {
      return notify(errorMessage(error, '품목 목록을 확인하지 못했습니다.'), '품명 확인 실패', 'red');
    }
    const unknownRows = activeDrafts.filter((row) => !isLocked(row) && unknownNames.has(String(row.itemname || '').trim()))
      .map((row) => `${itemDrafts.indexOf(row) + 1}행 ${String(row.itemname || '').trim()}`);
    if (unknownRows.length) return notify(`${unknownRows.slice(0, 5).join(' / ')}${unknownRows.length > 5 ? ` 외 ${unknownRows.length - 5}건` : ''} · 품목코드에 등록된 품명을 선택해 주세요.`, '등록되지 않은 품명');
    for (const row of activeDrafts) {
      const converted = { ...row };
      for (const key of numericFields) {
        const raw = String(row[key] ?? '').replaceAll(',', '').trim();
        const rawKey = key === 'quantity' ? 'quantity_raw' : key === 'weight_kg' ? 'weight_raw' : null;
        if (!raw) { converted[key] = null; if (rawKey) converted[rawKey] = null; continue; }
        // 숫자면 항상 숫자 칸에 저장한다 (원문 칸은 AI가 읽은 값 그대로 둔다 · 계산은 숫자 칸만 본다)
        if (/^\d+(?:\.\d{1,3})?$/.test(raw) && Number.isFinite(Number(raw))) {
          converted[key] = Number(raw);
          continue;
        }
        // 숫자가 아닌 AI 원문(전량 · 나머지 · 흐려서 일부만 읽힌 값)을 그대로 두었으면 원문 칸에만 남긴다
        if (rawKey && row[rawKey] != null && String(row[key] ?? '').trim() === String(row[rawKey]).trim()) {
          converted[key] = null;
          continue;
        }
        return notify(`${row.lineno || itemDrafts.indexOf(row) + 1}행 ${key === 'weight_kg' ? '중량' : key === 'quantity' ? '수량' : key === 'thickness' ? '두께' : key === 'width' ? '폭' : '길이'}은 숫자만 입력해 주세요. 소수점은 셋째 자리까지 가능합니다.`, '숫자 입력 확인');
      }
      rows.push(converted);
    }

    // 정합성 검사 ① 막는 검사: 두께 · 폭 필수, 두께 · 폭 · 수량 · 중량 > 0 (서버도 같은 검사)
    const editableRows = rows.filter((row) => !isLocked(row));
    const rowNo = (row) => itemDrafts.findIndex((draft) => draft._rowKey === row._rowKey) + 1;
    const hardErrors = editableRows.map((row) => {
      const problems = [];
      if (!(row.thickness > 0)) problems.push(row.thickness === null ? '두께 없음' : '두께 0');
      if (!(row.width > 0)) problems.push(row.width === null ? '폭 없음' : '폭 0');
      if (row.quantity !== null && !(row.quantity > 0)) problems.push('수량 0');
      if (row.weight_kg !== null && !(row.weight_kg > 0)) problems.push('중량 0');
      return problems.length ? `${rowNo(row)}행 ${problems.join(', ')}` : null;
    }).filter(Boolean);
    if (hardErrors.length) {
      return notify(`${hardErrors.slice(0, 5).join(' / ')} · 두께 · 폭은 필수이고, 수량 · 중량 · 두께 · 폭은 0보다 커야 합니다.`, '입력값 확인');
    }
    if (selectedOrder.isDraft) {
      if (!rows.length) return notify('상세 품목을 1건 이상 입력해 주세요.', '상세 확인');
      setSaving(true);
      try {
        const manual = Boolean(orderDraft.manual);
        const { data } = await axios.post(manual ? '/api/ai-order/confirmed/manual' : '/api/ai-order/confirmed', {
          ...(manual ? {} : { analysis_request_id: orderDraft.analysis_request_id, sourcefilename: orderDraft.sourcefilename, force_new: forceNew }),
          header: orderDraft.header,
          items: rows.map((row) => ({
            source_product_name: row.itemname || null, steel_grade: row.steelgrade || null, surface: row.surface || null,
            spec_raw: row.size || null, thickness: row.thickness, width: row.width, length: row.length,
            quantity: row.quantity, quantity_unit: row.quantity_unit || null, weight_kg: row.weight_kg,
            notes: row.notes || null, quantity_raw: row.quantity_raw ?? null, weight_raw: row.weight_raw ?? null,
          })),
        }, authConfig());
        // 같은 발주서로 이미 저장된 주문 → 저장하지 않고 고르게 한다 (고친 내용은 화면에 그대로 남음)
        if (data.already_confirmed) {
          setModal({ type: 'duplicate-order', orderid: data.orderid });
          return;
        }
        clearAIOrderDraft();
        setOrderDraft(null);
        setSelectedItemKeys([]);
        setModal(null);
        notify(`${data.orderid} 주문과 상세 ${rows.length}건을 저장했습니다.${forceNew ? ' (같은 발주서 · 새 주문)' : ''}`, '주문 저장 완료', 'teal');
        // 조회조건에 주문번호를 넣지 않고 전체 목록에서 그 주문에 포커스
        const filters = createDefaultOrderFilters('', '');
        focusOrderRef.current = data.orderid;
        setDraftFilters(filters);
        setSelectedId(data.orderid);
        setApplied(filters);
      } catch (error) {
        notify(errorMessage(error, '주문을 저장하지 못했습니다.'), '주문 저장 실패', 'red');
      } finally {
        setSaving(false);
      }
      return;
    }
    // 저장된 주문의 상세를 0건으로 저장하지 않는다 (서버도 막음) · 주문 전체를 지우려면 [삭제]
    if (!rows.length) return notify('상세 품목을 1건 이상 남겨 주세요. 주문 전체를 지우려면 품목을 선택하지 않은 상태에서 [삭제]를 눌러 주세요.', '상세 확인');
    setSaving(true);
    try {
      const { data } = await axios.put(`/api/ai-order/confirmed/${encodeURIComponent(selectedOrder.orderid)}/items`,
        { items: rows, base_version: draftVersionRef.current }, authConfig());
      setSelectedItemKeys([]);
      notify(data?.unlinked
        ? `주문 상세가 저장되었습니다. 폭이나 길이가 맞지 않게 된 재고 연결 ${number(data.unlinked)}건은 해제했습니다.`
        : '주문 상세가 저장되었습니다.', '주문 상세 저장 완료', 'teal');
      await loadOrders();
      setDetail(await fetchOrderDetail(selectedOrder.orderid, { fresh: true }));
    } catch (error) {
      notify(errorMessage(error, '주문 상세를 저장하지 못했습니다.'), '주문 상세 저장 실패', 'red');
    } finally {
      setSaving(false);
    }
  };

  const detailInput = (item, key, numeric = false, displayIndex = 0) => (
    <input
      className={classes.editInput}
      readOnly={isLocked(item)}
      title={isLocked(item) ? '가공 최적화로 보낸 품목은 수정할 수 없습니다.' : undefined}
      data-detail-row={displayIndex}
      data-detail-column={DETAIL_NAV_FIELDS.indexOf(key)}
      data-grid-row={item._rowKey}
      data-grid-field={key}
      value={numeric ? formatNumericValue(item[key]) : item[key] ?? ''}
      inputMode={numeric ? 'decimal' : undefined}
      onChange={(event) => {
        const input = event.currentTarget;
        const displayValue = input.value;
        const cursor = input.selectionStart ?? displayValue.length;
        const value = numeric ? displayValue.replaceAll(',', '') : displayValue;
        if (numeric && value !== '' && !/^\d*(?:\.\d{0,3})?$/.test(value)) return;
        changeItemDraft(item._rowKey, key, value);
        if (numeric) {
          const rawCursor = displayValue.slice(0, cursor).replaceAll(',', '').length;
          requestAnimationFrame(() => {
            const nextCursor = formatNumericValue(value.slice(0, rawCursor)).length;
            input.setSelectionRange(nextCursor, nextCursor);
          });
        }
      }}
      onBlur={key === 'thickness' ? () => { const next = thicknessText(item[key]); if (next !== String(item[key] ?? '')) changeItemDraft(item._rowKey, key, next); } : undefined}
      onKeyDown={handleDetailGridKeyDown}
      aria-label={`${displayIndex + 1}행 ${key}`}
    />
  );

  function handleDetailGridKeyDown(event) {
    const input = event.currentTarget;
    const rowIndex = Number(input.dataset.detailRow);
    const columnIndex = Number(input.dataset.detailColumn);
    if (!Number.isInteger(rowIndex) || !Number.isInteger(columnIndex) || columnIndex < 0) return;

    let nextRow = rowIndex;
    let nextColumn = columnIndex;
    if (event.key === 'ArrowUp') nextRow -= 1;
    else if (event.key === 'ArrowDown') nextRow += 1;
    else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      const hasSelection = input.selectionStart !== input.selectionEnd;
      const atBoundary = hasSelection
        ? false
        : event.key === 'ArrowLeft'
          ? input.selectionStart === 0
          : input.selectionEnd === input.value.length;
      if (!atBoundary) return;
      nextColumn += event.key === 'ArrowLeft' ? -1 : 1;
      if (nextColumn < 0) { nextRow -= 1; nextColumn = DETAIL_NAV_FIELDS.length - 1; }
      if (nextColumn >= DETAIL_NAV_FIELDS.length) { nextRow += 1; nextColumn = 0; }
    } else return;

    if (nextRow < 0 || nextRow >= itemDrafts.length) return;
    const nextInput = input.closest('table')?.querySelector(
      `input[data-detail-row="${nextRow}"][data-detail-column="${nextColumn}"]`,
    );
    if (!nextInput) return;
    event.preventDefault();
    nextInput.focus();
  }

  const editField = (key, value) => setDraftFilters((current) => ({ ...current, [key]: value }));
  useErpPageRibbon({
    useSaveColor: false,
    onSearch: () => applySearch(),
    onAdd: !saving ? startManualOrder : undefined,   // 새 주문(수기) · 품목 행 추가는 주문 상세 [+ 품목 추가]
    // 체크한 품목 행 삭제는 그대로, 주문 삭제는 보낸 품목이 있으면 미리 끈다 (사유는 주문 기본 머리에 표시)
    onDelete: selectedOrder && !saving && (selectedItemKeys.length || !deleteBlockReason) ? requestDelete : undefined,
    onSave: selectedOrder && !saving && !detailLoading ? () => saveItemEdits(false) : undefined,
  });

  const renderModal = () => {
    if (!modal || !selectedOrder) return null;
    if (modal.type === 'delete-order') return <ConfirmDeleteModal opened onClose={() => setModal(null)} onConfirm={() => void deleteOrder()} loading={saving}
      title={selectedOrder.isDraft ? '주문을 취소할까요?' : '주문을 삭제할까요?'} target={selectedOrder.isDraft ? '저장 전 주문' : selectedOrder.orderid}
      message={selectedOrder.isDraft ? (orderDraft?.manual ? '입력 중인 수기 주문을 저장하지 않고 취소합니다.' : '저장하지 않은 주문을 취소합니다. AI 주문서인식의 분석 결과는 그대로 남아 있어 다시 넘길 수 있습니다.') : '주문과 상세 내역이 모두 삭제되며'}
      note={selectedOrder.isDraft ? '' : '삭제한 주문은 복구할 수 없습니다.'} />;
    if (modal.type === 'stock-match') {
      const targetItem = itemDrafts.find((item) => item.lineno === modal.lineno);
      const setFilter = (field) => (event) => {
        const value = event.currentTarget.value;
        setModal((current) => current?.type === 'stock-match'
          ? { ...current, filters: { ...(current.filters || EMPTY_STOCK_FILTERS), [field]: value } } : current);
      };
      // 한 품목에는 한 창고 재고만 연결 (가공 최적화는 계획 하나 = 창고 하나). 먼저 고른 재고의 창고가 기준
      const selectedWarehouse = Object.values(modal.selectedSources || {})[0];
      // 창고 코드로 비교하고, 코드가 없는 기존 연결 정보는 창고명으로 비교한다
      const selectedWarehouseCode = selectedWarehouse ? String(selectedWarehouse.warehousecode || '') : null;
      const selectedWarehouseLabel = selectedWarehouse ? String(selectedWarehouse.warehousecodename || selectedWarehouse.warehouse || '') : '';
      const isOtherWarehouse = (candidate) => (selectedWarehouseCode
        ? String(candidate.warehousecode || '') !== selectedWarehouseCode
        : String(candidate.warehousecodename || '') !== selectedWarehouseLabel);
      const selectedWarehouseName = selectedWarehouse ? (selectedWarehouse.warehousecodename || selectedWarehouse.warehouse || selectedWarehouse.warehousecode || '창고 없음') : '';
      const filterInput = (field, label, width, numericProps) => <TextInput size="sm" label={label} style={{ width }} {...numericProps}
        value={modal.filters?.[field] ?? ''} onChange={setFilter(field)} disabled={modal.saving} />;
      return <PickerModal look="saas" opened onClose={() => setModal(null)} closeDisabled={modal.saving}
        title="재고 선택" description="주문 상세에 연결할 현재고를 고릅니다." icon={<IconPackages size={22} stroke={1.7} />}
        filters={<form style={{ display: 'contents' }} onSubmit={(event) => { event.preventDefault(); searchStockCandidates(); }}>
          <ItemNameAutocomplete value={modal.filters?.name ?? ''} exact={Boolean(modal.filters?.nameExact)} disabled={modal.saving}
            onChange={(value, exact) => setModal((current) => current?.type === 'stock-match'
              ? { ...current, filters: { ...(current.filters || EMPTY_STOCK_FILTERS), name: value, nameExact: exact } } : current)} />
          {filterInput('productname', '제품명', 150)}
          {filterInput('steelgrade', '강종', 110)}
          {filterInput('surface', '표면', 110)}
          {filterInput('thicknessFrom', '두께 시작', 100, { type: 'number', step: '0.01', min: '0' })}
          {filterInput('thicknessTo', '두께 끝', 100, { type: 'number', step: '0.01', min: '0' })}
          {filterInput('width', '폭', 100, { type: 'number', step: '0.1', min: '0' })}
          {filterInput('length', '길이', 100, { type: 'number', step: '0.1', min: '0' })}
          {filterInput('warehouse', '창고', 130)}
          <Button type="submit" size="sm" color="red" leftSection={<IconSearch size={15} />} loading={modal.loading} disabled={modal.saving}>조회</Button>
        </form>}
        guide={<>
          <p>현재고를 조회해 주문 상세에 연결할 재고를 선택해 주세요. 한 품목에는 같은 창고의 재고만 연결할 수 있습니다. 연결은 재고를 예약하거나 차감하지 않습니다.</p>
          <div className={manageClasses.matchSpec}>
            <span className={manageClasses.matchSpecTitle}>주문 품목</span>
            {[['품명', targetItem?.itemname], ['두께', targetItem?.thickness ? `${dimension(targetItem.thickness)}mm` : ''],
              ['폭', targetItem?.width ? `${dimension(targetItem.width)}mm` : ''], ['길이', Number(targetItem?.length) > 0 ? `${dimension(targetItem.length)}mm` : 'C (코일)'],
              // 수량: 주문 품목의 수량 (단위가 있으면 함께)
              ['수량', targetItem?.quantity !== '' && targetItem?.quantity != null ? `${Number.isFinite(Number(targetItem.quantity)) ? dimension(targetItem.quantity) : targetItem.quantity}${targetItem.quantity_unit ? ` ${targetItem.quantity_unit}` : ''}` : ''],
              ['중량', targetItem?.weight_kg ? `${dimension(targetItem.weight_kg)}kg` : '']].map(([label, value]) => (
              <span key={label} className={manageClasses.matchSpecItem}><em>{label}</em><b>{value || '—'}</b></span>))}
            <span className={`${manageClasses.matchSpecItem} ${manageClasses.matchSpecWarehouse}`}><em>연결 창고</em><b>{selectedWarehouseName || '첫 재고를 고르면 정해집니다'}</b></span>
          </div>
        </>}
        listTitle="연결 가능 현재고" count={modal.total} loading={modal.loading}
        selectedCount={modal.selectedKeys.length}
        pagination={<>
          <Pagination size="sm" color="red" total={Math.max(1, Math.ceil(modal.total / modal.pageSize))} value={modal.page}
            onChange={(page) => changeStockCandidatePage(page)} siblings={1} disabled={modal.loading || modal.saving || !modal.total} />
          <Select size="xs" w={100} aria-label="페이지당 표시 건수" data={STOCK_MATCH_PAGE_OPTIONS} value={String(modal.pageSize)}
            allowDeselect={false} disabled={modal.loading || modal.saving}
            onChange={(value) => { if (value) changeStockCandidatePage(1, Number(value)); }} />
        </>}
        footerActions={<>
          <Button size="sm" variant="default" onClick={() => setModal(null)} disabled={modal.saving}>취소</Button>
          <Button size="sm" variant="default" onClick={() => void saveStockLinks(true)} disabled={modal.saving}>연결 초기화</Button>
          <Button size="sm" color="red" leftSection={<IconCheck size={15} />} onClick={() => void saveStockLinks(false)} loading={modal.saving}
            disabled={modal.loading || !modal.selectedKeys.length}>선택 재고 연결{modal.selectedKeys.length ? ` (${number(modal.selectedKeys.length)})` : ''}</Button>
        </>}>
        <table className={pickerClasses.table} style={{ width: `max(100%, ${matchTableWidth}px)`, minWidth: `${matchTableWidth}px` }} aria-label="연결 가능 현재고">
          <colgroup>{MATCH_COLUMNS.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: `${matchColumnWidths[column.key] ?? column.width}px` }} />)}</colgroup>
          <thead><tr>{MATCH_COLUMNS.map((column) => <th key={column.key} className={`${pickerClasses.resizableHead} ${column.align ? pickerClasses[column.align] : ''}`}>
            {column.label}<span className={pickerClasses.resizeHandle} onPointerDown={(event) => resizeMatchColumn(event, column)} role="separator" aria-label={`${column.label} 열 너비 조절`} />
          </th>)}</tr></thead>
          <tbody>{!modal.loading && modal.candidates.length ? modal.candidates.map((candidate) => {
            const key = stockKey({ sourcetype: candidate.stocksourcetype, sourceno: candidate.stocksourceno, sourceline: candidate.stocksourceline });
            const checked = modal.selectedKeys.includes(key);
            // 다른 주문 품목에 연결된 재고도 함께 연결 가능 (재고량은 연결 품목들의 주문 중량 비율로 배분)
            const sharedWith = Boolean(candidate.matched_elsewhere);
            const otherWarehouse = !checked && selectedWarehouse != null && isOtherWarehouse(candidate);
            // 확정 가공계획이 잡은 재고 = 회색 '계획확정' (이미 연결돼 있던 공유 재고는 해제만 가능)
            const plannedBlock = Boolean(candidate.planned_by) && !checked && !modal.savedKeys?.includes(key);
            const unavailable = otherWarehouse || plannedBlock;
            // 제품이 들어가지 않는 재고 = 회색 + '가공 불가' (누르면 이유 안내, 연결 안 됨)
            const fitProblem = stockFitProblem(targetItem, candidate);
            const rowClass = unavailable || fitProblem ? pickerClasses.disabledRow : checked ? pickerClasses.selectedRow : undefined;
            const toggleCandidate = () => { if (!unavailable) toggleStockCandidate(candidate); };
            const unavailableReason = plannedBlock ? `가공계획 ${candidate.planned_by}에 확정된 재고입니다. 계획을 재고가공등록하거나 취소한 후 연결할 수 있습니다.`
              : fitProblem ? `${fitProblem}.`
              : otherWarehouse ? `다른 창고의 재고입니다. 이 품목은 ${selectedWarehouseName} 재고만 연결할 수 있습니다.`
              : sharedWith ? '다른 주문 품목에도 연결된 재고입니다. 함께 연결하면 재고량을 주문 중량 비율로 나눠 씁니다.' : undefined;
            return <tr key={key} className={rowClass} title={unavailableReason} onClick={toggleCandidate}>
              <td className={pickerClasses.center}><input className={pickerClasses.checkbox} type="checkbox" checked={checked} disabled={unavailable} onChange={toggleCandidate} onClick={(event) => event.stopPropagation()} aria-label={`${candidate.master_itemname || candidate.itemname || key} 선택`} /></td>
              <td title={candidate.master_itemname || candidate.itemname || ''}>{plannedBlock && <span className={`${manageClasses.status} ${manageClasses.status_gray}`} style={{ height: 18, marginRight: 4, padding: '0 5px', fontSize: 11 }}>계획확정</span>}{fitProblem && <span className={`${manageClasses.status} ${manageClasses.status_gray}`} style={{ height: 18, marginRight: 4, padding: '0 5px', fontSize: 11 }}>가공 불가</span>}{sharedWith && !plannedBlock && <span className={`${manageClasses.status} ${manageClasses.status_blue}`} style={{ height: 18, marginRight: 4, padding: '0 5px', fontSize: 11 }}>공유</span>}{candidate.master_itemname || candidate.itemname || ''}</td>
              <td title={candidate.productname || ''}>{candidate.productname || ''}</td>
              <td title={candidate.materialname || candidate.materialcode || ''}>{candidate.materialname || candidate.materialcode || ''}</td>
              <td title={candidate.surfacename || candidate.surfacecode || ''}>{candidate.surfacename || candidate.surfacecode || ''}</td>
              <td className={pickerClasses.right}>{dimension(candidate.thickness)}</td>
              <td className={pickerClasses.right}>{dimension(candidate.width)}</td>
              <td className={pickerClasses.right}>{dimension(candidate.length)}</td>
              <td title={candidate.warehousecodename || candidate.warehousecode || ''}>{candidate.warehousecodename || candidate.warehousecode || ''}</td>
              <td className={pickerClasses.right}>{number(candidate.qty)} {candidate.qtyunit || ''}</td>
              <td className={pickerClasses.right}>{number(candidate.weight)}</td>
              <td title={candidate.stocksourceno || ''}>{candidate.stocksourceno}</td>
              <td className={pickerClasses.center}>{STOCK_SOURCE_LABELS[candidate.stocksourcetype] || candidate.stocksourcetype || ''}</td>
              <td className={pickerClasses.center}>{dateText(candidate.receiptdate)}</td>
              <td className={pickerClasses.center}>{candidate.stocksourceline}</td>
            </tr>;
          }) : <tr><td colSpan={MATCH_COLUMNS.length} className={pickerClasses.emptyCell}>
            <PickerEmpty title={modal.loading ? '현재고 후보를 불러오는 중입니다' : '연결 가능한 현재고 후보가 없습니다'}
              description={modal.loading ? '' : '두께 범위를 넓히거나 품명 · 폭 · 길이 · 창고 조건을 바꿔 다시 조회해 보세요.'} />
          </td></tr>}
          </tbody></table>
      </PickerModal>;
    }
    if (modal.type === 'sent-next') {
      return <ConfirmActionModal opened onClose={() => setModal(null)} tone="red"
        icon={<IconCheck size={24} stroke={2} />} title="가공 최적화로 보냈습니다" target={`${modal.count}개 품목`}
        message="지금 가공 최적화에서 이어서 계획할까요?"
        actions={[
          { label: '나중에', kind: 'cancel', onClick: () => setModal(null) },
          { label: '가공 최적화로 이동', kind: 'confirm', autoFocus: true, onClick: () => { setModal(null); navigate(`/AIOrderOptimization?orderid=${encodeURIComponent(modal.orderid)}`); } },
        ]} />;
    }
    if (modal.type === 'duplicate-order') {
      // 같은 발주서(AI 분석 결과)로 이미 저장된 주문이 있을 때
      const openExisting = () => {
        clearAIOrderDraft();
        setOrderDraft(null);
        setSelectedItemKeys([]);
        setModal(null);
        const filters = createDefaultOrderFilters('', '');
        focusOrderRef.current = modal.orderid;
        setDraftFilters(filters);
        setSelectedId(modal.orderid);
        setApplied(filters);
      };
      return <ConfirmActionModal opened onClose={() => setModal(null)} busy={saving} tone="orange"
        icon={<IconAlertTriangle size={24} stroke={1.8} />} title="이미 저장된 발주서입니다" target={modal.orderid}
        message="기존 주문을 열거나, 새 주문으로 저장할 수 있습니다."
        actions={[
          { label: '취소', kind: 'cancel', onClick: () => setModal(null) },
          { label: '기존 주문', kind: 'dark', onClick: openExisting },
          { label: '새로 저장', kind: 'confirm', autoFocus: true, loading: saving, onClick: () => void saveItemEdits(true) },
        ]} />;
    }
    if (modal.type === 'edit') {
      // 매입등록 삭제 창과 같은 모양 (둥근 창 · 위 아이콘 · 주문번호 알약 · 아래 큰 버튼 두 개)
      const setField = (field) => (event) => { const { value } = event.target; setModal((current) => ({ ...current, [field]: value })); };
      const close = () => { if (!saving) setModal(null); };
      return <MantineModal opened onClose={close} centered size={440} withCloseButton={false} padding={0} radius={16} returnFocus={false}
        closeOnEscape={!saving} closeOnClickOutside={!saving} overlayProps={{ backgroundOpacity: 0.2 }} classNames={{ content: confirmClasses.content }}>
        <div className={confirmClasses.top}>
          <span className={`${confirmClasses.icon} ${manageClasses.editIcon}`} aria-hidden="true"><IconPencil size={22} stroke={1.8} /></span>
          <h2>주문 변경</h2>
          <span className={confirmClasses.target}>{selectedOrder.isDraft ? '저장할 때 주문번호 자동 부여' : selectedOrder.orderid}</span>
          <p>발주처 · 일자 · 납품장소를 고칩니다. 상세 품목은 바뀌지 않습니다.</p>
        </div>
        <form className={manageClasses.editFields} onSubmit={(event) => { event.preventDefault(); void saveEdit(); }}>
          <label className={manageClasses.editField}>발주처<input value={modal.buyer} placeholder="발주처" maxLength={100} onChange={setField('buyer')} data-autofocus /></label>
          <label className={manageClasses.editField}>수신처<input value={modal.recipient} placeholder="수신처" maxLength={100} onChange={setField('recipient')} /></label>
          <label className={manageClasses.editField}>발주일자<input type="date" value={modal.orderDate} onChange={setField('orderDate')} /></label>
          <label className={manageClasses.editField}>납기일자<input type="date" value={modal.due} min={modal.orderDate || undefined} onChange={setField('due')} /></label>
          <label className={`${manageClasses.editField} ${manageClasses.editFull}`}>납품장소<input value={modal.place} placeholder="주소 또는 현장명" maxLength={500} onChange={setField('place')} /></label>
          <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
        </form>
        <div className={confirmClasses.actions}>
          <button type="button" className={confirmClasses.cancel} onClick={close} disabled={saving}>취소</button>
          <button type="button" className={confirmClasses.confirm} onClick={() => void saveEdit()} disabled={saving}>
            {saving && <span className={confirmClasses.spinner} aria-hidden="true" />}저장
          </button>
        </div>
      </MantineModal>;
    }
    return null;
  };

  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const itemCount = Number(selectedOrder?.item_count || 0);

  // 상태 카드: 진행상태만 바꿔 바로 조회 (조회조건의 진행상태 칸과 같은 값)
  const pickProgress = (key) => {
    const next = { ...draftFilters, progress: key };
    applySearch(next, () => setDraftFilters(next));
  };
  const activeProgress = applied.progress || 'ALL';
  const progressCount = (key) => (progressCounts
    ? (key === 'ALL' ? Object.values(progressCounts).reduce((sum, value) => sum + Number(value || 0), 0) : Number(progressCounts[key] || 0))
    : null);

  return <Box className={`${simpleTheme.simple} ${sharedClasses.pageShell} ${classes.page} ${manageClasses.look}`}>
      <Box component="nav" aria-label="현재 위치" className={inboundClasses.pageBreadcrumb}>
        <Group className={inboundClasses.breadcrumbTrail} gap={7}>
          <Text component="span" className={inboundClasses.breadcrumbParent}>가공</Text>
          <Text component="span" className={inboundClasses.breadcrumbChevron}>›</Text>
          <Text component="span" className={inboundClasses.breadcrumbCurrent}>주문서관리</Text>
          {/* 화면 안내: 메뉴 이름 바로 옆 (가공최적화와 같은 자리) */}
          <button type="button" className={`${manageClasses.guideLink} ${manageClasses.guideLinkCrumb}`} onClick={() => setGuideOpen(true)}><IconHelpCircle size={14} stroke={2} />진행 상태 안내</button>
        </Group>
        {!filterOpen && <Button className={inboundClasses.receiptFilterToggle} variant="subtle" size="xs"
          leftSection={<IconFilter size={15} />} onClick={() => setFilterOpen(true)}>조회조건</Button>}
      </Box>

      <Box className={`${inboundClasses.inboundWorkspace} ${classes.orderWorkspace}`}>
        <Box className={`${inboundClasses.inboundPrimaryColumn} ${classes.orderPrimaryColumn}`}>
      <div className={manageClasses.flow} role="tablist" aria-label="진행 상태로 보기">
        {PROGRESS_CARDS.map(({ key, label, icon: Icon }) => {
          const on = activeProgress === key;
          const count = progressCount(key);
          const tone = key === 'ALL' ? '' : (ORDER_PROGRESS[key]?.tone || 'gray');
          return <button key={key} type="button" role="tab" aria-selected={on} className={`${manageClasses.flowCard} ${on ? manageClasses.flowOn : ''}`}
            onClick={() => pickProgress(key)} title={key === 'ALL' ? '모든 주문 보기' : `${label} 주문만 보기`}>
            <span className={`${manageClasses.flowIcon} ${key === 'ALL' ? manageClasses.flowAll : manageClasses[`status_${tone}`]}`}><Icon size={18} stroke={1.8} /></span>
            <span className={manageClasses.flowText}><small>{label}</small><b>{count === null ? '-' : number(count)}<em>건</em></b></span>
          </button>;
        })}
      </div>
      <section className={`${classes.panel} ${classes.ordersPanel} ${manageClasses.card}`}>
        <header className={`${classes.panelHeader} ${manageClasses.cardHead}`}><strong>주문 기본</strong><span className={manageClasses.countPill}>{number(total)}건</span>{loading && <small>주문을 불러오는 중입니다.</small>}
          {/* 리본 [삭제]가 꺼진 이유 (리본 버튼에는 설명을 달 수 없어 여기 짧게) */}
          {deleteBlockReason && !selectedItemKeys.length && <span className={manageClasses.lockHint} title={deleteBlockReason}>삭제 불가 · 보낸 품목 있음</span>}
          <button type="button" className={`${manageClasses.omBtn} ${manageClasses.omOutline} ${manageClasses.pushRight}`} onClick={openEdit} disabled={!selectedOrder}>주문변경</button>
          {/* 선택한 주문의 최적화 대기 품목을 가공 최적화에서 바로 연다 */}
          <button type="button" className={`${manageClasses.omBtn} ${manageClasses.omOutline}`}
            disabled={!selectedOrder || selectedOrder.isDraft || !['PARTIAL', 'SENT'].includes(selectedOrder.progress)}
            title={selectedOrder && !['PARTIAL', 'SENT'].includes(selectedOrder.progress) ? '가공 최적화로 보낸 품목이 없습니다' : '선택한 주문의 대기 품목으로 가공 최적화를 엽니다'}
            onClick={() => navigate(`/AIOrderOptimization?orderid=${encodeURIComponent(selectedOrder.orderid)}`)}>가공 최적화 이동</button></header>
        <div ref={ordersScrollRef} className={`${classes.tableScroll} ${classes.ordersScroll}`} onScroll={syncScrollbarFromOrders}><table className={`${classes.ordersTable} ${manageClasses.omGrid} ${manageClasses.orders}`} style={{ width: `max(100%, ${orderTableWidth}px)`, minWidth: `${orderTableWidth}px` }}><colgroup>{ORDER_COLUMNS.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: `${orderColumnWidths[column.key] ?? column.width}px` }} />)}</colgroup><thead><tr>{ORDER_COLUMNS.map((column) => <th key={column.key} className={`${classes.resizableHeader} ${column.key === 'progress' ? classes.center : ''}`} style={{ width: orderColumnWidths[column.key] ?? column.width }}><span>{column.label}</span><span className={classes.columnResizeHandle} onPointerDown={(event) => resizeTableColumn(event, 'orders', column)} role="separator" aria-label={`Resize ${column.label} column`} /></th>)}</tr></thead>
          <tbody>{displayOrders.length ? displayOrders.map((order) => <tr key={order.orderid} data-orderid={order.orderid} onMouseEnter={() => prefetchOrderDetail(order.orderid)} className={order.orderid === selectedId ? `${classes.selectedRow} ${manageClasses.selRow}` : ''} onClick={() => selectOrder(order.orderid)}>
            <td>{dateText(order.orderdate)}</td><td>{order.isDraft ? <Badge value={orderDraft?.manual ? '저장 전 · 수기' : '저장 전'} tone="amber" /> : <><span className={manageClasses.orderNo}>{order.orderid}</span></>}</td><td>{order.buyer || ''}</td><td>{order.recipient || ''}</td><td>{dateText(order.duedate)}</td><td title={order.deliverylocation || ''}>{order.deliverylocation || ''}</td><td className={classes.center}>{number(order.item_count)}</td><td className={classes.numeric}>{number(order.total_weight)}</td><td className={classes.center}><Badge value={(ORDER_PROGRESS[order.progress] || ORDER_PROGRESS.NONE).label} tone={(ORDER_PROGRESS[order.progress] || ORDER_PROGRESS.NONE).tone} /></td><td>{order.notes || ''}</td><td>{order.created_by || ''}</td><td>{order.updated_by || ''}</td></tr>
          ) : <tr><td colSpan={ORDER_COLUMNS.length} className={classes.empty}>{loading ? '주문을 불러오는 중입니다.' : '조회된 확정 주문이 없습니다.'}</td></tr>}</tbody></table></div>
        <div ref={ordersHorizontalScrollRef} className={classes.ordersHorizontalScroll} onScroll={syncOrdersFromScrollbar} aria-label="주문 기본 가로 스크롤">
          <div className={classes.ordersHorizontalContent} style={{ width: `max(100%, ${orderTableWidth}px)` }} />
        </div>
        <footer className={`${classes.panelFooter} ${manageClasses.cardFoot}`}>
          <Group gap="xs">
            <Select aria-label="페이지당 표시 건수" data={PAGE_SIZE_OPTIONS} value={String(pageSize)} w={100} size="xs"
              onChange={(value) => { if (value) withDiscardCheck(() => { setPageSize(Number(value)); setPage(1); }, '페이지당 건수를 바꾸면 고친 상세 품목이 사라집니다.'); }} />
          </Group>
          <div className={`${classes.pager} ${manageClasses.pagerSoft}`}><button type="button" disabled={page <= 1 || loading} onClick={() => changePage(1)}>«</button><button type="button" disabled={page <= 1 || loading} onClick={() => changePage(Math.max(1, page - 1))}>‹</button><b>{page}</b><button type="button" disabled={page >= totalPages || loading} onClick={() => changePage(Math.min(totalPages, page + 1))}>›</button><button type="button" disabled={page >= totalPages || loading} onClick={() => changePage(totalPages)}>»</button></div>
        </footer>
      </section>

      <section className={`${classes.panel} ${classes.detailPanel} ${manageClasses.card}`}>
        <header className={`${classes.panelHeader} ${manageClasses.cardHead}`}><strong>주문 상세</strong><span className={`${manageClasses.countPill} ${isDraftSelected ? manageClasses.draftPill : selectedOrder ? manageClasses.orderPill : ''}`}>{isDraftSelected ? '저장 전 · 확인 후 [저장]' : selectedOrder?.orderid || '주문을 선택해 주세요'}</span>
          <Group gap={6} wrap="nowrap" className={classes.detailHeaderActions}>
            <button type="button" className={`${manageClasses.omBtn} ${manageClasses.omOutline}`} onClick={addItemDraft}
              disabled={!selectedOrder || saving || detailLoading} title="주문 상세에 품목 행을 추가합니다 (입력 후 [저장])">+ 품목 추가</button>
            {/* 보내기 · 보내기 취소 한 버튼: 보낼 품목(미전송)이 있으면 [가공 최적화로 보내기], 없으면 [보내기 취소] (계획에 들어간 품목 · 되돌릴 품목 없음은 비활성) */}
            {(() => {
              const sendMode = optimizeTargets.send || !itemDrafts.some((row) => row.lineno && row.optimize_status !== 'NONE');
              const enabled = sendMode ? optimizeTargets.send : optimizeTargets.recall;
              const title = sendMode
                ? '선택한 품목을 가공 최적화로 보냅니다 (선택 없으면 미전송 전체). 보낸 품목을 되돌리려면 그 품목만 체크하면 [보내기 취소]로 바뀝니다.'
                : optimizeTargets.recall ? '최적화 대기 품목을 주문서 관리로 되돌립니다 (선택 없으면 전체)'
                  : optimizeTargets.recallInPlan ? '가공 최적화에서 임시저장 · 계획확정한 품목은 되돌릴 수 없습니다. 가공 최적화에서 계획을 삭제 · 취소해 주세요.'
                    : '되돌릴 최적화 대기 품목이 없습니다 (계획확정 · 가공완료 품목)';
              return <button type="button" className={`${manageClasses.omBtn} ${sendMode ? manageClasses.omPrimary : manageClasses.omGhost}`}
                onClick={() => void changeOptimizeStatus(sendMode)} disabled={!selectedOrder || saving || detailLoading || !enabled} title={title}>
                {sendMode ? '가공 최적화로 보내기' : '보내기 취소'}</button>;
            })()}
          </Group>
        </header>
        <div ref={detailGridRef} className={`${classes.tableScroll} ${classes.detailsScroll}`} {...detailGridProps}><table className={`${classes.detailsTable} ${manageClasses.omGrid} ${manageClasses.details}`} style={{ width: `max(100%, ${detailTableWidth}px)`, minWidth: `${detailTableWidth}px` }}><colgroup>{DETAIL_COLUMNS.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: `${detailColumnWidths[column.key] ?? column.width}px` }} />)}</colgroup><thead><tr>{DETAIL_COLUMNS.map((column) => column.key === 'select' ? <th key={column.key} className={`${classes.checkColumn} ${classes.resizableHeader}`} style={{ width: detailColumnWidths[column.key] ?? column.width }}><input type="checkbox" aria-label="Select all order details" checked={itemDrafts.length > 0 && selectedItemKeys.length === itemDrafts.length} onChange={toggleAllItemSelection} disabled={!itemDrafts.length || detailLoading} /><span className={classes.columnResizeHandle} onPointerDown={(event) => resizeTableColumn(event, 'details', column)} role="separator" aria-label="Resize selection column" /></th> : <th key={column.key} className={`${classes.resizableHeader} ${column.key === 'progress' ? classes.center : ''}`} style={{ width: detailColumnWidths[column.key] ?? column.width }}><span>{column.label}{column.required && <span className={classes.requiredMark}> *</span>}</span><span className={classes.columnResizeHandle} onPointerDown={(event) => resizeTableColumn(event, 'details', column)} role="separator" aria-label={`Resize ${column.label} column`} /></th>)}</tr></thead>
          <tbody>{itemDrafts.length ? itemDrafts.map((item, index) => <tr key={item._rowKey} className={selectedItemKeys.includes(item._rowKey) ? classes.selectedDetailRow : ''}>
            <td className={classes.checkColumn}><input type="checkbox" aria-label={`${index + 1}행 선택`} checked={selectedItemKeys.includes(item._rowKey)} onChange={(event) => toggleItemSelection(item._rowKey, event.nativeEvent.shiftKey)} /></td>
            <td className={`${classes.center} ${classes.detailTextCell}`}>{index + 1}</td>
            <td title={item.itemname || ''}><ItemNameSuggestInput value={item.itemname} readOnly={isLocked(item)}
              onValueChange={(value) => changeItemDraft(item._rowKey, 'itemname', value)}
              onGridKeyDown={handleDetailGridKeyDown}
              onOpenPicker={() => setItemPickerRowKey(item._rowKey)}
              inputProps={{
                className: isLocked(item) ? classes.editInput : `${classes.editInput} ${inboundClasses.itemNameSearchInput}`,
                title: isLocked(item) ? '가공 최적화로 보낸 품목은 수정할 수 없습니다.' : undefined,
                'data-detail-row': index,
                'data-detail-column': DETAIL_NAV_FIELDS.indexOf('itemname'),
                'data-grid-row': item._rowKey,
                'data-grid-field': 'itemname',
                'aria-label': `${index + 1}행 itemname`,
              }} /></td>
            <td title={item.steelgrade || ''}><CodeSuggestInput value={item.steelgrade} options={codeOptions.steelgrade} readOnly={isLocked(item)}
              onValueChange={(value) => changeItemDraft(item._rowKey, 'steelgrade', value)}
              onGridKeyDown={handleDetailGridKeyDown}
              onOpenPicker={() => setCodePicker({ rowKey: item._rowKey, field: 'steelgrade' })}
              inputProps={{
                className: isLocked(item) ? classes.editInput : `${classes.editInput} ${inboundClasses.itemNameSearchInput}`,
                title: isLocked(item) ? '가공 최적화로 보낸 품목은 수정할 수 없습니다.' : '입력하면 강종 공통코드 추천 · 돋보기 클릭 또는 더블클릭(F2)으로 강종 선택',
                'data-detail-row': index,
                'data-detail-column': DETAIL_NAV_FIELDS.indexOf('steelgrade'),
                'data-grid-row': item._rowKey,
                'data-grid-field': 'steelgrade',
                'aria-label': `${index + 1}행 강종`,
              }} /></td>
            <td title={item.surface || ''}><CodeSuggestInput value={item.surface} options={codeOptions.surface} readOnly={isLocked(item)}
              onValueChange={(value) => changeItemDraft(item._rowKey, 'surface', value)}
              onGridKeyDown={handleDetailGridKeyDown}
              onOpenPicker={() => setCodePicker({ rowKey: item._rowKey, field: 'surface' })}
              inputProps={{
                className: isLocked(item) ? classes.editInput : `${classes.editInput} ${inboundClasses.itemNameSearchInput}`,
                title: isLocked(item) ? '가공 최적화로 보낸 품목은 수정할 수 없습니다.' : '입력하면 표면 공통코드 추천 · 돋보기 클릭 또는 더블클릭(F2)으로 표면 선택',
                'data-detail-row': index,
                'data-detail-column': DETAIL_NAV_FIELDS.indexOf('surface'),
                'data-grid-row': item._rowKey,
                'data-grid-field': 'surface',
                'aria-label': `${index + 1}행 표면`,
              }} /></td>
            <td className={classes.numeric}>{detailInput(item, 'thickness', true, index)}</td>
            <td className={classes.numeric}>{detailInput(item, 'width', true, index)}</td>
            <td className={classes.numeric}>{detailInput(item, 'length', true, index)}</td>
            <td className={classes.numeric}>{detailInput(item, 'quantity', true, index)}</td>
            <td className={classes.numeric}>{detailInput(item, 'weight_kg', true, index)}</td>
            {SHOW_STOCK_MATCH && <td className={classes.detailTextCell}>{item.stock_matches?.length
              ? <Popover position="bottom-start" withArrow shadow="sm" withinPortal opened={openMatchKey === item._rowKey}
                onChange={(opened) => setOpenMatchKey(opened ? item._rowKey : null)}>
                <Popover.Target>
                  <button type="button" className={classes.stockMatchTrigger} title="연결된 재고 확인"
                    onClick={() => setOpenMatchKey((current) => (current === item._rowKey ? null : item._rowKey))}>
                    <span>{item.stock_matches?.length
                      ? `${item.stock_matches[0].itemname || item.stock_matches[0].productname || item.stock_matches[0].sourceno}${stockSize(item.stock_matches[0]) ? ` ${stockSize(item.stock_matches[0])}` : ''}${item.stock_matches.length > 1 ? ` 외 ${item.stock_matches.length - 1}건` : ''}`
                      : '연결 재고 확인'}</span>
                  </button>
                </Popover.Target>
                <Popover.Dropdown className={classes.stockMatchPopover}>
                  {(item.stock_matches || []).map((match, matchIndex) => {
                    const itemLabel = match.itemname || match.productname || '현재고 품목';
                    const sizeLabel = stockSize(match);
                    const shared = Number(match.share_count) > 1;
                    const meta = [
                      shared ? `배분 ${dimension(match.share_weight)}kg / 재고 ${dimension(match.weight_kg)}kg`
                        : match.weight_kg !== null && match.weight_kg !== undefined ? `${dimension(match.weight_kg)}kg` : null,
                      match.warehouse || null,
                      match.itemname || null,
                    ].filter(Boolean).join(' · ');
                    return <div className={classes.stockMatchItem} key={`${match.sourcetype}|${match.sourceno}|${match.sourceline}|${matchIndex}`}>
                      <div className={classes.stockMatchNameLine} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <strong style={{ flex: 1, minWidth: 0 }}>{itemLabel}{sizeLabel ? ` ${sizeLabel}` : ''}</strong>
                        {/* 연결 해제: 재고매칭과 같은 조건 (가공 최적화로 보낸 품목은 [보내기 취소] 후에만) */}
                        <button type="button" className={manageClasses.matchUnlink} disabled={isLocked(item) || unlinkingKey !== null}
                          aria-label={`${itemLabel} 연결 해제`}
                          title={isLocked(item) ? '가공 최적화로 보낸 품목은 연결을 해제할 수 없습니다. [보내기 취소] 후 해제해 주세요.' : '이 재고 연결 해제'}
                          onClick={() => void unlinkStockMatch(item, match)}>×</button>
                      </div>
                      <div className={classes.stockMatchMeta}>{meta || '품명 정보 없음'}</div>
                    </div>;
                  })}
                  {!isLocked(item) && <button type="button" className={manageClasses.matchChangeButton} onClick={() => { setOpenMatchKey(null); void openStockMatcher(item); }}>재고 변경 · 추가</button>}
                </Popover.Dropdown>
              </Popover>
              : !item.lineno ? <span className={classes.unmatchedStock} title="품목을 저장한 뒤 재고를 연결할 수 있습니다">저장 후 연결</span>
              : isLocked(item) ? <span className={classes.unmatchedStock}>미선택</span>
              : <button type="button" className={manageClasses.matchAddChip} onClick={() => void openStockMatcher(item)} disabled={detailLoading}
                title="이 품목에 쓸 현재고를 고릅니다">+ 재고 연결</button>}</td>}
            <td className={`${classes.detailTextCell} ${classes.center}`}>{LINE_PROGRESS[item.optimize_status]
              ? <Badge value={LINE_PROGRESS[item.optimize_status].label} tone={LINE_PROGRESS[item.optimize_status].tone} />
              : <Badge value="미전송" tone="gray" />}</td>
            <td title={item.notes || ''}>{detailInput(item, 'notes', false, index)}</td>
          </tr>)
            : <tr><td colSpan={DETAIL_COLUMNS.length} className={classes.empty}>{selectedOrder ? (detailLoading ? '상세 품목을 불러오는 중입니다.' : '상세 품목이 없습니다. 행 추가로 품목을 등록해 주세요.') : '주문을 선택해 주세요.'}</td></tr>}</tbody></table></div>
        <footer className={`${classes.panelFooter} ${manageClasses.cardFoot}`}><span className={manageClasses.footStat}>
          <span>품목<b>{number(selectedOrder ? itemDrafts.length : itemCount)}건</b></span><span>주문중량<b>{number(detailWeight)} KG</b></span></span></footer>
      </section>
        </Box>
        {filterOpen && <Paper component="aside" className={`${inboundClasses.receiptFilterSidebar} ${classes.orderFilterSidebar}`} withBorder>
          <Group className={inboundClasses.receiptFilterHeader} justify="space-between" align="center">
            <Text fw={700}>조회조건</Text>
            <ActionIcon variant="subtle" color="gray" aria-label="조회조건 닫기" onClick={() => setFilterOpen(false)}><IconX size={16} /></ActionIcon>
          </Group>
          <form className={classes.filterForm} onSubmit={(event) => { event.preventDefault(); }}
            onKeyDown={(event) => {
              if (event.key !== 'Enter') return;
              event.preventDefault();
              // 날짜 입력은 Enter로 조회하지 않는다.
              if (event.target instanceof HTMLInputElement && event.target.type === 'date') return;
              applySearch();
            }}>
            <Stack gap="sm" className={inboundClasses.receiptFilterFields}>
              <Box>
                <Text size="xs" fw={700} mb={5}>주문일 기간</Text>
                <Stack gap={6}>
                  <ErpDateInput aria-label="주문일 시작" value={draftFilters.from}
                    onChange={(event) => editField('from', event.currentTarget.value)}
                    onKeyDown={(event) => { if (event.key === 'Enter') { event.preventDefault(); event.stopPropagation(); } }} />
                  <ErpDateInput aria-label="주문일 종료" value={draftFilters.to}
                    onChange={(event) => editField('to', event.currentTarget.value)}
                    onKeyDown={(event) => { if (event.key === 'Enter') { event.preventDefault(); event.stopPropagation(); } }} />
                </Stack>
              </Box>
              <TextInput label="발주처" placeholder="발주처 검색" value={draftFilters.customer}
                onChange={(event) => editField('customer', event.currentTarget.value)} />
              <TextInput label="주문번호" placeholder="주문번호 검색" value={draftFilters.orderNo}
                onChange={(event) => editField('orderNo', event.currentTarget.value)} />
              {/* 진행상태 = 위 요약 카드와 같은 항목 · 같은 순서 (저장 전은 조회 대상이 아님) */}
              <Select label="진행상태" aria-label="진행상태" allowDeselect={false} value={draftFilters.progress || 'ALL'}
                data={PROGRESS_CARDS.map((card) => ({ value: card.key, label: card.label }))}
                onChange={(value) => editField('progress', value || 'ALL')} comboboxProps={{ withinPortal: true }} />
            </Stack>
          </form>
        </Paper>}
      </Box>
    {renderModal()}
    {/* 저장하지 않은 상세 변경 확인 (다른 화면과 같은 공통 확인 창) */}
    <UnsavedConfirmModal opened={Boolean(discardAsk)} onClose={() => setDiscardAsk(null)}
      onConfirm={() => { const action = discardAsk?.action; setDiscardAsk(null); action?.(); }} target={selectedOrder?.orderid} />
    {guideOpen && <ProgressGuideModal onClose={() => setGuideOpen(false)} />}
    {codePicker && <CodePickerModal opened onClose={() => setCodePicker(null)} title={CODE_FIELDS[codePicker.field].title}
      options={codeOptions[codePicker.field]}
      onSelect={(picked) => { changeItemDraft(codePicker.rowKey, codePicker.field, picked.name || picked.code); setCodePicker(null); }} />}
    <ItemPickerModal opened={Boolean(itemPickerRowKey)} onClose={() => setItemPickerRowKey('')}
      onSelect={(picked) => { changeItemDraft(itemPickerRowKey, 'itemname', picked.itemname || ''); setItemPickerRowKey(''); }} />
  </Box>;
}
