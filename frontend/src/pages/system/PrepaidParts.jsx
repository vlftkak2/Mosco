// 충전금관리(모스코) · 충전금현황(고객사)이 같이 쓰는 부품: 구역 · 입력 창 · 충전/차감 내역 표
import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react';
import axios from 'axios';
import { Loader, Modal, Pagination, Paper } from '@mantine/core';
import base from '../../styles/components/ConfirmDeleteModal.module.css';
import ca from '../../styles/components/ConfirmActionModal.module.css';
import classes from '../../styles/pages/LicenseRevenue.module.css';
import pc from '../../styles/pages/Payroll.module.css';
import { ColumnResizeHandle, pickerClasses, useResizableColumns } from '../../components/common/PickerModal';
import px from '../../styles/pages/Prepaid.module.css';
import { authConfig, entryLabel, fail, num } from './prepaidCommon';

export const PAGE_SIZES = [15, 50];   // 쪽당 줄 수 선택 (처음은 15)
const COLUMNS = [{ key: 'at', label: '일시', width: 136 }, { key: 'kind', label: '구분', width: 92 }, { key: 'text', label: '내용', width: 360 },
  { key: 'who', label: '사용자', width: 110 }, { key: 'in', label: '충전', width: 120, num: true }, { key: 'out', label: '차감', width: 120, num: true },
  { key: 'balance', label: '잔액', width: 120, num: true }];
const ADMIN_COLUMNS = [...COLUMNS.slice(0, 3), { key: 'who', label: '처리', width: 110 }, { key: 'cost', label: 'AI 원가', width: 90, num: true, title: 'AI 실제 원가 (배수 전)' },
  ...COLUMNS.slice(4), { key: 'cancel', label: '충전 취소', width: 92 }];
const CHIP = { '입금 충전': px.ok, '무상 지급': px.ok, 되돌림: px.ok, '충전 취소': px.bad, 환불: px.bad, AI: px.ai };

export function Section({ title, sub, tools, children }) {
  return <Paper className={classes.panel} withBorder>
    <div className={classes.panelHead}>
      <h3 className={px.title}>{title}</h3>
      {sub && <span className={px.sub}>{sub}</span>}
      {tools && <div className={px.tools}>{tools}</div>}
    </div>
    {children}
  </Paper>;
}

export function Tabs({ tabs, value, onChange, label }) {
  return <div className={`${classes.viewTabs} ${px.tabs}`} role="tablist" aria-label={label}>
    {tabs.map(([key, text]) => <button key={key} type="button" role="tab" aria-selected={key === value}
      className={`${classes.viewTab} ${key === value ? classes.viewTabActive : ''}`} onClick={() => onChange(key)}>{text}</button>)}
  </div>;
}

// 입력 창: 확인 창(매입등록 삭제 창)과 같은 모양 — 위 동그란 아이콘 · 제목 · 대상 알약, 아래 같은 너비 버튼
//  extra: 닫기 왼쪽에 둘 버튼 { label, onClick }
// 열 너비를 끌어서 바꾸는 표 (두 번 누르면 원래대로). columns: [{ key, label, width, num, title, fixed }]
export function GridTable({ columns, className = '', children }) {
  const cols = useResizableColumns(columns);
  return <table className={`${classes.table} ${px.table} ${px.grid2} ${className}`} style={{ width: `max(100%, ${cols.tableWidth}px)`, tableLayout: 'fixed' }}>
    <colgroup>{columns.map((c) => <col key={c.key} data-column-key={c.key} style={{ width: cols.widthOf(c) }} />)}</colgroup>
    <thead><tr>{columns.map((c) => <th key={c.key} title={c.title} className={`${c.num ? classes.num : ''} ${c.fixed ? '' : pickerClasses.resizableHead}`}>
      {c.label}{c.fixed ? null : <ColumnResizeHandle column={c} columns={cols} />}</th>)}</tr></thead>
    {children}
  </table>;
}

// 쪽 번호: 한 쪽뿐이어도 보인다 (다른 목록 화면과 같이). 줄이 없을 때만 숨긴다. onSize 가 있으면 왼쪽에 건수 · 쪽당 줄 수
// keep = 줄이 없어도 자리를 남긴다 (0건 · 누를 수 없음) — 내용이 바뀌어도 화면 높이가 변하지 않게
export const Pager = ({ page, total, size, onChange, onSize, keep = false }) => (total > 0 || keep
  ? <div className={`${px.pager} ${onSize ? px.pagerSplit : ''}`}>
    {onSize && <span className={px.pagerLeft}>총 <b>{num(total)}</b>건
      <select className={`${pc.input} ${px.sizeSelect}`} aria-label="쪽당 줄 수" value={size} onChange={(e) => onSize(Number(e.currentTarget.value))}>
        {PAGE_SIZES.map((n) => <option key={n} value={n}>{n}개씩</option>)}
      </select></span>}
    <Pagination size="sm" color="red" withEdges value={page} total={Math.max(1, Math.ceil(total / size))} onChange={onChange} disabled={!total} />
    {onSize && <span className={px.pagerLeft} aria-hidden />}
  </div> : null);

// 두 가지 중 하나 고르기 (창 안): 칸 전체 너비를 반씩
export function Segment({ tabs, value, onChange, label }) {
  return <div className={px.seg} role="tablist" aria-label={label}>
    {tabs.map(([key, text]) => <button key={key} type="button" role="tab" aria-selected={key === value} onClick={() => onChange(key)}>{text}</button>)}
  </div>;
}

// 창 안의 묶음 (제목 · 설명 + 입력 칸)
export const Card = ({ title, sub, children }) => <div className={px.card}>
  <div className={px.cardHead}><b>{title}</b>{sub && <small>{sub}</small>}</div>{children}</div>;

export function FormModal({ opened, onClose, icon, tone, title, target, width = 440, busy, submit, onSubmit, disabled, extra, children }) {
  const close = () => { if (!busy) onClose(); };
  const count = 1 + (submit ? 1 : 0) + (extra ? 1 : 0);
  return <Modal opened={opened} onClose={close} centered size={width} withCloseButton={false} padding={0} radius={16} returnFocus={false}
    closeOnClickOutside={false} closeOnEscape={!busy} overlayProps={{ backgroundOpacity: 0.2 }} classNames={{ content: `${base.content} ${px.formContent}`, body: px.formBody }}>
    <form className={px.form} onSubmit={(event) => { event.preventDefault(); if (!busy && !disabled) onSubmit(); }}>
      <div className={`${base.top} ${px.top}`}>
        {icon && <span className={`${base.icon} ${tone === 'orange' ? ca.iconOrange : tone === 'navy' ? px.iconNavy : ''}`} aria-hidden="true">{icon}</span>}
        <h2>{title}</h2>
        {target && <span className={base.target}>{target}</span>}
      </div>
      <div className={px.body}>{children}</div>
      <div className={base.actions} style={{ gridTemplateColumns: `repeat(${count}, minmax(0, 1fr))` }}>
        {extra && <button type="button" className={`${base.confirm} ${ca.dark} ${ca.oneLine}`} onClick={extra.onClick} disabled={busy}>{extra.label}</button>}
        <button type="button" className={`${base.cancel} ${ca.oneLine}`} onClick={close} disabled={busy}>닫기</button>
        {submit && <button type="submit" className={`${base.confirm} ${ca.oneLine}`} disabled={busy || disabled}>
          {busy && <span className={base.spinner} aria-hidden="true" />}{submit}</button>}
      </div>
    </form>
  </Modal>;
}

//  hint: 이름 옆 작은 글씨 · help: 칸 아래 설명
export const Field = ({ label, hint, help, children }) => <label className={px.field}><span>{label}{hint && <small>{hint}</small>}</span>{children}
  {help && <em className={px.help}>{help}</em>}</label>;

const describe = (row) => {
  if (row.kind === 'AI') return row.refno;   // AI 주문서인식 · AI 업무비서
  if (row.entrytype === 'USE' || row.entrytype === 'RETURN') {
    if (!row.customname) return row.refno;
    // 12/12: 접수된 뒤 실패한 건은 차감 그대로(접수 후 발행 실패 표시), 접수되지 않은 실패만 되돌림 줄이 생긴다
    const note = row.entrytype === 'RETURN' ? ' (접수되지 않아 되돌림)' : row.chargedfail ? ' (접수 후 발행 실패)' : '';
    return `${row.invoicekind === 'CANCEL' ? '수정발행' : '정발행'} ${row.refno} · ${row.customname}${note}`;
  }
  const paid = row.supplyamt ? `${row.supplyamt > 0 ? '입금' : row.entrytype === 'CANCEL' ? '입금 취소' : '반환'} ${num(Math.abs(row.supplyamt + row.vat))}원 (부가세 포함)` : '';
  // 운영사가 나중에 취소한 충전은 고객사 화면에도 취소됨을 남긴다 (아래 '충전 취소' 줄과 짝)
  return [row.canceled ? '취소됨' : '', paid, row.depositor, row.memo].filter(Boolean).join(' · ');
};

// 충전 · 차감 내역 (계산서 · AI 한 목록, 원): url 은 그 화면의 조회 API. admin 이면 처리자 · AI 원가 · [충전 취소]
export function LedgerSection({ title, url, params, range, version, admin = false, onCancel, tools }) {
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(PAGE_SIZES[0]);
  const [data, setData] = useState(null);
  const seq = useRef(0);
  const key = JSON.stringify([params, range]);
  const [shown, setShown] = useState(key);
  if (shown !== key) { setShown(key); setPage(1); }
  const sig = JSON.stringify([key, page, size]);

  const load = useCallback(async () => {
    const my = ++seq.current;
    const [query, period] = JSON.parse(key);
    try {
      const response = await axios.get(url, { ...authConfig(), params: { ...query, ...period, page, size } });
      if (my === seq.current) setData({ ...response.data, sig });
    } catch (error) {
      if (my === seq.current) fail('내역 조회 실패', error, '충전 내역을 불러오지 못했습니다.');
    }
  }, [url, key, page, size, sig]);
  const runLoad = useEffectEvent(() => { void load(); });
  useEffect(() => { runLoad(); }, [url, key, page, size, version]);

  // 새 내역이 오기 전까지 앞 내역을 흐리게 보여 준다 (표 높이가 줄었다 늘지 않게)
  const stale = Boolean(data) && data.sig !== sig;
  const total = data?.total;
  const cols = admin ? 8 : 7;
  // 고객사를 바꿔도 화면이 흔들리지 않게 표 자리를 한 쪽(최대 15줄)만큼 늘 잡아 둔다 (12/12):
  // 내역 줄 수가 다른 고객사로 바꾸면 표 높이가 줄어 아래로 내려가 있던 화면이 위로 튀었다. 머리줄 36 + 줄 38 × N + 합계 38 (px)
  const reserve = 36 + Math.min(size, 15) * 38 + 38;
  return <Section title={title} tools={tools}>
    <div className={`${px.scroll} ${stale ? px.stale : ''}`} aria-busy={stale} style={{ minHeight: reserve }}>
      <GridTable columns={admin ? ADMIN_COLUMNS : COLUMNS}>
        <tbody>
          {(data?.items || []).map((row) => {
            const use = row.entrytype === 'USE' || row.entrytype === 'RETURN';
            const label = entryLabel(row);
            return <tr key={row.ledgerid}>
              <td>{row.at}</td>
              <td><span className={`${px.chip} ${CHIP[label] || ''}`}>{label}</span></td>
              <td className={px.text} title={describe(row)}>{describe(row)}</td>
              <td>{row.who}</td>
              {admin && <td className={`${classes.num} ${px.muted}`}>{row.cost_krw ? num(row.cost_krw) : ''}</td>}
              <td className={classes.num}>{use ? '' : num(row.qty)}</td>
              <td className={classes.num}>{use && row.qty ? num(-row.qty) : ''}</td>
              <td className={`${classes.num} ${row.balance < 0 ? classes.down : ''}`}>{num(row.balance)}</td>
              {admin && <td>{['CHARGE', 'GIFT'].includes(row.entrytype) && (row.canceled ? <span className={px.canceled}>취소됨</span>
                : <button type="button" className={pc.linkBtn} onClick={() => onCancel(row)}>충전 취소</button>)}</td>}
            </tr>;
          })}
          {!data?.items?.length && <tr><td colSpan={cols + (admin ? 1 : 0)} className={classes.noRows}>{data ? '내역이 없습니다.' : <Loader size="sm" color="red" />}</td></tr>}
        </tbody>
        {total?.count > 0 && <tfoot><tr><td colSpan={admin ? 5 : 4}>조회기간 합계</td>
          <td className={classes.num}>{num(total.charged)}</td><td className={classes.num}>{num(total.used)}</td><td />{admin && <td />}</tr></tfoot>}
      </GridTable>
    </div>
    <Pager page={page} total={total?.count || 0} size={size} onChange={setPage} onSize={(n) => { setSize(n); setPage(1); }} keep />
  </Section>;
}
