// 충전금관리(모스코) · 충전금내역(고객사)이 같이 쓰는 부품: 구역 · 입력 창 · 충전/차감 내역 표
import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react';
import axios from 'axios';
import { Loader, Modal, Pagination, Paper } from '@mantine/core';
import classes from '../../styles/pages/LicenseRevenue.module.css';
import pc from '../../styles/pages/Payroll.module.css';
import px from '../../styles/pages/Prepaid.module.css';
import { ENTRY_LABELS, KIND_TABS, authConfig, fail, num } from './prepaidCommon';

const PAGE_SIZE = 15;
const CHIP = { CHARGE: px.ok, GIFT: px.ok, RETURN: px.ok, CANCEL: px.bad, PAYBACK: px.bad };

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

export function FormModal({ opened, onClose, title, width = 460, busy, submit, onSubmit, disabled, danger, children }) {
  const close = () => { if (!busy) onClose(); };
  return <Modal opened={opened} onClose={close} centered size={width} title={<b className={px.modalTitle}>{title}</b>} radius={10}
    closeOnClickOutside={false} overlayProps={{ backgroundOpacity: 0.25 }}>
    <form className={px.form} onSubmit={(event) => { event.preventDefault(); if (!busy && !disabled) onSubmit(); }}>
      {children}
      <div className={px.actions}>
        {danger}
        <span className={px.grow} />
        <button type="button" className={`${pc.btn} ${pc.btnGray}`} onClick={close} disabled={busy}>닫기</button>
        {submit && <button type="submit" className={`${pc.btn} ${pc.btnRed}`} disabled={busy || disabled}>{busy ? '처리 중' : submit}</button>}
      </div>
    </form>
  </Modal>;
}

export const Field = ({ label, hint, children }) => <label className={px.field}><span>{label}{hint && <small>{hint}</small>}</span>{children}</label>;

const describe = (row, admin) => {
  if (row.entrytype === 'USE' || row.entrytype === 'RETURN') {
    if (!row.customname) return row.refno;
    return `${row.invoicekind === 'CANCEL' ? '수정발행' : '정발행'} ${row.refno} · ${row.customname}${row.entrytype === 'RETURN' ? ' (발행 실패)' : ''}`;
  }
  const paid = row.supplyamt ? `${row.supplyamt > 0 ? '입금' : '반환'} ${num(Math.abs(row.supplyamt + row.vat))}원 (부가세 포함)` : '';
  return [paid, row.depositor, admin && row.entrytype === 'CHARGE' ? `입금일 ${row.ledgerdate}` : '', row.memo].filter(Boolean).join(' · ');
};

// 충전 · 차감 내역: url 은 그 화면의 조회 API, admin 이면 충전 줄에 [충전 취소]
export function LedgerSection({ title, url, params, range, version, admin = false, onCancel }) {
  const [kind, setKind] = useState('TAX');
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const seq = useRef(0);
  const key = JSON.stringify([params, range]);
  const [shown, setShown] = useState(key);
  if (shown !== key) { setShown(key); setPage(1); setData(null); }   // 고객사 · 기간이 바뀌면 앞 고객사 내역이 잠깐도 남지 않게

  const load = useCallback(async () => {
    const my = ++seq.current;
    const [query, period] = JSON.parse(key);
    try {
      const response = await axios.get(url, { ...authConfig(), params: { ...query, ...period, kind, page, size: PAGE_SIZE } });
      if (my === seq.current) setData(response.data);
    } catch (error) {
      if (my === seq.current) fail('내역 조회 실패', error, '충전 내역을 불러오지 못했습니다.');
    }
  }, [url, key, kind, page]);
  const runLoad = useEffectEvent(() => { void load(); });
  useEffect(() => { runLoad(); }, [url, key, kind, page, version]);

  const ai = kind === 'AI';
  const unit = ai ? '회' : '원';
  const total = data?.total;
  const pages = Math.max(1, Math.ceil((total?.count || 0) / PAGE_SIZE));
  return <Section title={title} sub={total ? `${num(total.count)}건` : ''}
    tools={<Tabs tabs={KIND_TABS} value={kind} label="내역 종류" onChange={(value) => { setKind(value); setPage(1); setData(null); }} />}>
    <div className={px.scroll}>
      <table className={`${classes.table} ${px.table}`}>
        <thead><tr><th className={px.time}>일시</th><th className={px.kind}>구분</th><th>내용</th><th className={px.who}>{admin ? '처리' : '사용자'}</th>
          {ai && <th className={`${classes.num} ${px.money}`}>기본 제공 사용(회)</th>}
          <th className={`${classes.num} ${px.money}`}>충전({unit})</th><th className={`${classes.num} ${px.money}`}>차감({unit})</th>
          <th className={`${classes.num} ${px.money}`}>{ai ? '충전 남은(회)' : '잔액(원)'}</th>{admin && <th className={px.act} />}</tr></thead>
        <tbody>
          {(data?.items || []).map((row) => {
            const use = row.entrytype === 'USE' || row.entrytype === 'RETURN';
            return <tr key={row.ledgerid}>
              <td>{row.at}</td>
              <td><span className={`${px.chip} ${CHIP[row.entrytype] || ''}`}>{ENTRY_LABELS[row.entrytype]}</span></td>
              <td className={px.text} title={describe(row, admin)}>{describe(row, admin)}</td>
              <td>{row.who}</td>
              {ai && <td className={classes.num}>{row.freeqty ? num(row.freeqty) : ''}</td>}
              <td className={classes.num}>{use ? '' : num(row.qty)}</td>
              <td className={classes.num}>{use && row.qty ? num(-row.qty) : ''}</td>
              <td className={`${classes.num} ${row.balance < 0 ? classes.down : ''}`}>{num(row.balance)}</td>
              {admin && <td>{['CHARGE', 'GIFT'].includes(row.entrytype) && (row.canceled ? <span className={px.muted}>취소됨</span>
                : <button type="button" className={pc.linkBtn} onClick={() => onCancel(row, kind)}>충전 취소</button>)}</td>}
            </tr>;
          })}
          {!data?.items?.length && <tr><td colSpan={9} className={classes.noRows}>{data ? '내역이 없습니다.' : <Loader size="sm" color="red" />}</td></tr>}
        </tbody>
        {total?.count > 0 && <tfoot><tr><td colSpan={4}>조회기간 합계</td>{ai && <td className={classes.num}>{num(total.free)}</td>}
          <td className={classes.num}>{num(total.charged)}</td><td className={classes.num}>{num(total.used)}</td><td />{admin && <td />}</tr></tfoot>}
      </table>
    </div>
    {pages > 1 && <div className={px.pager}><Pagination size="sm" color="red" value={page} total={pages} onChange={setPage} /></div>}
  </Section>;
}
