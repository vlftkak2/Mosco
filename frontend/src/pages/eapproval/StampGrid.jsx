// 결재 흐름 (신청 → 1차 → 2차 …) : 제목 아래 한 줄, 결재자가 많으면 다음 줄로.
// 전자결재 문서 상세와 통제 승인요청 상세가 같이 쓴다 (같은 모양 · 같은 상태 이름).
import { useLayoutEffect, useRef } from 'react';
import ea from '../../styles/pages/EApproval.module.css';

const KST_FORMAT = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
const kst = (value) => {
  if (!value) return '';
  const p = Object.fromEntries(KST_FORMAT.formatToParts(new Date(value)).map((part) => [part.type, part.value]));
  return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`;
};
const STEP_TONE = { done: ea.flowDone, ok: ea.flowOk, now: ea.flowNow, wait: ea.flowWait, no: ea.flowNo, draft: ea.flowWait };
const shortTime = (value) => (value ? kst(value).slice(5, 16) : '');

// writerLabel: 첫 카드 이름 (전자결재 '신청', 통제 '요청')
export default function StampGrid({ writer = {}, steps = [], currentStep, status, submittedAt, writerLabel = '신청' }) {
  // 줄이 바뀐 첫 카드 앞의 화살표는 숨긴다
  const flowRef = useRef(null);
  useLayoutEffect(() => {
    const list = flowRef.current;
    if (!list) return undefined;
    const mark = () => {
      let top = null;
      for (const item of list.children) {
        item.dataset.rowStart = top !== null && item.offsetTop > top + 4 ? 'y' : '';
        top = item.offsetTop;
      }
    };
    mark();
    const observer = new ResizeObserver(mark);
    observer.observe(list);
    return () => observer.disconnect();
  }, [steps.length]);
  const cards = [{
    key: 'writer', role: writerLabel, name: writer.name, sub: [writer.team, writer.position].filter(Boolean).join(' · '),
    tone: status === 'DRAFT' ? 'draft' : 'done', label: status === 'DRAFT' ? '작성 중' : writerLabel, time: status === 'DRAFT' ? '' : shortTime(submittedAt),
  }, ...steps.map((s) => {
    const tone = s.status === 'APPROVED' ? 'ok' : s.status === 'REJECTED' ? 'no' : status === 'PENDING' && s.step === currentStep ? 'now' : 'wait';
    const canceled = s.comment?.startsWith('[승인 취소');   // 승인된 휴가를 휴가현황에서 취소한 기록
    return {
      key: s.step, role: canceled ? '취소' : `${s.step}차`, name: s.name, sub: [s.team, s.position].filter(Boolean).join(' · '), tone,
      // problem: 대기 단계 결재자가 사용중지 (결재 멈춤)
      label: s.problem ? `결재 멈춤 · ${s.problem}` : tone === 'wait' && status !== 'PENDING' ? '미결재' : { ok: '승인', no: canceled ? '승인 취소' : '반려', now: '결재 차례', wait: '대기' }[tone],
      time: tone === 'ok' || tone === 'no' ? shortTime(s.acted_at) : '',
      note: s.acted_name && s.acted_by !== s.approver ? `${s.acted_name} 처리` : '',
      comment: s.comment || '',
    };
  })];
  return <ol ref={flowRef} className={ea.flow} aria-label="결재선">
    {cards.map((c, index) => <li key={c.key} className={`${ea.flowStep} ${STEP_TONE[c.tone]}`}
      title={[c.role, c.name, c.sub, c.label, c.time, c.note, c.comment].filter(Boolean).join(' · ')}>
      {index > 0 && <span className={ea.flowLink} aria-hidden="true" />}
      <span className={ea.flowDot} aria-hidden="true">{{ done: '✓', ok: '✓', no: '✕' }[c.tone] || ''}</span>
      <span className={ea.flowRole}>{c.role}</span>
      <span className={ea.flowName}>{c.name || '-'}</span>
      <span className={ea.flowState}>{c.time || c.label}</span>
    </li>)}
  </ol>;
}
