// 충전금내역 (설정 › 요금관리 · 고객사 PLAN_USAGE) — 우리 회사 요금제 · 충전금 잔액 · 월별 이용료 · 계산서/AI 사용 내역
// 충전금 하나(원)를 세금계산서와 AI 가 같이 쓴다. 고객사는 보기와 충전 요청만 한다 (서버: backend/services/masterdata/Prepaid.py)
import { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { Box } from '@mantine/core';
import { IconChartBar, IconCoin, IconId, IconWallet } from '@tabler/icons-react';
import { DashboardHeader, KPI_PALETTE, KpiCard, KpiGrid, PeriodFilter } from '../../components/common/DashboardKit';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import usePageReactivated from '../../components/common/usePageReactivated';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import searchClasses from '../../styles/pages/InboundSearch.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/LicenseRevenue.module.css';
import pc from '../../styles/pages/Payroll.module.css';
import px from '../../styles/pages/Prepaid.module.css';
import ca from '../../styles/components/ConfirmActionModal.module.css';
import { Field, FormModal, LedgerSection, Section } from './PrepaidParts';
import { NEED_LEVEL, authConfig, done, fail, issuable, kstToday, monthStart, needLevel, num, periodOk, requestText, withVat } from './prepaidCommon';

const PLAN_NAMES = { BASIC: '기본형', EXTENDED: '확장형' };
const REQUEST_STATUS = { PENDING: ['입금 확인 중', px.warn], DONE: ['충전 완료', px.ok], REJECTED: ['반려', px.bad], CANCELED: ['취소함', ''] };

function RequestModal({ data, onClose, onSaved }) {
  const amounts = data.charge_amounts;
  const [picked, setPicked] = useState(amounts[Math.min(1, amounts.length - 1)]);
  const [depositor, setDepositor] = useState(localStorage.getItem('user_companyname') || '');
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      await axios.post('/api/prepaid/my/requests', { qty: picked, depositor }, authConfig());
      done('충전 요청', '입금이 확인되면 충전됩니다.');
      onSaved();
    } catch (error) { fail('충전 요청 실패', error, '충전을 요청하지 못했습니다.'); } finally { setBusy(false); }
  };
  return <FormModal opened onClose={onClose} busy={busy} icon={<IconCoin size={24} stroke={1.8} />} title="충전금 충전" target="입금이 확인되면 충전됩니다"
    submit="충전 요청" onSubmit={save} disabled={!depositor.trim()}>
    <div className={px.picks} role="radiogroup" aria-label="충전 금액">
      {amounts.map((value) => <button key={value} type="button" role="radio" aria-checked={value === picked} className={`${px.pick} ${value === picked ? px.pickOn : ''}`}
        onClick={() => setPicked(value)}>{num(value)}원<small>{data.issue_fee ? `계산서 약 ${num(Math.floor(value / data.issue_fee))}건` : ''}</small></button>)}
    </div>
    <dl className={ca.summary}>
      <div><dt>입금하실 금액 <small className={px.muted}>부가세 포함</small></dt><dd className={px.big}>{num(withVat(picked))}원</dd></div>
      <div><dt>입금 계좌</dt><dd title={data.bank_info || ''}>{data.bank_info || '관리자에게 문의해 주세요.'}</dd></div>
    </dl>
    <Field label="입금자명"><input className={pc.input} value={depositor} maxLength={50} onChange={(e) => setDepositor(e.currentTarget.value)} /></Field>
  </FormModal>;
}

const MONTH_ROWS = [
  ['이용료 합계', (m) => m.license + m.tax + m.ai],
  ['요금제', (m) => m.license],
  ['세금계산서', (m) => m.tax, (m) => m.tax_count, '건'],
  ['AI', (m) => m.ai, (m) => m.ai_count, '회'],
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
  const [modal, setModal] = useState(false);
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
    window.dispatchEvent(new Event('prepaid-changed'));
  };
  const { plan, prepaid } = data || {};
  const waiting = data?.requests.some((r) => r.status === 'PENDING');
  const now = data?.months.find((m) => m.current);
  const cases = data ? issuable(data.balance, data.issue_fee) : null;
  const level = data ? needLevel(data) : null;   // 잔액 부족 · 잔액 없음 · 발행 불가 (헤더 종 알림과 같은 기준)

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
        {prepaid ? <KpiCard palette={KPI_PALETTE.blue} icon={IconWallet} label="충전금 잔액" value={num(data.balance)} negative={data.balance < 0}
          basis={level ? NEED_LEVEL[level].title(data.balance) : `계산서 · AI 공용${cases === null ? '' : ` · 계산서 약 ${num(cases)}건`}`}
          trend={<>{level && <span className={`${px.chip} ${level === 'low' ? px.warn : px.bad} ${px.needTag}`}>{NEED_LEVEL[level].tag}</span>}<button type="button" className={px.kpiBtn} disabled={waiting} onClick={() => setModal(true)}>{waiting ? '입금 확인 중' : '충전'}</button></>} />
          : <KpiCard palette={KPI_PALETTE.blue} icon={IconWallet} label="이용료" basis={`후불 · 정발행 ${num(data.issue_fee)}원 · 수정발행 ${num(data.amend_fee)}원`} value="월말 청구" unit="" />}
        <KpiCard palette={KPI_PALETTE.green} icon={IconChartBar} label="이번 달 사용" value={num((now?.tax || 0) + (now?.ai || 0))}
          basis={`세금계산서 ${num(now?.tax || 0)}원 · AI ${num(now?.ai || 0)}원 · 부가세 별도`} />
      </KpiGrid>
      {data.requests.length > 0 && <Section title="충전 요청"><ul className={px.requests}>
        {data.requests.map((r) => <li key={r.requestid}><span className={`${px.chip} ${REQUEST_STATUS[r.status][1]}`}>{REQUEST_STATUS[r.status][0]}</span>
          <b>{requestText(r)}</b><span>입금액 {num(r.supplyamt + r.vat)}원</span><span className={px.muted}>{r.at} · {r.depositor}{r.memo ? ` · ${r.memo}` : ''}</span><span className={px.grow} />
          {r.status === 'PENDING' && <button type="button" className={pc.linkBtn} onClick={() => cancel(r)}>요청 취소</button>}</li>)}
      </ul></Section>}
      <Section title="월별 요약"><MonthTable months={data.months} /></Section>
      {(prepaid || data.balance !== 0) && <LedgerSection title="사용 내역" url="/api/prepaid/my/history" params={{ q: query }} range={range} version={version} />}
    </div>}
    {modal && <RequestModal data={data} onClose={() => setModal(false)} onSaved={() => { setModal(false); void load(); window.dispatchEvent(new Event('prepaid-changed')); }} />}
  </Box>;
}
