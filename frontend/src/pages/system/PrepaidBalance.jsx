// 충전금관리 (어드민 › 서비스관리 · 모스코 전용 PREPAID_BALANCE)
//  잔액은 고객사마다 하나(원) — 세금계산서와 AI 가 같이 쓴다. 모스코가 하는 일은 입금 충전 · 환불 두 가지.
//  위: 요약 카드 / 충전 요청(있을 때만 · [입금 확인] 한 번으로 충전) / 고객사별 잔액 (줄을 누르면 아래 내역) / 고른 고객사의 충전 · 차감 내역
//  창: 입금 충전 · 환불 · 충전 취소 · 기본 요금 설정 · 고객사 요금
// 서버: backend/services/masterdata/Prepaid.py — 잔액은 장부 합계, 잘못 넣은 충전은 지우지 않고 반대 기록으로 되돌린다
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Box } from '@mantine/core';
import { IconAlertTriangle, IconArrowBackUp, IconCoin, IconInbox, IconSettings, IconWallet, IconX } from '@tabler/icons-react';
import { DashboardHeader, KPI_PALETTE, KpiCard, KpiGrid, PeriodFilter } from '../../components/common/DashboardKit';
import ConfirmActionModal, { ConfirmNotice, ConfirmSummary } from '../../components/common/ConfirmActionModal';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import usePageReactivated from '../../components/common/usePageReactivated';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import searchClasses from '../../styles/pages/InboundSearch.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/LicenseRevenue.module.css';
import pc from '../../styles/pages/Payroll.module.css';
import px from '../../styles/pages/Prepaid.module.css';
import ca from '../../styles/components/ConfirmActionModal.module.css';
import { newRequestKey } from '../../utils/requestKey';
import { Card, Field, FormModal, GridTable, LedgerSection, PAGE_SIZES, Pager, Section, Segment } from './PrepaidParts';
import { authConfig, digits, done, fail, issuable, kstToday, monthStart, num, periodOk, requestText, withVat } from './prepaidCommon';

const API = '/api/prepaid-admin';
const BOLTA_COST = 90;   // 볼타 건당 원가 (부가세 별도) — 이보다 낮게 저장하면 한 번 더 묻는다
const FILTERS = [['', '전체'], ['low', '충전 필요'], ['prepaid', '충전식'], ['postpaid', '후불']];
const COMPANY_COLUMNS = [{ key: 'name', label: '고객사', width: 170 }, { key: 'pay', label: '결제 방식', width: 90 },
  { key: 'fee', label: '정발행 / 수정발행', width: 130, num: true }, { key: 'balance', label: '충전금 잔액', width: 150, num: true },
  { key: 'cases', label: '발행 가능(건)', width: 110, num: true }, { key: 'tax', label: '이번 달 계산서', width: 120, num: true },
  { key: 'ai', label: '이번 달 AI', width: 110, num: true }, { key: 'last', label: '마지막 충전', width: 110 }, { key: 'act', label: '관리', width: 104, fixed: true }];
const REQUEST_COLUMNS = [{ key: 'at', label: '요청 일시', width: 136 }, { key: 'name', label: '고객사', width: 170 }, { key: 'qty', label: '충전(원)', width: 120, num: true },
  { key: 'pay', label: '입금액(부가세 포함)', width: 150, num: true }, { key: 'who', label: '입금자', width: 140 }, { key: 'act', label: '', width: 150, fixed: true }];
const ENTRY_TABS = [['CHARGE', '입금 충전'], ['PAYBACK', '환불']];
const MARKUPS = [100, 150, 200, 250, 300, 400, 500];   // AI 원가 배수 % (고객사에는 보이지 않음)
const RATE_LABELS = {
  prepaid: '결제 방식', issue_fee: '정발행 단가', amend_fee: '수정발행 단가', overdraft: '부족 허용', low_balance: '부족 알림 기준',
  ai_markup_pct: 'AI 원가 배수', usd_krw: '환율', charge_amounts: '충전 금액', bank_info: '입금 계좌',
};
const rateText = (key, value) => {
  if (key === 'prepaid') return value ? '충전식' : '후불';
  if (value === null || value === undefined) return '기본값';
  if (key === 'charge_amounts') return value.map(num).join(' · ');
  if (key === 'ai_markup_pct') return `${value / 100}배`;
  return typeof value === 'number' ? num(value) : value || '없음';
};
// 숫자 칸: 쉼표 자동 · 오른쪽 안에 단위
const NumberBox = ({ value, onChange, unit = '원', ...rest }) => <div className={px.unitBox}>
  <input className={`${pc.input} ${pc.num}`} inputMode="numeric" value={value === '' ? '' : num(value)}
    onChange={(event) => onChange(digits(event.currentTarget.value))} {...rest} /><span>{unit}</span></div>;

function RateHistory({ items }) {
  if (!items?.length) return null;
  return <Card title="변경 이력" sub={`최근 ${num(items.length)}건`}><ul className={px.history}>
    {items.map((item, index) => <li key={`${item.at}-${index}`}><b>{item.at}</b> {item.who} · {item.changes.filter((c) => RATE_LABELS[c.key])
      .map((c) => `${RATE_LABELS[c.key]} ${rateText(c.key, c.old)} → ${rateText(c.key, c.new)}`).join(', ')}</li>)}
  </ul></Card>;
}

// 충전 요청: [입금 확인] 한 번으로 요청한 금액 그대로 충전 · [반려]는 사유만
function ApproveModal({ company, request, onClose, onSaved }) {
  const [busy, setBusy] = useState(false);
  const requestKey = useRef(newRequestKey());   // 응답이 끊겨 다시 눌러도 한 번만 충전된다
  const save = async () => {
    setBusy(true);
    try {
      await axios.post(`${API}/entries`, { companyid: company.companyid, entrytype: 'CHARGE', qty: request.qty, ledgerdate: kstToday(),
        depositor: request.depositor, memo: '', requestid: request.requestid, request_key: requestKey.current }, authConfig());
      done('충전 완료', `${company.companyname} 잔액이 ${num(company.balance + request.qty)}원으로 바뀌었습니다.`);
      onSaved();
    } catch (error) { fail('충전 실패', error, '충전하지 못했습니다.'); } finally { setBusy(false); }
  };
  return <ConfirmActionModal opened onClose={onClose} busy={busy} icon={<IconCoin size={24} stroke={1.8} />} title="입금을 확인했나요?" target={company.companyname}
    message="통장에 아래 금액이 들어왔으면 충전해 주세요."
    actions={[{ label: '취소', kind: 'cancel', onClick: onClose }, { label: '충전', kind: 'confirm', onClick: save, loading: busy, autoFocus: true }]}>
    <ConfirmSummary rows={[['입금액 (부가세 포함)', `${num(request.supplyamt + request.vat)}원`], ['입금자', request.depositor],
      ['충전금 잔액', `${num(company.balance)}원 → ${num(company.balance + request.qty)}원`]]} />
  </ConfirmActionModal>;
}

function RejectModal({ company, request, onClose, onSaved }) {
  const [memo, setMemo] = useState('');
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      await axios.post(`${API}/requests/${request.requestid}/reject`, { memo }, authConfig());
      done('요청 반려', '충전 요청을 반려했습니다.');
      onSaved();
    } catch (error) { fail('반려 실패', error, '충전 요청을 반려하지 못했습니다.'); } finally { setBusy(false); }
  };
  return <ConfirmActionModal opened onClose={onClose} busy={busy} icon={<IconX size={24} stroke={1.8} />} title="충전 요청을 반려할까요?" target={company.companyname}
    message={<>충전 {requestText(request)} · 입금액 {num(request.supplyamt + request.vat)}원<br />반려 사유는 고객사에 보입니다.</>}
    actions={[{ label: '취소', kind: 'cancel', onClick: onClose }, { label: '반려', kind: 'confirm', onClick: save, loading: busy, disabled: !memo.trim() }]}>
    <input className={pc.input} placeholder="반려 사유 (예: 입금이 확인되지 않음)" aria-label="반려 사유" value={memo} maxLength={200} data-autofocus
      onChange={(e) => setMemo(e.currentTarget.value)} onKeyDown={(e) => { if (e.key === 'Enter' && memo.trim() && !busy) void save(); }} />
  </ConfirmActionModal>;
}

// 충전 요청 (모든 고객사 · 오래된 것부터). 요청마다 고객사 이름 · 지금 잔액이 같이 온다
function RequestSection({ requests, onApprove, onReject }) {
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(PAGE_SIZES[0]);
  if (!requests.length) return null;
  const last = Math.max(1, Math.ceil(requests.length / size));
  const rows = requests.slice((Math.min(page, last) - 1) * size, Math.min(page, last) * size);
  return <Section title="충전 요청" sub={`${num(requests.length)}건 · 통장에서 입금을 확인한 뒤 [입금 확인]을 눌러 주세요`}>
    <div className={px.scroll}><GridTable columns={REQUEST_COLUMNS} className={px.reqTable}>
      <tbody>{rows.map((request) => <tr key={request.requestid}>
        <td>{request.at}</td><td title={request.companyname}><b>{request.companyname}</b></td><td className={classes.num}>{num(request.qty)}</td>
        <td className={`${classes.num} ${px.money2}`}>{num(request.supplyamt + request.vat)}</td><td title={request.depositor}>{request.depositor}</td>
        <td><div className={px.rowBtns}>
          <button type="button" className={`${pc.btn} ${px.small} ${pc.btnRed}`} onClick={() => onApprove(request)}>입금 확인</button>
          <button type="button" className={`${pc.btn} ${px.small} ${pc.btnGray}`} onClick={() => onReject(request)}>반려</button>
        </div></td>
      </tr>)}</tbody>
    </GridTable></div>
    <Pager page={Math.min(page, last)} total={requests.length} size={size} onChange={setPage} onSize={(n) => { setSize(n); setPage(1); }} />
  </Section>;
}

// 입금 충전(요청 없이 받은 입금) · 환불. 두 종류의 칸 수를 같게 두어 바꿔도 창 높이가 그대로
function EntryModal({ company, onClose, onSaved }) {
  const [type, setType] = useState('CHARGE');
  const [amount, setAmount] = useState('');
  const [day, setDay] = useState(kstToday);
  const [depositor, setDepositor] = useState('');
  const [memo, setMemo] = useState('');
  const [busy, setBusy] = useState(false);
  const requestKey = useRef(newRequestKey());   // 응답이 끊겨 다시 눌러도 한 번만 처리된다

  const charge = type === 'CHARGE';
  const value = Number(amount) || 0;
  const after = company.balance + (charge ? value : -value);
  const tooMuch = !charge && value > Math.max(0, company.balance);
  const save = async () => {
    setBusy(true);
    try {
      await axios.post(`${API}/entries`, { companyid: company.companyid, entrytype: type, qty: value, ledgerdate: day,
        depositor: charge ? depositor : '', memo, requestid: null, request_key: requestKey.current }, authConfig());
      done(charge ? '충전 완료' : '환불 완료', `${company.companyname} 잔액이 ${num(after)}원으로 바뀌었습니다.`);
      onSaved();
    } catch (error) { fail('처리 실패', error, '요청을 처리하지 못했습니다.'); } finally { setBusy(false); }
  };
  const note = tooMuch ? '남은 잔액보다 많이 환불할 수 없습니다.'
    : charge && !company.prepaid ? '지금은 후불 고객사입니다. 충전하면 충전식으로 바뀝니다.'
      : charge && company.requests.length ? '이 고객사의 충전 요청은 위 [충전 요청]에서 [입금 확인]으로 처리해 주세요.' : '';
  return <FormModal opened onClose={onClose} busy={busy} icon={<IconWallet size={24} stroke={1.8} />} tone="navy" title={charge ? '입금 충전' : '환불'}
    target={company.companyname} submit={charge ? '충전' : '환불'} onSubmit={save} disabled={!value || !day || tooMuch || (!charge && !memo.trim())}>
    <Segment tabs={ENTRY_TABS} value={type} label="처리 종류" onChange={(next) => { setType(next); setAmount(''); setMemo(''); }} />
    <div className={px.grid}>
      <Field label={charge ? '충전 금액' : '환불 금액'} hint="부가세 별도"><NumberBox value={amount} onChange={setAmount} aria-label="금액" data-autofocus /></Field>
      <Field label={charge ? '입금일' : '처리일'}><input type="date" className={pc.input} value={day} max={kstToday()} onChange={(e) => setDay(e.currentTarget.value)} /></Field>
      {charge && <Field label="입금자명"><input className={pc.input} value={depositor} maxLength={50} onChange={(e) => setDepositor(e.currentTarget.value)} /></Field>}
      <div className={charge ? '' : px.wide}><Field label={charge ? '메모' : '환불 사유'} hint="고객사에 보입니다">
        <input className={pc.input} aria-label={charge ? '메모' : '환불 사유'} value={memo} maxLength={200} onChange={(e) => setMemo(e.currentTarget.value)} /></Field></div>
    </div>
    <dl className={ca.summary}>
      <div><dt>{charge ? '통장에 들어온 금액' : '돌려줄 금액'} <small className={px.muted}>부가세 포함</small></dt><dd className={px.big}>{num(withVat(value))}원</dd></div>
      <div><dt>충전금 잔액</dt><dd>{num(company.balance)}원 <span className={px.muted}>→</span> {num(after)}원</dd></div>
    </dl>
    <p className={note ? `${px.hint} ${px.hintBad}` : px.hint}>{note || (charge ? '충전하면 고객사 충전금내역에 바로 보입니다.' : '환불 금액은 통장으로 직접 보내 주세요.')}</p>
  </FormModal>;
}

function CancelModal({ row, company, onClose, onSaved }) {
  const [memo, setMemo] = useState('');
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      await axios.post(`${API}/entries/${row.ledgerid}/cancel`, { memo }, authConfig());
      done('충전 취소', '충전을 취소하고 잔액을 되돌렸습니다.');
      onSaved();
    } catch (error) { fail('충전 취소 실패', error, '충전을 취소하지 못했습니다.'); } finally { setBusy(false); }
  };
  return <ConfirmActionModal opened onClose={onClose} busy={busy} icon={<IconArrowBackUp size={24} stroke={1.8} />} title="충전을 취소할까요?" target={company.companyname}
    message="지우지 않고 반대 기록을 남깁니다. 취소 사유는 고객사에 보입니다."
    actions={[{ label: '닫기', kind: 'cancel', onClick: onClose }, { label: '충전 취소', kind: 'confirm', onClick: save, loading: busy, disabled: !memo.trim() }]}>
    <ConfirmSummary rows={[['충전', `${row.at} · ${num(row.qty)}원`], ['충전금 잔액', `${num(company.balance)}원 → ${num(company.balance - row.qty)}원`]]} />
    {company.balance < row.qty && <ConfirmNotice title="잔액이 마이너스가 됩니다">이미 사용한 만큼 잔액이 모자랍니다.</ConfirmNotice>}
    <input className={pc.input} placeholder="취소 사유 (예: 입금 착오)" aria-label="취소 사유" value={memo} maxLength={200} data-autofocus onChange={(e) => setMemo(e.currentTarget.value)} />
  </ConfirmActionModal>;
}

// company 가 없으면 기본 요금, 있으면 그 고객사 요금 (비우면 기본값)
function RateModal({ company, onClose, onSaved }) {
  const [data, setData] = useState(null);
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const companyid = company?.companyid;
  useEffect(() => {
    let alive = true;
    axios.get(`${API}/rates`, { ...authConfig(), params: companyid ? { companyid } : {} }).then((response) => {
      if (!alive) return;
      const source = companyid ? response.data.value : response.data.default;
      setData(response.data);
      setForm(Object.fromEntries(Object.entries(source).map(([key, value]) => [key, value ?? (key === 'prepaid' ? false : '')])));
    }).catch((error) => { if (alive) { fail('요금 조회 실패', error, '요금 설정을 불러오지 못했습니다.'); onClose(); } });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyid]);
  if (!form) return null;

  const set = (key, value) => setForm((cur) => ({ ...cur, [key]: value }));
  const setAmount = (index, value) => set('charge_amounts', form.charge_amounts.map((v, i) => (i === index ? value : v)));
  const keys = companyid ? ['issue_fee', 'amend_fee', 'overdraft'] : ['issue_fee', 'amend_fee', 'overdraft', 'low_balance', 'ai_markup_pct', 'usd_krw'];
  const blank = !companyid && (keys.some((key) => form[key] === '') || form.charge_amounts.some((v) => !Number(v)));
  const under = ['issue_fee', 'amend_fee'].filter((key) => form[key] !== '' && Number(form[key]) < BOLTA_COST);
  const box = (key, label, unit = '원', help = '') => <Field key={key} label={label} help={help}>
    <NumberBox value={form[key]} unit={unit} onChange={(value) => set(key, value)} placeholder={companyid ? `기본 ${num(data.default[key])}` : ''} /></Field>;
  const save = async () => {
    setConfirm(false);
    setBusy(true);
    const body = Object.fromEntries(keys.map((key) => [key, form[key] === '' ? null : Number(form[key])]));
    try {
      if (companyid) await axios.put(`${API}/rates/${encodeURIComponent(companyid)}`, { ...body, prepaid: form.prepaid }, authConfig());
      else await axios.put(`${API}/rates`, { ...body, bank_info: form.bank_info, charge_amounts: form.charge_amounts.map(Number) }, authConfig());
      done('요금 저장', '저장한 요금은 지금부터 적용됩니다.');
      onSaved();
    } catch (error) { fail('요금 저장 실패', error, '요금을 저장하지 못했습니다.'); } finally { setBusy(false); }
  };
  const sampleCost = 0.01 * Number(form.usd_krw || 0);   // 예시: 원가 1센트
  const sample = Math.ceil(sampleCost * Number(form.ai_markup_pct || 0) / 100);
  return <>
    <FormModal opened onClose={onClose} busy={busy} icon={<IconSettings size={24} stroke={1.8} />} tone="navy" title={company ? '고객사 요금' : '기본 요금 설정'}
      target={company?.companyname} width={company ? 460 : 560} submit="저장" disabled={blank} onSubmit={() => (under.length ? setConfirm(true) : save())}>
      {company && <label className={`${px.card} ${px.switchRow}`}>
        <span><b>충전식</b><small>충전금에서 차감 · 끄면 후불(월말 청구)</small></span>
        <input type="checkbox" className={px.switch} checked={form.prepaid} onChange={(e) => set('prepaid', e.currentTarget.checked)} /></label>}
      <Card title="세금계산서 이용료" sub={`1건당 · 부가세 별도${company ? ' · 비우면 기본값' : ''}`}>
        <div className={px.grid}>{box('issue_fee', '정발행')}{box('amend_fee', '수정발행')}</div>
      </Card>
      <Card title="잔액 관리">
        <div className={px.grid}>
          {box('overdraft', '부족 허용', '원', '잔액이 모자라도 이 금액까지 발행')}
          {company ? <div /> : box('low_balance', '부족 알림 기준', '원', '잔액이 이 금액보다 적으면 알림')}
        </div>
      </Card>
      {!company && <>
        <Card title="AI 이용료" sub="고객사에는 차감 금액만 보입니다">
          <div className={px.grid}>
            <Field label="원가 배수">
              <select className={pc.input} value={form.ai_markup_pct} onChange={(e) => set('ai_markup_pct', Number(e.currentTarget.value))}>
                {[...new Set([...MARKUPS, Number(form.ai_markup_pct)])].sort((a, b) => a - b).map((v) => <option key={v} value={v}>{v / 100}배</option>)}
              </select></Field>
            {box('usd_krw', '환율', '원/$')}
          </div>
          <div className={px.example}>예) 원가 $0.01 = {num(sampleCost)}원 × {Number(form.ai_markup_pct || 0) / 100}배 → <b>{num(sample)}원 차감</b></div>
        </Card>
        <Card title="고객사 충전 금액" sub="고객사 충전 창에 보이는 금액 · 부가세 별도">
          <div className={px.grid3}>{form.charge_amounts.map((value, index) => <Field key={index} label={`${index + 1}번`}><NumberBox value={value} onChange={(v) => setAmount(index, v)} /></Field>)}</div>
          <Field label="입금 계좌"><input className={pc.input} value={form.bank_info} maxLength={200} placeholder="예: ○○은행 000-000-000 (주)모스코" onChange={(e) => set('bank_info', e.currentTarget.value)} /></Field>
        </Card>
      </>}
      <RateHistory items={data.history} />
    </FormModal>
    <ConfirmActionModal opened={confirm} onClose={() => setConfirm(false)} title="원가보다 낮은 단가입니다" tone="orange" icon={<IconAlertTriangle size={24} stroke={1.8} />}
      message={<>볼타 원가는 1건당 {BOLTA_COST}원입니다.<br />{under.map((key) => `${RATE_LABELS[key]} ${num(form[key])}원`).join(', ')}으로 저장할까요?</>}
      actions={[{ label: '취소', kind: 'cancel', onClick: () => setConfirm(false) }, { label: '저장', kind: 'confirm', onClick: save }]} />
  </>;
}

export default function PrepaidBalance() {
  const [inputs, setInputs] = useState(() => ({ date_from: monthStart(), date_to: kstToday() }));
  const [range, setRange] = useState(inputs);
  const [data, setData] = useState(null);
  const [keyword, setKeyword] = useState('');
  // 서버에 보낸 검색 조건. 헤더 종 '충전 필요' 알림으로 열면 '충전 필요' 보기로 시작한다
  const takeFilter = () => { try { const v = sessionStorage.getItem('prepaid:filter'); sessionStorage.removeItem('prepaid:filter'); return v || ''; } catch { return ''; } };
  const [query, setQuery] = useState(() => ({ q: '', status: takeFilter(), page: 1, size: PAGE_SIZES[0] }));
  const [picked, setPicked] = useState(null);                          // 아래 내역에 보이는 고객사 (다른 쪽으로 넘어가도 유지)
  const [modal, setModal] = useState(null);   // { type: 'approve' | 'reject' | 'entry' | 'cancel' | 'rate' | 'default', company, request, row }
  const [version, setVersion] = useState(0);
  const [loading, setLoading] = useState(false);

  const seq = useRef(0);
  const load = useCallback(async () => {
    const my = ++seq.current;
    setLoading(true);
    try {
      const response = await axios.get(API, { ...authConfig(), params: query });
      if (my !== seq.current) return;
      setData(response.data);
      setPicked((current) => response.data.items.find((i) => i.companyid === current?.companyid) || current || response.data.items[0] || null);
      setVersion((v) => v + 1);
    } catch (error) {
      if (my === seq.current) fail('충전금 조회 실패', error, '충전금을 불러오지 못했습니다.');
    } finally { if (my === seq.current) setLoading(false); }
  }, [query]);
  // 고객사 검색은 입력을 멈추면 (0.3초) 서버에서 찾는다
  useEffect(() => {
    const timer = setTimeout(() => setQuery((cur) => (cur.q === keyword.trim() ? cur : { ...cur, q: keyword.trim(), page: 1 })), 300);
    return () => clearTimeout(timer);
  }, [keyword]);
  useEffect(() => { void load(); }, [load]);
  usePageReactivated(() => { void load(); });
  // 화면이 이미 열려 있을 때 종 알림을 누르면 보기를 '충전 필요'로 바꾼다
  useEffect(() => {
    const onFilter = () => { const status = takeFilter(); if (status) { setKeyword(''); setQuery((cur) => ({ ...cur, q: '', status, page: 1 })); } };
    window.addEventListener('prepaid-filter', onFilter);
    return () => window.removeEventListener('prepaid-filter', onFilter);
  }, []);
  const search = useCallback(() => { if (periodOk(inputs)) { setRange(inputs); void load(); } }, [inputs, load]);
  useErpPageRibbon({ onSearch: search, useSaveColor: false });

  const items = data?.items || [];
  const company = picked;
  const s = data?.summary;
  const close = () => setModal(null);
  const saved = () => { setModal(null); void load(); window.dispatchEvent(new Event('prepaid-changed')); };   // 헤더 종 알림도 바로 다시
  const open = (type, target, extra = {}) => { setPicked(target); setModal({ type, company: target, ...extra }); };
  // 충전 요청은 목록 쪽과 상관없이 처리한다 (요청에 고객사 이름 · 잔액이 같이 옴)
  const openRequest = (type, request) => setModal({ type, request, company: { companyid: request.companyid, companyname: request.companyname, balance: request.balance } });

  return <Box className={`${simpleTheme.simple} ${sharedClasses.pageShell} ${searchClasses.page} ${classes.page}`}>
    <DashboardHeader parent="어드민" title="충전금관리">
      <PeriodFilter value={inputs} onChange={setInputs} onSearch={search} loading={loading} />
    </DashboardHeader>
    <div className={classes.scroll}>
      {s && <div className={px.kpiRow}><KpiGrid count={4}>
        <KpiCard palette={KPI_PALETTE.orange} icon={IconInbox} label="충전 요청 대기" value={num(s.requests)} unit="건" />
        <KpiCard palette={KPI_PALETTE.blue} icon={IconWallet} label="충전금 잔액 합계" value={num(s.balance)} />
        <KpiCard palette={KPI_PALETTE.amber} icon={IconCoin} label={`${Number(s.month.slice(5))}월 입금`} value={num(s.paid)} />
        <KpiCard palette={KPI_PALETTE.slate} icon={IconAlertTriangle} label="충전 필요" value={num(s.low)} unit="곳" />
      </KpiGrid></div>}
      {data && <RequestSection requests={data.requests} onApprove={(request) => openRequest('approve', request)} onReject={(request) => openRequest('reject', request)} />}
      <Section title="고객사별 충전금" sub={data ? `${num(data.total)}곳 · 원` : ''} tools={<>
        <input className={`${pc.input} ${px.filter}`} placeholder="고객사 검색" aria-label="고객사 검색" value={keyword} onChange={(e) => setKeyword(e.currentTarget.value)} />
        <select className={`${pc.input} ${px.filter}`} aria-label="보기" value={query.status} onChange={(e) => { const status = e.currentTarget.value; setQuery((cur) => ({ ...cur, status, page: 1 })); }}>
          {FILTERS.map(([v, text]) => <option key={v} value={v}>{text}</option>)}</select>
        <button type="button" className={`${pc.btn} ${pc.btnNavy}`} onClick={() => setModal({ type: 'default' })}>기본 요금 설정</button>
      </>}>
        <div className={px.scroll}>
          <GridTable columns={COMPANY_COLUMNS} className={px.companies}>
            <tbody>{items.map((i) => <tr key={i.companyid} className={i.companyid === company?.companyid ? px.on : ''} onClick={() => setPicked(i)}>
              <td title={`${i.companyname} (${i.companyid})`}><b>{i.companyname}</b></td>
              <td className={i.prepaid ? '' : px.muted}>{i.prepaid ? '충전식' : '후불'}</td>
              <td className={classes.num}>{num(i.issue_fee)} / {num(i.amend_fee)}</td>
              <td className={classes.num}>{!i.prepaid ? <span className={px.muted}>-</span>
                : <>{i.low && <span className={`${px.chip} ${px.bad} ${px.needTag}`}>충전 필요</span>}<span className={i.low ? classes.down : ''}>{num(i.balance)}</span></>}</td>
              <td className={classes.num}>{!i.prepaid ? '-' : issuable(i.balance, i.issue_fee) === null ? '제한 없음' : num(issuable(i.balance, i.issue_fee))}</td>
              <td className={classes.num}>{i.tax_month ? num(i.tax_month) : '-'}</td>
              <td className={classes.num}>{i.ai_month ? num(i.ai_month) : '-'}</td>
              <td>{i.last_charge || '-'}</td>
              <td><button type="button" className={px.rowBtn} onClick={(e) => { e.stopPropagation(); open('entry', i); }}>충전 · 환불</button></td>
            </tr>)}
            {data && !items.length && <tr><td colSpan={COMPANY_COLUMNS.length} className={classes.noRows}>조건에 맞는 고객사가 없습니다.</td></tr>}</tbody>
          </GridTable>
        </div>
        <Pager page={query.page} total={data?.total || 0} size={query.size} onChange={(page) => setQuery((cur) => ({ ...cur, page }))}
          onSize={(size) => setQuery((cur) => ({ ...cur, size, page: 1 }))} />
      </Section>
      {company && <LedgerSection title={`${company.companyname} 충전 · 사용 내역`} url={`${API}/history`} params={{ companyid: company.companyid }} range={range} version={version} admin
        onCancel={(row) => setModal({ type: 'cancel', company, row })}
        tools={<button type="button" className={px.rowBtn} onClick={() => open('rate', company)}>이 고객사 요금 설정</button>} />}
    </div>
    {modal?.type === 'approve' && <ApproveModal {...modal} onClose={close} onSaved={saved} />}
    {modal?.type === 'reject' && <RejectModal {...modal} onClose={close} onSaved={saved} />}
    {modal?.type === 'entry' && <EntryModal company={modal.company} onClose={close} onSaved={saved} />}
    {modal?.type === 'cancel' && <CancelModal {...modal} onClose={close} onSaved={saved} />}
    {(modal?.type === 'rate' || modal?.type === 'default') && <RateModal company={modal.company} onClose={close} onSaved={saved} />}
  </Box>;
}
