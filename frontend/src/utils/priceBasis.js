// 단가단위 계산 기준 — 서버 services/masterdata/PriceUnit.py 와 같은 규칙 (2026-12-05)
// 금액 = 기준량 × 단가. 기준은 기초코드 관리 › 단가단위의 '계산 기준'(중량 · 톤 · 수량 · 길이)으로 정한다.
// 계산 기준이 없는 옛 코드 · 목록에 없는 값만 예전 이름 규칙(guessBasis)으로 판단한다.

export const PRICE_BASIS_LABELS = ['중량', '톤', '수량', '길이'];
const LABEL_BASIS = { 중량: 'WEIGHT', 톤: 'TON', 수량: 'QTY', 길이: 'LENGTH' };

export const labelBasis = (label) => LABEL_BASIS[String(label ?? '').trim()] || null;

export function guessBasis(...texts) {
  const token = texts.map((text) => String(text ?? '')).join(' ').trim().toLocaleUpperCase();
  const words = new Set(token.replace(/[_-]/g, ' ').split(/\s+/).filter(Boolean));
  if (token.includes('수량') || token.includes('QTY') || token.includes('COUNT') || words.has('EA') || words.has('PCS')) return 'QTY';
  if (token.includes('길이') || token.includes('LENGTH') || token.includes('METER') || words.has('M') || words.has('MTR')) return 'LENGTH';
  if (token.includes('TON') || token.includes('톤')) return 'TON';
  return 'WEIGHT';
}

// priceUnits: [{ code, name, basis 또는 property(계산 기준 글자) }] · unit: 줄의 단가기준 값(코드 또는 코드명)
export function basisOfUnit(unit, priceUnits = []) {
  const value = String(unit ?? '').trim();
  const option = (priceUnits || []).find((item) => String(item.code ?? '').trim() === value)
    || (priceUnits || []).find((item) => String(item.name ?? '').trim() === value);
  if (!option) return guessBasis(value);
  return labelBasis(option.basis ?? option.property) || guessBasis(option.code, option.name);
}

// 계산 기준에 맞는 기준량 (톤 = kg ÷ 1000). 숫자가 아니면 NaN
export function baseQuantity(basis, { weight, qty, length }) {
  if (basis === 'TON') return Number(weight) / 1000;
  if (basis === 'QTY') return Number(qty);
  if (basis === 'LENGTH') return Number(length);
  return Number(weight);
}

// 금액 반올림 (소수 둘째 자리, 0.5 는 올림) — 서버 ROUND_HALF_UP 과 같은 결과.
// toFixed(2) 는 이진수 오차로 1717.3 × 987.65 = 1,696,091.345 를 .34 로 내려 저장값(.35)과 달랐다 (12/05 화면 검증).
export function roundMoney(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return NaN;
  const sign = number < 0 ? -1 : 1;
  const shifted = Number(`${Math.abs(number).toPrecision(15)}e2`);   // 15자리 십진수로 끊어 오차를 없앤 뒤 100배
  const rounded = Number.isFinite(shifted) ? Number(`${Math.round(shifted)}e-2`) : Math.round(Math.abs(number) * 100) / 100;
  return sign * rounded;
}

// 반품 금액 나누기 기준: 수량 · 길이 단가는 수량 비율, 중량 · 톤은 중량 비율 (서버 PriceUnit.share_basis)
export const shareBasis = (basis) => (basis === 'QTY' || basis === 'LENGTH' ? 'QTY' : 'WEIGHT');
