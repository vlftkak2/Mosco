// 사업자등록번호 검증번호 · 표시 형식 (서버 Workplace.valid_businessno 와 같은 규칙). 회사정보 · 고객사관리가 함께 쓴다
const digits = (value) => String(value || '').replace(/\D/g, '');

export const validBusinessNo = (value) => {
  const d = digits(value);
  if (d.length !== 10) return false;
  const weights = [1, 3, 7, 1, 3, 7, 1, 3, 5];
  let total = weights.reduce((sum, weight, index) => sum + Number(d[index]) * weight, 0);
  total += Math.floor((Number(d[8]) * 5) / 10);
  return (10 - (total % 10)) % 10 === Number(d[9]);
};

export const formatBusinessNo = (value) => { const d = digits(value).slice(0, 10); return [d.slice(0, 3), d.slice(3, 5), d.slice(5)].filter(Boolean).join('-'); };
