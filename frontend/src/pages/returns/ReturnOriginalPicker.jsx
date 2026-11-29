import { useCallback, useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import { Button, Pagination, TextInput } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconFileImport, IconSearch } from '@tabler/icons-react';
import PickerModal, { PickerEmpty, pickerClasses } from '../../components/common/PickerModal';
import ErpDateInput from '../../components/common/ErpDateInput';
import own from '../../styles/pages/ReturnRegister.module.css';
import { kstDate, todayKST } from '../../utils/dateFormat';
import { apiErrorMessage } from '../../utils/apiError';
import { formatAmount, formatNumber } from './returnMath';

// 원전표 불러오기: 위 = 매입 · 매출 전표 목록, 아래 = 고른 전표의 줄 (반품 가능 양 · 불가 사유). 불가 줄은 회색으로 고를 수 없다.
const PAGE_SIZE = 30;
const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const dateText = (value) => (value ? String(value).slice(0, 10) : '');
const threeMonthsAgo = () => {
  const today = kstDate();
  const from = new Date(today.getFullYear(), today.getMonth() - 3, 1);
  return `${from.getFullYear()}-${String(from.getMonth() + 1).padStart(2, '0')}-01`;
};
const spec = (row) => [row.thickness, row.width, row.length].filter((value) => Number(value) > 0).map((value) => formatNumber(value)).join(' × ');

export default function ReturnOriginalPicker({ opened, config, onClose, onApply, currentNo }) {
  const [search, setSearch] = useState({ q: '', date_from: threeMonthsAgo(), date_to: todayKST() });
  const [query, setQuery] = useState(null);
  const [rows, setRows] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [original, setOriginal] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [picked, setPicked] = useState([]);

  useEffect(() => {
    if (!opened) return;
    setOriginal(null);
    setPicked([]);
    setPage(1);
    setQuery({ ...search });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opened]);

  useEffect(() => {
    if (!opened || !query) return undefined;
    let cancelled = false;
    setLoading(true);
    const params = { page, page_size: PAGE_SIZE };
    Object.entries(query).forEach(([key, value]) => { if (String(value || '').trim()) params[key] = String(value).trim(); });
    axios.get(`${config.api}/originals`, { ...authConfig(), params })
      .then(({ data }) => { if (!cancelled) { setRows(data.items || []); setTotal(data.total || 0); } })
      .catch((error) => { if (!cancelled) notifications.show({ title: '원전표 조회 실패', message: apiErrorMessage(error, '전표 목록을 불러오지 못했습니다.'), color: 'red' }); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [opened, query, page, config.api]);

  const runSearch = () => {
    if (search.date_from && search.date_to && search.date_from > search.date_to) {
      notifications.show({ title: '조회 조건 확인', message: '시작일은 종료일보다 뒤일 수 없습니다.', color: 'orange' });
      return;
    }
    setPage(1);
    setQuery({ ...search });
  };

  const openOriginal = useCallback(async (receiptno) => {
    setDetailLoading(true);
    setPicked([]);
    try {
      const { data } = await axios.get(`${config.api}/originals/${encodeURIComponent(receiptno)}`, authConfig());
      setOriginal(data.receipt);
      // 반품할 수 있는 줄은 처음부터 모두 체크 (필요 없는 줄만 끄면 된다)
      if (!data.receipt.block_reason) setPicked((data.receipt.items || []).filter((line) => !line.block_reason).map((line) => line.lineno));
    } catch (error) {
      notifications.show({ title: '원전표 조회 실패', message: apiErrorMessage(error, '전표를 불러오지 못했습니다.'), color: 'red' });
    } finally {
      setDetailLoading(false);
    }
  }, [config.api]);

  const lines = useMemo(() => original?.items || [], [original]);
  const headerBlocked = original?.block_reason || '';
  const selectable = useMemo(() => (headerBlocked ? [] : lines.filter((line) => !line.block_reason).map((line) => line.lineno)), [lines, headerBlocked]);
  const allPicked = selectable.length > 0 && selectable.every((no) => picked.includes(no));
  const toggle = (lineno) => setPicked((current) => (current.includes(lineno) ? current.filter((no) => no !== lineno) : [...current, lineno]));

  const apply = () => {
    if (!original || !picked.length) return;
    onApply(original, lines.filter((line) => picked.includes(line.lineno)));
  };

  const isInbound = config.kind === 'inbound';
  return (
    <PickerModal opened={opened} onClose={onClose} look="flat" title={`${config.orgTitle} 불러오기`}
      description={isInbound ? '반품할 매입전표를 고르고 줄을 선택하세요. 매출 · 가공 · 재고이동에 쓰인 재고는 반품할 수 없습니다.'
        : '반품받을 매출전표를 고르고 줄을 선택하세요. 판 양에서 이미 반품한 양을 뺀 만큼 반품할 수 있습니다.'}
      icon={<IconFileImport size={21} stroke={1.8} />}
      filters={<div className={own.filterRow}>
        <TextInput size="sm" label="검색어" placeholder={`전표번호 · ${config.party}`} value={search.q} style={{ width: 260 }} leftSection={<IconSearch size={14} />}
          onChange={(event) => { const { value } = event.currentTarget; setSearch((current) => ({ ...current, q: value })); }}
          onKeyDown={(event) => { if (event.key === 'Enter') runSearch(); }} data-autofocus />
        <div style={{ width: 165 }}><span className={own.fieldLabel}>{config.orgDate} 시작</span>
          <ErpDateInput type="date" aria-label={`${config.orgDate} 시작`} value={search.date_from}
            onChange={(event) => { const { value } = event.currentTarget; setSearch((current) => ({ ...current, date_from: value })); }} /></div>
        <div style={{ width: 165 }}><span className={own.fieldLabel}>{config.orgDate} 끝</span>
          <ErpDateInput type="date" aria-label={`${config.orgDate} 끝`} value={search.date_to}
            onChange={(event) => { const { value } = event.currentTarget; setSearch((current) => ({ ...current, date_to: value })); }} /></div>
        <Button size="sm" color="red" leftSection={<IconSearch size={15} />} onClick={runSearch} loading={loading}>조회</Button>
      </div>}
      listTitle={`${config.orgTitle} 목록`} count={total} listHint="전표를 누르면 아래에 줄이 나옵니다" loading={loading || detailLoading}
      selectedCount={picked.length} selectionLabel="줄 선택" onClearSelection={() => setPicked([])}
      pagination={total > PAGE_SIZE ? <Pagination size="sm" color="red" total={Math.ceil(total / PAGE_SIZE)} value={page} onChange={setPage} siblings={1} disabled={loading} /> : null}
      onApply={apply} applyLabel="반품 줄로 넣기" applyDisabled={!picked.length || Boolean(headerBlocked)}>
      <div className={own.pickerSplit}>
        <div className={own.pickerPart}>
          <table className={pickerClasses.table} style={{ width: '100%', minWidth: 900 }} aria-label={`${config.orgTitle} 목록`}>
            <colgroup><col style={{ width: 96 }} /><col style={{ width: 150 }} /><col style={{ width: 150 }} /><col /><col style={{ width: 90 }} />
              <col style={{ width: 110 }} /><col style={{ width: 120 }} /><col style={{ width: 120 }} /></colgroup>
            <thead><tr>
              <th>{config.orgDate}</th><th>전표번호</th><th>{config.party}</th><th>품명</th><th className={pickerClasses.right}>줄</th>
              <th className={pickerClasses.right}>중량</th><th className={pickerClasses.right}>공급가</th>
              <th className={pickerClasses.right}>{isInbound ? '반품 가능 줄' : '반품한 중량'}</th>
            </tr></thead>
            <tbody>
              {rows.map((row) => {
                const active = original?.receiptno === row.receiptno;
                return <tr key={row.receiptno} className={`${pickerClasses.pickRow} ${active || currentNo === row.receiptno ? pickerClasses.currentRow : ''}`} tabIndex={0}
                  onClick={() => { void openOriginal(row.receiptno); }} onKeyDown={(event) => { if (event.key === 'Enter') void openOriginal(row.receiptno); }}>
                  <td>{dateText(row.receptdate)}</td><td title={row.receiptno}>{row.receiptno}</td><td title={row.customname}>{row.customname}</td>
                  <td title={row.first_item || ''}>{row.first_item}{row.line_count > 1 ? ` 외 ${row.line_count - 1}건` : ''}</td>
                  <td className={pickerClasses.right}>{row.line_count}</td>
                  <td className={pickerClasses.right}>{formatNumber(row.total_weight)}</td>
                  <td className={pickerClasses.right}>{formatAmount(row.supply_amount)}</td>
                  <td className={pickerClasses.right}>{isInbound ? `${row.free_lines} / ${row.line_count}` : formatNumber(row.returned_weight)}</td>
                </tr>;
              })}
              {!rows.length && <tr><td colSpan={8} className={pickerClasses.emptyCell}>
                <PickerEmpty title={loading ? '조회하고 있습니다' : '조회된 전표가 없습니다'} description={loading ? '' : '기간이나 검색어를 바꿔 다시 조회해 보세요.'} />
              </td></tr>}
            </tbody>
          </table>
        </div>
        <div className={own.pickerCaption}>
          <div>{original ? `${original.receiptno} · ${original.customname} · ${dateText(original.receptdate)}` : '전표 줄'}</div>
          <span>{original ? `반품 가능 ${selectable.length}줄 / 전체 ${lines.length}줄` : '위에서 전표를 고르세요'}</span>
        </div>
        <div className={own.pickerPart}>
          {headerBlocked && <div className={own.blockedNote}>{headerBlocked}</div>}
          <table className={pickerClasses.table} style={{ width: '100%', minWidth: 1100 }} aria-label="전표 줄">
            <colgroup><col style={{ width: 40 }} /><col style={{ width: 52 }} /><col /><col style={{ width: 90 }} /><col style={{ width: 130 }} />
              <col style={{ width: 90 }} /><col style={{ width: 100 }} /><col style={{ width: 90 }} /><col style={{ width: 100 }} />
              <col style={{ width: 110 }} /><col style={{ width: 100 }} /><col style={{ width: 170 }} /></colgroup>
            <thead><tr>
              <th className={pickerClasses.center}><input type="checkbox" className={pickerClasses.checkbox} aria-label="반품 가능한 줄 전체 선택"
                checked={allPicked} disabled={!selectable.length} onChange={(event) => setPicked(event.currentTarget.checked ? selectable : [])} /></th>
              <th>순번</th><th>품명</th><th>강종</th><th>규격</th>
              <th className={pickerClasses.right}>{config.orgQty} 수량</th><th className={pickerClasses.right}>{config.orgQty} 중량</th>
              <th className={pickerClasses.right}>가능 수량</th><th className={pickerClasses.right}>가능 중량</th>
              <th className={pickerClasses.right}>단가</th><th>창고</th><th>반품 불가 사유</th>
            </tr></thead>
            <tbody>
              {lines.map((line) => {
                const blocked = Boolean(line.block_reason || headerBlocked);
                const on = picked.includes(line.lineno);
                return <tr key={line.lineno} className={blocked ? pickerClasses.disabledRow : on ? pickerClasses.selectedRow : undefined}
                  onClick={() => { if (!blocked) toggle(line.lineno); }} title={line.block_reason || undefined}>
                  <td className={pickerClasses.center}><input type="checkbox" className={pickerClasses.checkbox} checked={on} disabled={blocked}
                    onChange={() => toggle(line.lineno)} onClick={(event) => event.stopPropagation()} aria-label={`${line.lineno}행 선택`} /></td>
                  <td>{line.lineno}</td>
                  <td title={line.itemname}>{line.itemname}{line.productname ? ` · ${line.productname}` : ''}</td>
                  <td>{line.materialname}</td><td>{spec(line)}</td>
                  <td className={pickerClasses.right}>{formatNumber(line.qty)}</td><td className={pickerClasses.right}>{formatNumber(line.weight)}</td>
                  <td className={pickerClasses.right}>{blocked ? '' : formatNumber(line.returnable_qty)}</td>
                  <td className={pickerClasses.right}>{blocked ? '' : formatNumber(line.returnable_weight)}</td>
                  <td className={pickerClasses.right}>{formatAmount(line.unitprice)}</td>
                  <td>{line.warehousecodename}</td>
                  <td className={own.reason} title={line.block_reason || ''}>{line.block_reason || ''}</td>
                </tr>;
              })}
              {!lines.length && <tr><td colSpan={12} className={pickerClasses.emptyCell}>
                <PickerEmpty title={detailLoading ? '불러오고 있습니다' : '전표를 고르면 줄이 나옵니다'} />
              </td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </PickerModal>
  );
}
