// 급여관리 공통: 항목 이름 · 숫자 형식 · 급여명세서 인쇄 (급여입력 · 급여대장 · 나의 급여가 같이 쓴다)
// 항목 칸은 backend/services/payroll/Payroll.py 의 PAY_FIELDS · DED_FIELDS 와 같다.
// 지급항목은 회사마다 다르다 (메뉴 '지급항목 설정'): 서버가 주는 pay_items 로 payItemsFrom() 을 만들어 쓴다.
//   기본 항목(pay_base 등) + 추가 항목(x1, x2 …). 삭제된 항목(use false)도 들어 있어 지난 급여 금액은 그 이름으로 보인다.

export const PAY_ITEMS = [
  { key: 'pay_base', label: '기본급' },
  { key: 'pay_position', label: '직책수당' },
  { key: 'pay_duty', label: '업무분담수당' },
  { key: 'pay_overtime', label: '연장근무수당' },
  { key: 'pay_bonus', label: '상여' },
  { key: 'pay_leave', label: '연차수당' },
  { key: 'pay_etc', label: '기타지급', signed: true },
  { key: 'pay_meal', label: '식대', nontax: true },
  { key: 'pay_car', label: '자가운전보조금', nontax: true },
  { key: 'pay_childcare', label: '보육수당', nontax: true },
  { key: 'pay_research', label: '연구수당', nontax: true, hint: '연구원 비과세 20만' },
];
export const DED_ITEMS = [
  { key: 'ded_pension', label: '국민연금' },
  { key: 'ded_health', label: '건강보험' },
  { key: 'ded_care', label: '장기요양보험' },
  { key: 'ded_employ', label: '고용보험' },
  { key: 'ded_income', label: '소득세' },
  { key: 'ded_local', label: '지방소득세' },
  { key: 'ded_etc', label: '기타공제', signed: true },
];
// 만원 단위 표시: 200000 → '20만', 150000 → '15만', 12345 → '12,345원'
const manwon = (value) => (Number(value) % 10000 === 0 ? `${Number(value) / 10000}만` : `${Number(value).toLocaleString('ko-KR')}원`);
const limitText = (value) => (manwon(value).endsWith('원') ? manwon(value) : `${manwon(value)}원`);
const BUILTIN_META = Object.fromEntries(PAY_ITEMS.map((item) => [item.key, item]));

// 서버 pay_items → 화면 항목 [{ key, label, builtin, nontax, limit, signed, hint, use, fixed }] (서버 순서: 사용 중 → 삭제됨)
// 서버 값이 없으면(예전 응답) 기본 항목 모두 사용
export function payItemsFrom(defs) {
  if (!Array.isArray(defs) || !defs.length) return PAY_ITEMS.map((item) => ({ ...item, builtin: true, use: true, limit: item.nontax ? 200000 : null }));
  return defs.map((d) => {
    const meta = BUILTIN_META[d.key] || {};
    const nontax = d.limit !== null && d.limit !== undefined;
    return {
      ...d, nontax, signed: Boolean(meta.signed),
      hint: meta.hint || (nontax ? `비과세 ${manwon(d.limit)}` : ''),
    };
  });
}
// 보여 줄 급여(rows)에 맞춘 항목: 추가 항목은 급여에 남은 이름(pay_names — 마감된 급여) · 과세 기준(pay_limits)을 쓴다.
// → 급여설정을 나중에 바꿔도 마감된 명세서는 그대로. 여러 달을 한 표로 볼 때 이름이 다르면 '통신비 / 통신수당'처럼 같이 적는다
export const itemsForRows = (items, rows) => items.map((item) => {
  const used = item.builtin ? [] : rows.filter((row) => Number(row?.[item.key] || 0) !== 0);
  if (!used.length) return item;
  const label = [...new Set(used.map((row) => row.pay_names?.[item.key] || item.label))].join(' / ');
  const kept = used[used.length - 1].pay_limits || {};
  const limit = item.key in kept ? kept[item.key] : item.limit;
  const nontax = limit !== null && limit !== undefined;
  return { ...item, label, limit, nontax, hint: nontax ? `비과세 ${manwon(limit)}` : '' };
});

// 보육수당 비과세 한도는 2026년부터 6세 이하 자녀 1명당 20만원 (서버 taxable_pay 와 같은 규칙)
export const childcarePerChild = (payym) => String(payym || '') >= '2026-01';
const limitOf = (item, slip) => (item.key === 'pay_childcare' && childcarePerChild(slip.payym) ? item.limit * (Number(slip.childcare_cnt) || 1) : item.limit);
export const hintOf = (item, slip) => (item.key === 'pay_childcare' ? `비과세 ${manwon(limitOf(item, slip))}` : item.hint);

// 금액 칸 글자 → 숫자만. 엑셀 값 '1,000,000.00' 을 붙여넣으면 소수점 아래는 반올림 (점을 그냥 지우면 100배가 된다)
export const moneyDigits = (event) => {
  const text = event.currentTarget.value;
  const typedDot = event.nativeEvent?.data === '.';   // 손으로 누른 점은 무시
  const [, whole, fraction] = (!typedDot && text.match(/^([^.]*)\.(\d*)\D*$/)) || [null, text, ''];
  const digits = whole.replace(/\D/g, '');
  return Number(fraction?.[0] || 0) >= 5 ? String(Number(digits) + 1) : digits;
};

// 보일 항목: 사용 중인 항목 + (삭제됐어도) rows 중 하나라도 금액이 있는 항목
export const shownPayItems = (items, rows) => items.filter((item) => item.use || rows.some((row) => Number(row?.[item.key] || 0) !== 0));

export const WORKTYPE_LABELS = { REGULAR: '정규직', CONTRACT: '계약직' };

export const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
export const won = (value) => Number(value || 0).toLocaleString('ko-KR');
export const sumOf = (slip, items) => items.reduce((sum, item) => sum + (Number(slip?.[item.key]) || 0), 0);
// 생년월일 → YYMMDD (급여대장 · 목록 표시)
export const yymmdd = (value) => (value ? String(value).slice(2, 10).replaceAll('-', '') : '');
export const ymLabel = (payym) => (payym ? `${payym.slice(0, 4)}년 ${Number(payym.slice(5, 7))}월` : '');

// 오늘(한국 시간) 기준 이번 달 · 기본 지급일(그달 25일)
export const kstToday = () => new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul' }).format(new Date());
export const defaultPaydate = (payym) => `${payym}-25`;

const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));

// 급여명세서(임금명세서) 인쇄: 새 창에 그려서 인쇄 대화상자를 연다.
// 법정 기재사항: 성명 · 생년월일(사원번호) · 지급일 · 임금총액 · 항목별 금액 · 공제 내역 · 계산방법(적요)
export function printPayslip(slip, companyName = '', payItems = payItemsFrom(null)) {
  const payRows = itemsForRows(payItems, [slip]).filter((item) => Number(slip[item.key] || 0) !== 0);
  const dedRows = DED_ITEMS.filter((item) => Number(slip[item.key] || 0) !== 0);
  const lines = Math.max(payRows.length, dedRows.length, 1);
  const nontaxNote = payRows.filter((item) => item.nontax).map((item) => `${item.label} ${manwon(limitOf(item, slip))}`).join(' · ');
  const manualNote = DED_ITEMS.filter((item) => (slip.ded_manual || []).includes(item.key)).map((item) => item.label).join(' · ');
  const body = Array.from({ length: lines }, (_, i) => {
    const p = payRows[i];
    const d = dedRows[i];
    return `<tr><td>${p ? esc(p.label) + (p.nontax ? ` <small>(비과세 한도 ${esc(limitText(limitOf(p, slip)))})</small>` : '') : ''}</td><td class="n">${p ? won(slip[p.key]) : ''}</td>
      <td>${d ? esc(d.label) : ''}</td><td class="n">${d ? won(slip[d.key]) : ''}</td></tr>`;
  }).join('');
  const html = `<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>급여명세서 ${esc(slip.payym)} ${esc(slip.username)}</title>
<style>
  body{font-family:'Pretendard','Malgun Gothic',sans-serif;color:#222;margin:32px;font-size:13px}
  h1{font-size:20px;text-align:center;margin:0 0 4px} .sub{text-align:center;color:#666;margin-bottom:18px}
  table{width:100%;border-collapse:collapse;margin-bottom:12px} th,td{border:1px solid #bbb;padding:7px 9px}
  th{background:#f3f4f6;font-weight:600} .n{text-align:right;font-variant-numeric:tabular-nums} small{color:#888}
  .info td:nth-child(odd){background:#f3f4f6;font-weight:600;width:14%} .sum td{font-weight:700;background:#fafafa}
  .net{font-size:16px;text-align:right;margin:14px 0} .net b{font-size:20px} .note{color:#555;font-size:12px;line-height:1.6}
</style></head><body>
<h1>${esc(ymLabel(slip.payym))} 급여명세서</h1>
<div class="sub">${esc(companyName || slip.companyname || '')}</div>
<table class="info"><tr><td>성명</td><td>${esc(slip.username)}</td><td>사원번호</td><td>${esc(slip.empno)}</td><td>생년월일</td><td>${esc(slip.birthdate || '')}</td></tr>
<tr><td>부서</td><td>${esc(slip.team)}</td><td>직급</td><td>${esc(slip.position)}</td><td>지급일</td><td>${esc(slip.paydate)}</td></tr></table>
<table><thead><tr><th>지급항목</th><th>금액</th><th>공제항목</th><th>금액</th></tr></thead><tbody>${body}</tbody>
<tfoot><tr class="sum"><td>지급 합계</td><td class="n">${won(slip.pay_total)}</td><td>공제 합계</td><td class="n">${won(slip.ded_total)}</td></tr></tfoot></table>
<div class="net">실지급액 <b>${won(slip.net_pay)}</b> 원</div>
<div class="note">계산방법: ${esc(slip.remark || '-')}<br>
국민연금 · 건강보험은 기본급 ${won(slip.pay_base)}원 기준, 고용보험 · 소득세는 과세 지급액 ${won(slip.taxable)}원 기준${nontaxNote ? ` (${esc(nontaxNote)}까지 월 비과세)` : ''}.<br>
소득세는 근로소득 간이세액표(공제대상가족 ${esc(slip.family_cnt)}명 · 자녀 ${esc(slip.child_cnt)}명 · ${esc(slip.tax_rate)}%) 기준이며, 지방소득세는 소득세의 10%입니다.${manualNote ? `<br>
${esc(manualNote)}: 위 계산 대신 회사가 따로 정한 금액입니다.` : ''}</div>
<script>window.onload=function(){window.print();}</script>
</body></html>`;
  const win = window.open('', '_blank', 'width=820,height=900');
  if (!win) return false;
  win.document.open();
  win.document.write(html);
  win.document.close();
  return true;
}
