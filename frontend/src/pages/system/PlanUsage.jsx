// 충전금내역 (설정 › 요금관리 · 고객사 PLAN_USAGE) — 우리 회사 요금제 · 계산서 잔액 · AI 남은 횟수 · 월별 이용료 · 사용 내역
// 고객사는 보기와 충전 요청만 한다. 단가와 잔액은 모스코가 충전금관리에서 바꾼다 (서버: backend/services/masterdata/Prepaid.py)
import { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { Box } from '@mantine/core';
import { IconFileInvoice, IconId, IconSparkles } from '@tabler/icons-react';
import { DashboardHeader, KPI_PALETTE, KpiCard, KpiGrid, PeriodFilter } from '../../components/common/DashboardKit';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import usePageReactivated from '../../components/common/usePageReactivated';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import searchClasses from '../../styles/pages/InboundSearch.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/LicenseRevenue.module.css';
import pc from '../../styles/pages/Payroll.module.css';
import px from '../../styles/pages/Prepaid.module.css';
import { Field, FormModal, LedgerSection, Section } from './PrepaidParts';
import { authConfig, done, fail, issuable, kstToday, monthStart, num, periodOk, requestText, withVat } from './prepaidCommon';

const PLAN_NAMES = { BASIC: '기본형', EXTENDED: '확장형' };
const REQUEST_STATUS = { PENDING: ['입금 확인 중', px.warn], DONE: ['충전 완료', px.ok], REJECTED: ['반려', px.bad], CANCELED: ['취소함', ''] };

function RequestModal({ kind, data, onClose, onSaved }) {
  const tax = kind === 'TAX';
  const choices = tax ? data.options.charge_amounts.map((v) => ({ qty: v, price: v })) : data.options.ai_packs.map((p) => ({ qty: p.count, price: p.price }));
  const [picked, setPicked] = useState(choices[Math.min(1, choices.length - 1)]);
  const [depositor, setDepositor] = useState(localStorage.getItem('user_companyname') || '');
  const [busy, setBusy] = useState(false);
  const fee = data.tax.issue_fee;
  const save = async () => {
    setBusy(true);
    try {
      await axios.post('/api/prepaid/my/requests', { kind, qty: picked.qty, depositor }, authConfig());
      done('충전 요청', '입금이 확인되면 충전됩니다.');
      onSaved();
    } catch (error) { fail('충전 요청 실패', error, '충전을 요청하지 못했습니다.'); } finally { setBusy(false); }
  };
  return <FormModal opened onClose={onClose} busy={busy} title={tax ? '계산서 충전' : 'AI 충전'} submit="충전 요청" onSubmit={save} disabled={!depositor.trim()}>
    <div className={px.picks} role="radiogroup" aria-label="충전 선택">
      {choices.map((c) => <button key={c.qty} type="button" role="radio" aria-checked={c.qty === picked.qty} className={`${px.pick} ${c.qty === picked.qty ? px.pickOn : ''}`} onClick={() => setPicked(c)}>
        {num(c.qty)}{tax ? '원' : '회'}<small>{tax ? (fee ? `약 ${num(c.qty / fee - 0.5)}건` : '') : `${num(c.price)}원`}</small></button>)}
    </div>
    <div className={px.pay}><span>입금하실 금액 (부가세 포함)</span><b>{num(withVat(picked.price))}원</b></div>
    <div className={px.box}>입금 계좌 <b>{data.options.bank_info || '관리자에게 문의해 주세요.'}</b></div>
    <Field label="입금자명"><input className={pc.input} value={depositor} maxLength={50} onChange={(e) => setDepositor(e.currentTarget.value)} /></Field>
  </FormModal>;
}

const MONTH_ROWS = [
  ['이용료 합계', (m) => m.license + m.tax + m.ai],
  ['요금제', (m) => m.license],
  ['계산서 이용료', (m) => m.tax, (m) => m.tax_count, '건'],
  ['AI 충전', (m) => m.ai, (m) => m.ai_count, '회'],
];
function MonthTable({ months }) {
  const cell = (list, [, value, count, unit]) => {
    const amount = list.reduce((sum, m) => sum + value(m), 0);
    const cases = count ? list.reduce((sum, m) => sum + count(m), 0) : 0;
    return amount || cases ? <>{num(amount)}{cases ? <span className={classes.flat}> ({num(cases)}{unit})</span> : null}</> : <span className={classes.zero}>-</span>;
  };
  return <div className={px.scroll}><table className={`${classes.table} ${classes.summaryTable}`}>
    <thead><tr><th className={classes.stickyCol}>구분</th>{months.map((m) => <th key={m.month} className={`${classes.num} ${m.current ? classes.estimatedHead : ''}`}>
      {m.month.slice(2, 4)}년 {Number(m.month.slice(5))}월{m.current && <small>(진행 중)</small>}</th>)}<th className={`${classes.num} ${classes.totalCol}`}>기간 합계</th></tr></thead>
    <tbody>{MONTH_ROWS.map((row, index) => <tr key={row[0]} className={index ? '' : classes.strongRow}><td className={classes.stickyCol}>{row[0]}</td>
      {months.map((m) => <td key={m.month} className={`${classes.num} ${m.current ? classes.estimatedCell : ''}`}>{cell([m], row)}</td>)}
      <td className={`${classes.num} ${classes.totalCol}`}>{cell(months, row)}</td></tr>)}</tbody>
  </table></div>;
}

export default function PlanUsage() {
  const [inputs, setInputs] = useState(() => ({ date_from: monthStart(3), date_to: kstToday() }));
  const [range, setRange] = useState(inputs);
  const [user, setUser] = useState('');
  const [query, setQuery] = useState('');
  const [data, setData] = useState(null);
  const [modal, setModal] = useState('');
  const [version, setVersion] = useState(0);
  const [loading, setLoading] = useState(false);
  const seq = useRef(0);

  const load = useCallback(async () => {
    const my = ++seq.current;
    setLoading(true);
    try {
      const response = await axios.get('/api/prepaid/my', { ...authConfig(), params: range });
      if (my === seq.current) { setData(response.data); setVersion((v) => v + 1); }
    } catch (error) {
      if (my === seq.current) fail('충전금내역 조회 실패', error, '충전금내역을 불러오지 못했습니다.');
    } finally { if (my === seq.current) setLoading(false); }
  }, [range]);
  useEffect(() => { void load(); }, [load]);
  usePageReactivated(() => { void load(); });
  const search = useCallback(() => { if (periodOk(inputs)) { setQuery(user); setRange({ ...inputs }); } }, [inputs, user]);
  useErpPageRibbon({ onSearch: search, useSaveColor: false });

  const cancel = async (request) => {
    try {
      await axios.post(`/api/prepaid/my/requests/${request.requestid}/cancel`, {}, authConfig());
      done('요청 취소', '충전 요청을 취소했습니다.');
    } catch (error) { fail('요청 취소 실패', error, '충전 요청을 취소하지 못했습니다.'); }
    void load();
  };
  const { plan, tax, ai, prepaid } = data || {};
  const waiting = (kind) => data.requests.some((r) => r.kind === kind && r.status === 'PENDING');
  const chargeButton = (kind) => <button type="button" className={px.kpiBtn} disabled={waiting(kind)} onClick={() => setModal(kind)}>{waiting(kind) ? '입금 확인 중' : '충전'}</button>;
  const cases = data ? issuable(tax.balance, tax.issue_fee) : null;

  return <Box className={`${simpleTheme.simple} ${sharedClasses.pageShell} ${searchClasses.page} ${classes.page}`}>
    <DashboardHeader parent="설정" title="충전금내역">
      <PeriodFilter value={inputs} onChange={setInputs} onSearch={search} loading={loading}>
        <input className={`${pc.input} ${px.filter}`} placeholder="사용자" aria-label="사용자" value={user} onChange={(e) => setUser(e.currentTarget.value)} onKeyDown={(e) => { if (e.key === 'Enter') search(); }} />
      </PeriodFilter>
    </DashboardHeader>
    {data && <div className={classes.scroll}>
      <KpiGrid count={3}>
        <KpiCard palette={KPI_PALETTE.slate} icon={IconId} label="요금제" value={PLAN_NAMES[plan.code] || plan.code} unit=""
          basis={plan.amount ? `월 ${num(plan.amount)}원 · 계정 ${num(plan.seats)}개 · 부가세 별도` : `계정 ${num(plan.seats)}개`}
          trend={plan.end ? <span className={px.muted}>이용기간 {plan.start} ~ {plan.end}</span> : null} />
        {prepaid ? <KpiCard palette={KPI_PALETTE.blue} icon={IconFileInvoice} label="계산서 잔액" value={num(tax.balance)} negative={tax.balance < 0}
          basis={`${cases === null ? '' : `약 ${num(cases)}건 발행 가능 · `}정발행 ${num(tax.issue_fee)}원 · 수정발행 ${num(tax.amend_fee)}원`} trend={chargeButton('TAX')} />
          : <KpiCard palette={KPI_PALETTE.blue} icon={IconFileInvoice} label="계산서 이용료" basis={`후불 · 정발행 ${num(tax.issue_fee)}원 · 수정발행 ${num(tax.amend_fee)}원`} value="월말 청구" unit="" />}
        {prepaid ? <KpiCard palette={KPI_PALETTE.green} icon={IconSparkles} label="AI 남은 횟수" value={num(ai.free_left + Math.max(0, ai.balance))} unit="회"
          basis={`이번 달 기본 ${num(ai.free_left)}/${num(ai.free)}회 + 충전 ${num(ai.balance)}회 · 주문서 1건 ${num(ai.order_cost)}회`} trend={chargeButton('AI')} />
          : <KpiCard palette={KPI_PALETTE.green} icon={IconSparkles} label="AI" basis="이용 횟수는 AI 주문서인식 화면에서 확인" value="기본 제공" unit="" />}
      </KpiGrid>
      {data.requests.length > 0 && <Section title="충전 요청"><ul className={px.requests}>
        {data.requests.slice(0, 3).map((r) => <li key={r.requestid}><span className={`${px.chip} ${REQUEST_STATUS[r.status][1]}`}>{REQUEST_STATUS[r.status][0]}</span>
          <b>{requestText(r)}</b><span>입금액 {num(r.supplyamt + r.vat)}원</span><span className={px.muted}>{r.at} · {r.depositor}{r.memo ? ` · ${r.memo}` : ''}</span><span className={px.grow} />
          {r.status === 'PENDING' && <button type="button" className={pc.linkBtn} onClick={() => cancel(r)}>요청 취소</button>}</li>)}
      </ul></Section>}
      <Section title="월별 요약" sub="원 · 부가세 별도"><MonthTable months={data.months} /></Section>
      {(prepaid || tax.balance !== 0) && <LedgerSection title="사용 내역" url="/api/prepaid/my/history" params={{ q: query }} range={range} version={version} />}
    </div>}
    {modal && <RequestModal kind={modal} data={data} onClose={() => setModal('')} onSaved={() => { setModal(''); void load(); }} />}
  </Box>;
}
