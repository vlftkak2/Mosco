import { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import usePageReactivated from '../../components/common/usePageReactivated';
import ErpDateInput from '../../components/common/ErpDateInput';
import { ActionIcon, Box, Group, Loader, Pagination, Paper, Select, Stack, Text, TextInput } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconCalendar, IconInbox, IconX } from '@tabler/icons-react';
import ResizableVirtualTable from '../../components/common/ResizableVirtualTable';
import ErpBreadcrumb from '../../components/common/ErpBreadcrumb';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/InboundSearch.module.css';
import { cachedDateFormat, kstDate } from '../../utils/dateFormat';
import { apiErrorMessage } from '../../utils/apiError';
import { createPageCache, pageKey } from '../../utils/pageCache';

const monthFilters = () => {
  const now = kstDate(); const y = now.getFullYear(); const m = now.getMonth(); const pad = (v) => String(v).padStart(2, '0');
  return { date_from: `${y}-${pad(m + 1)}-01`, date_to: `${y}-${pad(m + 1)}-${pad(new Date(y, m + 1, 0).getDate())}`, iniotype: "", receiptno: "", customname: "", item_search: "", product_search: "", warehouse_search: "", thickness: "", width: "", length: "" };
};
const PAGE_OPTIONS = [{ value: '15', label: '15개씩' }, { value: '50', label: '50개씩' }, { value: '100', label: '100개씩' }, { value: '200', label: '200개씩' }];
// 수불 상세구분: 가공·창고이동도 수불유형은 입고/출고라서 전표 종류로 나눠 보여준다
const TYPE_NAMES = { ST: "기초", IN: "매입입고", OUT: "매출출고", PROCESS_OUT: "가공투입", PROCESS_IN: "가공입고", MOVE_OUT: "이동출고", MOVE_IN: "이동입고",
  PUR_RET: "매입반품", SAL_RET: "매출반품" };
const TYPE_OPTIONS = [{ value: "ALL", label: "전체" }, ...Object.entries(TYPE_NAMES).map(([value, label]) => ({ value, label }))];
const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const numberText = (value) => value === null || value === undefined ? '' : Number(value).toLocaleString(undefined, { maximumFractionDigits: 2 });
// 규격(두께·폭·길이·마이)은 금액이 아니므로 소수 셋째 자리까지 그대로 보여 준다
const specText = (value) => value === null || value === undefined || value === '' ? '' : Number(value).toLocaleString(undefined, { maximumFractionDigits: 3 });
const moneyText = (value) => value === null || value === undefined ? '' : Number(value).toLocaleString(undefined, { maximumFractionDigits: 2 });
const timestampText = (value) => { if (!value) return ''; const d = new Date(value); return Number.isNaN(d.getTime()) ? String(value) : cachedDateFormat('ko-KR', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(d); };
// 칸 표시: 숫자 오른쪽 정렬, 글자는 넘치면 … + 마우스를 올리면 전체 표시
const num = (value) => <span className={classes.cellNum}>{value}</span>;
const center = (value) => <span className={classes.cellCenter}>{value}</span>;
const text = (value) => (value === '' || value === null || value === undefined ? '' : <span className={classes.cellText} title={String(value)}>{value}</span>);
const TYPE_BADGE = { ST: classes.typeOpening, IN: classes.typeInbound, OUT: classes.typeOutbound, PROCESS_OUT: classes.typeProcess, PROCESS_IN: classes.typeProcess, MOVE_OUT: classes.typeMove, MOVE_IN: classes.typeMove,
  PUR_RET: classes.typeReturn, SAL_RET: classes.typeReturn };
const typeBadge = (value) => {
  const name = TYPE_NAMES[value] || value;
  return name ? center(<span className={`${classes.typeBadge} ${TYPE_BADGE[value] || ''}`}>{name}</span>) : '';
};
const periodText = (from, to) => (from || to ? `${from || '처음'} ~ ${to || '끝'}` : '전체 기간');
// 표 칸 정의·행 키는 화면 밖에 둔다 (화면이 다시 그려질 때마다 새로 만들면 memo 표가 매번 모든 행을 다시 그린다)
const iniopRowKey = (_index, item) => `${item.iniotype}:${item.receiptno}:${item.lineno}`;
const INIOP_COLUMNS = [
          // 칸 순서: 현재고현황과 같게 (수불유형/수불일자/창고/품명/강종/표면/도금량/두께/폭/길이/수량/중량/거래처/제품번호/
          //          원가단가/원가금액/수량단위/담당자/수불전표/순번/등록·수정, 전표·순번은 등록일자 왼쪽)
          { key: 'no', label: 'No.', width: 48, minWidth: 45, render: (_item, index) => center(index + 1) },
          { key: 'iniotype', label: '수불유형', width: 80, minWidth: 70, render: (item) => typeBadge(item.iniokind || item.iniotype) },
          { key: 'iniodate', label: '수불일자', width: 100, minWidth: 90, render: (item) => center(String(item.iniodate || '').slice(0, 10)) },
          { key: 'warehousecodename', label: '창고명', width: 110, minWidth: 95, render: (item) => text(item.warehousecodename || '') },
          { key: 'itemname', label: '품명', width: 120, minWidth: 102, render: (item) => text(item.itemname || '') },
          { key: 'materialname', label: '강종', width: 85, minWidth: 72, render: (item) => text(item.materialname || '') },
          { key: 'surfacename', label: '표면', width: 75, minWidth: 65, render: (item) => text(item.surfacename || '') },
          { key: 'myrtle', label: '도금량(g/㎡)', width: 100, minWidth: 90, render: (item) => num(specText(item.myrtle)) },
          { key: 'thickness', label: '두께', width: 75, minWidth: 65, render: (item) => num(specText(item.thickness)) },
          { key: 'width', label: '폭', width: 75, minWidth: 65, render: (item) => num(specText(item.width)) },
          { key: 'length', label: '길이', width: 75, minWidth: 65, render: (item) => num(specText(item.length)) },
          { key: 'qty', label: '수량', width: 80, minWidth: 68, render: (item) => num(numberText(item.qty)) },
          { key: 'weight', label: '중량(KG)', width: 90, minWidth: 78, render: (item) => num(numberText(item.weight)) },
          { key: 'customname', label: '거래처명', width: 125, minWidth: 105, render: (item) => text(item.customname || '') },
          { key: 'productname', label: '제품번호', width: 105, minWidth: 90, render: (item) => text(item.productname || '') },
          // 재고수불은 원가 기준으로만 본다 (거래 단가·공급가·부가세·합계는 매입·매출현황에서 확인, 데이터는 그대로 둠)
          { key: 'costprice', label: '원가단가(kg)', width: 100, minWidth: 85, render: (item) => <span title='원가단가 = 원가금액 ÷ 중량을 소수 둘째 자리에서 반올림한 값입니다. 금액이 기준이라 단가 × 중량과 끝전이 다를 수 있습니다.'>{num(moneyText(item.costprice))}</span> },
          { key: 'costamt', label: '원가금액', width: 110, minWidth: 92, render: (item) => num(moneyText(item.costamt)) },
          { key: 'qtyunit', label: '수량단위', width: 75, minWidth: 65, render: (item) => center(item.qtyunit || '') },
          { key: 'manager', label: '담당자', width: 80, minWidth: 68, render: (item) => text(item.manager || '') },
          { key: 'receiptno', label: '수불전표', width: 160, minWidth: 140, render: (item) => text(item.receiptno || '') },
          { key: 'lineno', label: '순번', width: 55, minWidth: 48, render: (item) => num(item.lineno ?? '') },
          { key: 'created_at', label: '등록일자', width: 145, minWidth: 130, render: (item) => center(timestampText(item.created_at)) },
          { key: 'created_by', label: '등록자', width: 90, minWidth: 70, render: (item) => text(item.created_by || '') },
          { key: 'updated_at', label: '수정일자', width: 145, minWidth: 130, render: (item) => center(timestampText(item.updated_at)) },
          { key: 'updated_by', label: '수정자', width: 90, minWidth: 70, render: (item) => text(item.updated_by || '') },
        ];

export default function IniopStockPage() {
  const [inputs, setInputs] = useState(monthFilters);
  const [filters, setFilters] = useState(monthFilters);
  const [items, setItems] = useState([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [filterOpen, setFilterOpen] = useState(true);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const requestId = useRef(0);
  // 쪽 캐시: 받은 쪽은 잠깐 기억하고 앞뒤 쪽은 미리 받아 둔다 → 쪽 번호를 누르자마자 바뀜 (utils/pageCache.js)
  const cacheRef = useRef(null);
  if (!cacheRef.current) cacheRef.current = createPageCache();
  const load = useCallback(async ({ fresh = false } = {}) => {
    const cache = cacheRef.current;
    if (fresh) cache.clear();
    const id = ++requestId.current;
    const base = { page_size: pageSize, ...Object.fromEntries(Object.entries(filters).filter(([, value]) => value)) };
    const keyOf = (target) => pageKey({ ...base, page: target });
    const fetchPage = (target) => () => axios.get('/api/iniop-stock/items', { ...authConfig(), params: { ...base, page: target } }).then(({ data }) => data);
    const hit = cache.get(keyOf(page));
    if (hit) { setItems(hit.items || []); setTotal(hit.total || 0); setLoading(false); } else setLoading(true);
    try {
      const data = hit || await cache.fetch(keyOf(page), fetchPage(page));
      if (id !== requestId.current) return;
      if (!hit) { setItems(data.items || []); setTotal(data.total || 0); }
      const pageCount = Math.ceil((data.total || 0) / pageSize);
      [page + 1, page - 1].forEach((target) => { if (target >= 1 && target <= pageCount) cache.prefetch(keyOf(target), fetchPage(target)); });
    } catch (error) {
      if (id === requestId.current) notifications.show({ title: '수불장 조회 실패', message: apiErrorMessage(error, '수불 내역을 조회하지 못했습니다.'), color: 'red' });
    } finally { if (id === requestId.current) setLoading(false); }
  }, [page, pageSize, filters]);
  // 탭에 돌아오면 지금 조건 그대로 다시 불러온다 (다른 탭에서 데이터가 바뀌었을 수 있음 → 쪽 캐시도 버림)
  usePageReactivated(() => { void load({ fresh: true }); });
  useEffect(() => { void load(); }, [load]);
  const search = () => { if (inputs.date_from && inputs.date_to && inputs.date_from > inputs.date_to) { notifications.show({ title: "조회 조건 확인", message: "수불 시작일은 종료일보다 뒤일 수 없습니다.", color: "orange" }); return; } cacheRef.current.clear(); setFilters(Object.fromEntries(Object.entries(inputs).map(([key, value]) => [key, String(value || "").trim()]))); setPage(1); };
  const exportExcel = async () => { if (!total || exporting) return; setExporting(true); try { const params = Object.fromEntries(Object.entries(filters).filter(([, value]) => value)); const { data } = await axios.get('/api/iniop-stock/items/export', { ...authConfig(), params, responseType: 'blob' }); const url = URL.createObjectURL(data); const link = document.createElement('a'); link.href = url; link.download = `재고수불현황_${new Date().toISOString().slice(0, 10).replaceAll('-', '')}.xlsx`; document.body.appendChild(link); link.click(); link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000); } catch { notifications.show({ title: '엑셀 다운로드 실패', message: '재고수불 현황을 엑셀로 저장하지 못했습니다.', color: 'red' }); } finally { setExporting(false); } };
  const fields = [["customname", "거래처명"], ["item_search", "품목"], ["thickness", "두께"], ["width", "폭"], ["length", "길이"], ["product_search", "제품번호"], ["warehouse_search", "창고"], ["receiptno", "전표"]];
  const placeholders = { receiptno: "전표 검색", customname: "거래처명 검색", item_search: "품목코드 또는 품목명", product_search: "제품번호 검색", warehouse_search: "창고코드 또는 창고명", thickness: "두께 검색", width: "폭 검색", length: "길이 검색" };

  useErpPageRibbon({ onSearch: search, onExcel: exportExcel, useSaveColor: false });

  return <Box className={`${simpleTheme.simple} ${sharedClasses.pageShell} ${classes.page}`}>
    <ErpBreadcrumb parent="재고" current="재고수불 현황" filterOpen={filterOpen} onOpenFilters={() => setFilterOpen(true)} />
    <Box className={classes.inboundWorkspace}>
    {filterOpen && <Paper component="aside" className={classes.filterSidebar} withBorder>
      <Group className={classes.filterHeader} justify="space-between" align="center">
        <Text fw={700}>조회조건</Text>
        <ActionIcon variant="subtle" color="gray" size="sm" aria-label="조회조건 닫기" onClick={() => setFilterOpen(false)}><IconX size={15} /></ActionIcon>
      </Group>
      <Stack className={classes.filterFields} gap="sm">
        <Select label="재고구분" data={TYPE_OPTIONS} value={inputs.iniotype || "ALL"} onChange={(value) => setInputs((current) => ({ ...current, iniotype: value === "ALL" ? "" : value || "" }))} />
        <Box>
          <Text className={classes.filterGroupLabel}>재고기간</Text>
          <Stack gap={6}>
            <ErpDateInput aria-label="재고기간 시작일" type="date" value={inputs.date_from} onChange={(event) => { const { value: nextValue } = event.currentTarget; setInputs((current) => ({ ...current, date_from: nextValue })); }} />
            <ErpDateInput aria-label="재고기간 종료일" type="date" value={inputs.date_to} onChange={(event) => { const { value: nextValue } = event.currentTarget; setInputs((current) => ({ ...current, date_to: nextValue })); }} />
          </Stack>
        </Box>
        {fields.map(([key, label]) => <TextInput key={key} label={label} placeholder={placeholders[key]} value={inputs[key] || ""} onChange={(event) => { const { value: nextValue } = event.currentTarget; setInputs((current) => ({ ...current, [key]: nextValue })); }} onKeyDown={(event) => event.key === "Enter" && search()} />)}
      </Stack>
    </Paper>}
    <Paper className={`${sharedClasses.panel} ${classes.resultsPanel}`} withBorder>
      <Group className={classes.resultsToolbar} justify="space-between" wrap="wrap">
        <Box className={classes.toolbarTitle}>
          <Text className={classes.sectionTitle} fw={700}>재고수불현황</Text>
          <span className={classes.countBadge}>{total.toLocaleString()}건</span>
          <span className={classes.toolbarMeta} title="조회 기간 (수불일자)"><IconCalendar size={13} />{periodText(filters.date_from, filters.date_to)}</span>
        </Box>
      </Group>
      <Box className={classes.tableWrap}>{loading && <Box className={classes.loadingOverlay}><Loader color="red" size="sm" /></Box>}{items.length ? <ResizableVirtualTable data={items} computeItemKey={iniopRowKey} rowOffset={(page - 1) * pageSize} minTableWidth={0} columns={INIOP_COLUMNS} /> : <Box className={classes.emptyState}>
          <span className={classes.emptyIcon}><IconInbox size={22} stroke={1.6} /></span>
          <span className={classes.emptyTitle}>조회된 수불 내역이 없습니다.</span>
          <span>재고기간이나 조회조건을 바꿔 다시 조회해 보세요.</span>
        </Box>}</Box>
      <Group className={classes.paginationBar} justify="space-between" wrap="wrap"><Group gap="xs"><Text size="xs" c="dimmed">총 {total.toLocaleString()}건</Text><Select size="xs" w={105} data={PAGE_OPTIONS} value={String(pageSize)} onChange={(value) => { setPageSize(Number(value)); setPage(1); }} /></Group><Pagination size="sm" color="red" value={page} onChange={setPage} total={Math.max(1, Math.ceil(total / pageSize))} withEdges /></Group>
    </Paper>
    </Box>
  </Box>;
}
