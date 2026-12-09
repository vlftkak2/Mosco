// 충전금관리 (어드민 › 서비스관리 · 모스코 전용 PREPAID_BALANCE)
//  위: 요약 카드 / 가운데: 고객사별 잔액 (줄을 누르면 아래 내역) / 아래: 고른 고객사의 충전 · 차감 내역
//  창: 충전 등록(입금 확인 · 무상 지급 · 환불) · 충전 취소 · 기본 요금 설정 · 고객사별 요금
// 서버: backend/services/masterdata/Prepaid.py — 잔액은 장부 합계, 잘못 넣은 충전은 지우지 않고 반대 기록으로 되돌린다
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Box } from '@mantine/core';
import { IconAlertTriangle, IconCoin, IconInbox, IconWallet } from '@tabler/icons-react';
import { DashboardHeader, KPI_PALETTE, KpiCard, KpiGrid, PeriodFilter } from '../../components/common/DashboardKit';
import ConfirmActionModal from '../../components/common/ConfirmActionModal';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import usePageReactivated from '../../components/common/usePageReactivated';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import searchClasses from '../../styles/pages/InboundSearch.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/LicenseRevenue.module.css';
import pc from '../../styles/pages/Payroll.module.css';
import px from '../../styles/pages/Prepaid.module.css';
import { newRequestKey } from '../../utils/requestKey';
import { Field, FormModal, LedgerSection, Section, Tabs } from './PrepaidParts';
import { KIND_TABS, authConfig, digits, done, fail, issuable, kstToday, monthStart, num, periodOk, requestText, withVat } from './prepaidCommon';

const API = '/api/prepaid-admin';
const BOLTA_COST = 90;   // 볼타 건당 원가 (부가세 별도) — 이보다 낮게 저장하면 한 번 더 묻는다
const STATUS = ['정상', '부족', '소진', '후불'];
const STATUS_CHIP = { 정상: px.ok, 부족: px.warn, 소진: px.bad };
const ENTRY_TABS = [['CHARGE', '입금 충전'], ['GIFT', '무상 지급'], ['PAYBACK', '환불']];
const RATE_LABELS = {
  prepaid: '충전식', issue_fee: '정발행 단가', amend_fee: '수정발행 단가', ai_free: 'AI 월 기본 제공', overdraft: '부족 허용 금액', low_balance: '부족 표시 기준',
  ai_order_cost: '주문서인식 차감', ai_chat_cost: '업무비서 차감', charge_amounts: '충전 금액', ai_packs: 'AI 묶음', bank_info: '입금 계좌',
};
const rateText = (key, value) => {
  if (key === 'prepaid') return value ? '사용' : '후불';
  if (value === null || value === undefined) return '기본값';
  if (key === 'charge_amounts') return value.map(num).join(' · ');
  if (key === 'ai_packs') return value.map((p) => `${num(p.count)}회 ${num(p.price)}원`).join(' · ');
  return typeof value === 'number' ? num(value) : value || '없음';
};
const NumberBox = ({ value, onChange, ...rest }) => <input className={`${pc.input} ${pc.num}`} inputMode="numeric" value={value === '' ? '' : num(value)}
  onChange={(event) => onChange(digits(event.currentTarget.value))} {...rest} />;

function RateHistory({ items }) {
  if (!items?.length) return null;
  return <><div className={px.group}>변경 이력</div><ul className={px.history}>
    {items.map((item, index) => <li key={`${item.at}-${index}`}><b>{item.at}</b> {item.who} · {item.changes.map((c) => `${RATE_LABELS[c.key]} ${rateText(c.key, c.old)} → ${rateText(c.key, c.new)}`).join(', ')}</li>)}
  </ul></>;
}

// 입금 충전 · 무상 지급 · 환불
function EntryModal({ company, packs, onClose, onSaved }) {
  const first = company.requests[0];
  const [type, setType] = useState('CHARGE');
  const [kind, setKind] = useState(first?.kind || 'TAX');
  const request = type === 'CHARGE' ? company.requests.find((r) => r.kind === kind) : null;
  const [qty, setQty] = useState(first ? String(first.qty) : '');
  const [refund, setRefund] = useState('');
  const [day, setDay] = useState(kstToday);
  const [depositor, setDepositor] = useState(first?.depositor || '');
  const [memo, setMemo] = useState('');
  const [busy, setBusy] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const requestKey = useRef(newRequestKey());   // 응답이 끊겨 다시 눌러도 한 번만 충전된다

  const change = (nextType, nextKind) => {
    const found = nextType === 'CHARGE' ? company.requests.find((r) => r.kind === nextKind) : null;
    setType(nextType);
    setKind(nextKind);
    setQty(found ? String(found.qty) : '');
    setDepositor(found?.depositor || '');
  };
  const amount = Number(qty) || 0;
  const pack = packs.find((p) => p.count === amount);
  const packList = request?.kind === 'AI' && !packs.some((p) => p.count === request.qty) ? [...packs, { count: request.qty, price: request.supplyamt }] : packs;
  const supply = type === 'GIFT' ? 0 : kind === 'TAX' ? amount : type === 'PAYBACK' ? Number(refund) || 0 : request?.qty === amount ? request.supplyamt : pack?.price || 0;
  const before = kind === 'TAX' ? company.balance : company.ai_balance;
  const after = before + (type === 'PAYBACK' ? -amount : amount);
  const unit = kind === 'TAX' ? '원' : '회';
  const tooMuch = type === 'PAYBACK' && amount > Math.max(0, before);

  const run = async (url, body, title, message) => {
    setBusy(true);
    try {
      await axios.post(url, body, authConfig());
      done(title, message);
      onSaved();
    } catch (error) {
      fail('처리 실패', error, '요청을 처리하지 못했습니다.');
    } finally { setBusy(false); }
  };
  const save = () => run(`${API}/entries`, {
    companyid: company.companyid, kind, entrytype: type, qty: amount, supplyamt: type === 'PAYBACK' && kind === 'AI' ? supply : 0,
    ledgerdate: day, depositor: type === 'CHARGE' ? depositor : '', memo, requestid: request?.requestid ?? null, request_key: requestKey.current,
  }, type === 'PAYBACK' ? '환불 완료' : '충전 완료', `${company.companyname} 잔액이 ${num(after)}${unit}으로 바뀌었습니다.`);
  const reject = () => run(`${API}/requests/${request.requestid}/reject`, { memo }, '요청 반려', '충전 요청을 반려했습니다.');

  return <FormModal opened onClose={onClose} busy={busy} title={`${company.companyname} 충전 등록`} onSubmit={rejecting ? reject : save}
    submit={rejecting ? '반려' : type === 'PAYBACK' ? '환불' : type === 'GIFT' ? '지급' : '충전'}
    disabled={rejecting ? !memo.trim() : !amount || !day || tooMuch || (type !== 'CHARGE' && !memo.trim())}
    danger={request && <button type="button" className={pc.linkBtn} onClick={() => setRejecting((on) => !on)}>{rejecting ? '충전으로 돌아가기' : '요청 반려'}</button>}>
    {request && <div className={px.box}>충전 요청 <b>{requestText(request)}</b> · 입금액 <b>{num(request.supplyamt + request.vat)}원</b><br />{request.at} · 입금자 {request.depositor}</div>}
    {rejecting ? <Field label="반려 사유" hint="고객사에 보입니다"><input className={pc.input} value={memo} maxLength={200} onChange={(e) => setMemo(e.currentTarget.value)} data-autofocus /></Field> : <>
      {!company.prepaid && type !== 'PAYBACK' && <p className={px.caution}>지금은 후불 고객사입니다. 저장하면 충전식으로 바뀌고, 이후 발행분부터 충전금에서 차감됩니다.</p>}
      <div className={px.actions}><Tabs tabs={ENTRY_TABS} value={type} onChange={(v) => change(v, kind)} label="처리 종류" /><span className={px.grow} />
        <Tabs tabs={KIND_TABS} value={kind} onChange={(v) => change(type, v)} label="충전 종류" /></div>
      <div className={px.grid}>
        {kind === 'AI' && type === 'CHARGE'
          ? <Field label="묶음"><select className={pc.input} value={qty} onChange={(e) => setQty(e.currentTarget.value)}><option value="">선택</option>
            {packList.map((p) => <option key={p.count} value={p.count}>{num(p.count)}회</option>)}</select></Field>
          : <Field label={kind === 'TAX' ? '금액' : '횟수'} hint={kind === 'TAX' && type !== 'GIFT' ? '부가세 별도' : ''}><NumberBox value={qty} onChange={setQty} aria-label={kind === 'TAX' ? '금액' : '횟수'} /></Field>}
        <Field label={type === 'CHARGE' ? '입금일' : '처리일'}><input type="date" className={pc.input} value={day} max={kstToday()} onChange={(e) => setDay(e.currentTarget.value)} /></Field>
        {type === 'PAYBACK' && kind === 'AI' && <Field label="환불 금액" hint="부가세 별도"><NumberBox value={refund} onChange={setRefund} /></Field>}
        {type === 'CHARGE' && <Field label="입금자명"><input className={pc.input} value={depositor} maxLength={50} onChange={(e) => setDepositor(e.currentTarget.value)} /></Field>}
        <div className={type === 'CHARGE' ? '' : px.wide}><Field label={type === 'CHARGE' ? '메모' : '사유'} hint="고객사에 보입니다"><input className={pc.input} value={memo} maxLength={200} onChange={(e) => setMemo(e.currentTarget.value)} /></Field></div>
      </div>
      {type !== 'GIFT' && <div className={px.pay}><span>{type === 'PAYBACK' ? '돌려줄 금액' : '통장에서 확인할 입금액'} (부가세 포함)</span><b>{num(withVat(supply))}원</b></div>}
      <div className={px.box}>잔액 {num(before)}{unit} → <b>{num(after)}{unit}</b></div>
      {tooMuch && <p className={px.caution}>남은 잔액보다 많이 환불할 수 없습니다.</p>}
    </>}
  </FormModal>;
}

function CancelModal({ row, kind, company, onClose, onSaved }) {
  const [memo, setMemo] = useState('');
  const [busy, setBusy] = useState(false);
  const balance = kind === 'TAX' ? company.balance : company.ai_balance;
  const unit = kind === 'TAX' ? '원' : '회';
  const save = async () => {
    setBusy(true);
    try {
      await axios.post(`${API}/entries/${row.ledgerid}/cancel`, { memo }, authConfig());
      done('충전 취소', '충전을 취소하고 잔액을 되돌렸습니다.');
      onSaved();
    } catch (error) { fail('충전 취소 실패', error, '충전을 취소하지 못했습니다.'); } finally { setBusy(false); }
  };
  return <FormModal opened onClose={onClose} busy={busy} title={`${company.companyname} 충전 취소`} submit="충전 취소" onSubmit={save} disabled={!memo.trim()} width={420}>
    <div className={px.box}>{row.at} 충전 <b>{num(row.qty)}{unit}</b><br />잔액 {num(balance)}{unit} → <b>{num(balance - row.qty)}{unit}</b></div>
    {balance < row.qty && <p className={px.caution}>이미 사용한 만큼 잔액이 마이너스가 됩니다.</p>}
    <Field label="취소 사유" hint="고객사에 보입니다"><input className={pc.input} value={memo} maxLength={200} onChange={(e) => setMemo(e.currentTarget.value)} data-autofocus /></Field>
  </FormModal>;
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
  const setPack = (index, key, value) => set('ai_packs', form.ai_packs.map((p, i) => (i === index ? { ...p, [key]: value } : p)));
  const setAmount = (index, value) => set('charge_amounts', form.charge_amounts.map((v, i) => (i === index ? value : v)));
  const keys = companyid ? ['issue_fee', 'amend_fee', 'ai_free', 'overdraft'] : ['issue_fee', 'amend_fee', 'ai_free', 'overdraft', 'low_balance', 'ai_order_cost', 'ai_chat_cost'];
  const blank = !companyid && (keys.some((key) => form[key] === '') || form.charge_amounts.some((v) => !Number(v)) || form.ai_packs.some((p) => !Number(p.count) || p.price === ''));
  const under = ['issue_fee', 'amend_fee'].filter((key) => form[key] !== '' && Number(form[key]) < BOLTA_COST);
  const box = (key, label, hint) => <Field key={key} label={label} hint={hint}>
    <NumberBox value={form[key]} onChange={(value) => set(key, value)} placeholder={companyid ? `기본값 ${num(data.default[key])}` : ''} /></Field>;
  const save = async () => {
    setConfirm(false);
    setBusy(true);
    const body = Object.fromEntries(keys.map((key) => [key, form[key] === '' ? null : Number(form[key])]));
    try {
      if (companyid) await axios.put(`${API}/rates/${encodeURIComponent(companyid)}`, { ...body, prepaid: form.prepaid }, authConfig());
      else await axios.put(`${API}/rates`, { ...body, bank_info: form.bank_info, charge_amounts: form.charge_amounts.map(Number),
        ai_packs: form.ai_packs.map((p) => ({ count: Number(p.count), price: Number(p.price) })) }, authConfig());
      done('요금 저장', '저장한 요금은 지금부터 발행하는 건에 적용됩니다.');
      onSaved();
    } catch (error) { fail('요금 저장 실패', error, '요금을 저장하지 못했습니다.'); } finally { setBusy(false); }
  };
  return <>
    <FormModal opened onClose={onClose} busy={busy} title={company ? `${company.companyname} 요금` : '기본 요금 설정'} width={560} submit="저장" disabled={blank}
      onSubmit={() => (under.length ? setConfirm(true) : save())}>
      {company && <label className={px.check}><input type="checkbox" checked={form.prepaid} onChange={(e) => set('prepaid', e.currentTarget.checked)} />충전식으로 이용 (끄면 후불 · 월말 청구)</label>}
      <div className={px.group}>세금계산서 <small className={px.muted}>원 · 부가세 별도{company ? ' · 비우면 기본값' : ''}</small></div>
      <div className={px.grid}>
        {box('issue_fee', '정발행 1건')}{box('amend_fee', '수정발행 1건')}
        {box('overdraft', '부족 허용 금액', '이 금액까지 마이너스 발행')}{!company && box('low_balance', '부족 표시 기준')}
      </div>
      <div className={px.group}>AI <small className={px.muted}>회</small></div>
      <div className={px.grid3}>{box('ai_free', '월 기본 제공')}{!company && box('ai_order_cost', '주문서인식 1건')}{!company && box('ai_chat_cost', '업무비서 질문 1번')}</div>
      {!company && <>
        <div className={px.group}>고객사 충전 화면 <small className={px.muted}>가격은 부가세 별도</small></div>
        <div className={px.grid3}>{form.charge_amounts.map((value, index) => <Field key={index} label={`충전 금액 ${index + 1}`}><NumberBox value={value} onChange={(v) => setAmount(index, v)} /></Field>)}</div>
        <div className={px.grid3}>{form.ai_packs.map((p, index) => <div key={index} className={px.form}>
          <Field label={`AI 묶음 ${index + 1} 횟수`}><NumberBox value={p.count} onChange={(v) => setPack(index, 'count', v)} /></Field>
          <Field label="가격(원)"><NumberBox value={p.price} onChange={(v) => setPack(index, 'price', v)} /></Field></div>)}</div>
        <Field label="입금 계좌" hint="예: ○○은행 000-000-000 (주)모스코"><input className={pc.input} value={form.bank_info} maxLength={200} onChange={(e) => set('bank_info', e.currentTarget.value)} /></Field>
      </>}
      <RateHistory items={data.history} />
    </FormModal>
    <ConfirmActionModal opened={confirm} onClose={() => setConfirm(false)} title="원가보다 낮은 단가입니다" tone="orange"
      message={<>볼타 원가는 1건당 {BOLTA_COST}원입니다.<br />{under.map((key) => `${RATE_LABELS[key]} ${num(form[key])}원`).join(', ')}으로 저장할까요?</>}
      actions={[{ label: '취소', kind: 'cancel', onClick: () => setConfirm(false) }, { label: '저장', kind: 'confirm', onClick: save }]} />
  </>;
}

export default function PrepaidBalance() {
  const [inputs, setInputs] = useState(() => ({ date_from: monthStart(), date_to: kstToday() }));
  const [range, setRange] = useState(inputs);
  const [data, setData] = useState(null);
  const [packs, setPacks] = useState([]);
  const [keyword, setKeyword] = useState('');
  const [status, setStatus] = useState('');
  const [picked, setPicked] = useState('');
  const [modal, setModal] = useState(null);   // { type: 'entry' | 'rate' | 'default' | 'cancel', company, row, kind }
  const [version, setVersion] = useState(0);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [list, rates] = await Promise.all([axios.get(API, authConfig()), axios.get(`${API}/rates`, authConfig())]);
      setData(list.data);
      setPacks(rates.data.default.ai_packs);
      setVersion((v) => v + 1);
    } catch (error) { fail('충전금 조회 실패', error, '충전금을 불러오지 못했습니다.'); } finally { setLoading(false); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  usePageReactivated(() => { void load(); });
  const search = useCallback(() => { if (periodOk(inputs)) { setRange(inputs); void load(); } }, [inputs, load]);
  useErpPageRibbon({ onSearch: search, useSaveColor: false });

  const items = useMemo(() => {
    const text = keyword.trim().toLowerCase();
    return (data?.items || []).filter((i) => (!text || `${i.companyname} ${i.companyid}`.toLowerCase().includes(text))
      && (!status || (status === '요청' ? i.requests.length : i.status === status)))
      .sort((a, b) => b.requests.length - a.requests.length);   // 충전 요청이 있는 고객사 먼저
  }, [data, keyword, status]);
  const company = items.find((i) => i.companyid === picked) || items[0];
  const s = data?.summary;
  const close = () => setModal(null);
  const saved = () => { setModal(null); void load(); };

  return <Box className={`${simpleTheme.simple} ${sharedClasses.pageShell} ${searchClasses.page} ${classes.page}`}>
    <DashboardHeader parent="어드민" title="충전금관리">
      <PeriodFilter value={inputs} onChange={setInputs} onSearch={search} loading={loading} />
    </DashboardHeader>
    <div className={classes.scroll}>
      {s && <KpiGrid count={4}>
        <KpiCard palette={KPI_PALETTE.orange} icon={IconInbox} label="충전 요청 대기" basis="입금 확인 후 충전" value={num(s.requests)} unit="건" />
        <KpiCard palette={KPI_PALETTE.blue} icon={IconWallet} label="계산서 충전금 잔액" basis={`충전식 ${num(s.prepaid)}곳 합계`} value={num(s.balance)} />
        <KpiCard palette={KPI_PALETTE.amber} icon={IconCoin} label={`${Number(s.month.slice(5))}월 충전 입금`} basis={`계산서 ${num(s.paid_tax)} + AI ${num(s.paid_ai)} · 부가세 별도`} value={num(s.paid_tax + s.paid_ai)} />
        <KpiCard palette={KPI_PALETTE.slate} icon={IconAlertTriangle} label="잔액 부족 · 소진" basis={`부족 ${num(s.low)}곳 · 소진 ${num(s.empty)}곳`} value={num(s.low + s.empty)} unit="곳" />
      </KpiGrid>}
      <Section title="고객사별 충전금" sub={data ? `${num(items.length)}곳` : ''} tools={<>
        <input className={`${pc.input} ${px.filter}`} placeholder="고객사 검색" aria-label="고객사 검색" value={keyword} onChange={(e) => setKeyword(e.currentTarget.value)} />
        <select className={`${pc.input} ${px.filter}`} aria-label="상태" value={status} onChange={(e) => setStatus(e.currentTarget.value)}>
          <option value="">전체 상태</option><option value="요청">충전 요청</option>{STATUS.map((v) => <option key={v} value={v}>{v}</option>)}</select>
        <button type="button" className={`${pc.btn} ${pc.btnNavy}`} onClick={() => setModal({ type: 'default' })}>기본 요금 설정</button>
      </>}>
        <div className={px.companies}>
          <table className={`${classes.table} ${px.table}`}>
            <thead><tr><th>고객사</th><th>상태</th><th className={classes.num}>정발행 / 수정발행(원)</th><th className={classes.num}>계산서 잔액(원)</th><th className={classes.num}>발행 가능(건)</th>
              <th className={classes.num}>AI 기본 남은(회)</th><th className={classes.num}>AI 충전 남은(회)</th><th>마지막 충전</th><th>충전 요청</th><th /></tr></thead>
            <tbody>{items.map((i) => <tr key={i.companyid} className={i === company ? px.on : ''} onClick={() => setPicked(i.companyid)}>
              <td title={i.companyid}><b>{i.companyname}</b></td>
              <td><span className={`${px.chip} ${STATUS_CHIP[i.status] || ''}`}>{i.status}</span></td>
              <td className={classes.num}>{num(i.issue_fee)} / {num(i.amend_fee)}</td>
              <td className={`${classes.num} ${i.balance < 0 ? classes.down : ''}`}>{i.prepaid ? num(i.balance) : '-'}</td>
              <td className={classes.num}>{!i.prepaid ? '-' : issuable(i.balance, i.issue_fee) === null ? '제한 없음' : num(issuable(i.balance, i.issue_fee))}</td>
              <td className={classes.num}>{i.prepaid ? num(i.ai_free_left) : '-'}</td>
              <td className={classes.num}>{i.prepaid ? num(i.ai_balance) : '-'}</td>
              <td>{i.last_charge || '-'}</td>
              <td>{i.requests.length ? i.requests.map(requestText).join(', ') : '-'}</td>
              <td><div className={px.rowBtns} onClick={(e) => e.stopPropagation()}>
                <button type="button" className={`${pc.btn} ${px.small} ${i.requests.length ? pc.btnRed : pc.btnNavy}`} onClick={() => { setPicked(i.companyid); setModal({ type: 'entry', company: i }); }}>충전</button>
                <button type="button" className={`${pc.btn} ${px.small} ${pc.btnGray}`} onClick={() => { setPicked(i.companyid); setModal({ type: 'rate', company: i }); }}>요금</button>
              </div></td>
            </tr>)}
            {data && !items.length && <tr><td colSpan={10} className={classes.noRows}>조건에 맞는 고객사가 없습니다.</td></tr>}</tbody>
          </table>
        </div>
      </Section>
      {company && <LedgerSection title={`${company.companyname} 충전 · 차감 내역`} url={`${API}/history`} params={{ companyid: company.companyid }} range={range} version={version} admin
        onCancel={(row, kind) => setModal({ type: 'cancel', company, row, kind })} />}
    </div>
    {modal?.type === 'entry' && <EntryModal company={modal.company} packs={packs} onClose={close} onSaved={saved} />}
    {modal?.type === 'cancel' && <CancelModal {...modal} onClose={close} onSaved={saved} />}
    {(modal?.type === 'rate' || modal?.type === 'default') && <RateModal company={modal.company} onClose={close} onSaved={saved} />}
  </Box>;
}
