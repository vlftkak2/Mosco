// 반품 화면 계산 (서버 services/inventory/return_stock.py 와 같은 규칙 · 화면은 미리보기, 저장 때 서버가 확정)
//   공급가 = 원 줄의 아직 반품 안 한 공급가 × (이번 기준량 ÷ 아직 반품 안 한 기준량), 남은 기준량을 다 반품하면 남은 금액 전부
//   기준량 = 단가기준이 수량 · 길이면 수량, 톤 · 중량이면 중량. 부가세도 같은 방식.

export const roundTo = (value, digits = 2) => {
  const factor = 10 ** digits;
  return Math.round((Number(value) + Number.EPSILON) * factor) / factor;
};

export const decimalText = (value) => {
  const number = Number(value);
  if (!Number.isFinite(number)) return '';
  return String(roundTo(number, 3));
};

export const formatNumber = (value, digits = 3) => {
  if (value === null || value === undefined || value === '') return '';
  const number = Number(value);
  return Number.isFinite(number) ? number.toLocaleString(undefined, { maximumFractionDigits: digits }) : String(value);
};

export const formatAmount = (value) => {
  if (value === null || value === undefined || value === '') return '';
  const number = Number(value);
  return Number.isFinite(number) ? number.toLocaleString(undefined, { maximumFractionDigits: 2 }) : String(value);
};

export function priceBasis(unitText) {
  const token = String(unitText || '').trim().toUpperCase();
  if (token.includes('수량') || token.includes('QTY') || token.includes('COUNT') || ['EA', 'PCS'].includes(token)) return 'QTY';
  if (token.includes('길이') || token.includes('LENGTH') || ['M', 'METER'].includes(token)) return 'QTY';
  return 'WEIGHT';
}

// 반품할 수 있는 양: 서버가 준 값(매입반품 = 남은 재고, 매출반품 = 판 양 − 반품한 양)
export const returnableOf = (line) => ({ qty: Number(line.returnable_qty || 0), weight: Number(line.returnable_weight || 0) });

export function amountShare(line, qty, weight, kind) {
  const unitText = kind === 'inbound' ? `${line.unit || ''} ${line.unit_name || ''}` : (line.unit || '');
  const basis = priceBasis(unitText);
  const leftBasis = basis === 'QTY' ? Number(line.qty || 0) - Number(line.returned_qty || 0) : Number(line.weight || 0) - Number(line.returned_weight || 0);
  const thisBasis = basis === 'QTY' ? qty : weight;
  const leftSupply = Number(line.supplyamt || 0) - Number(line.returned_supply || 0);
  const leftVat = Number(line.vat || 0) - Number(line.returned_vat || 0);
  const share = (total) => (leftBasis <= 0 || thisBasis >= leftBasis ? total : Math.min(total, roundTo(total * thisBasis / leftBasis, 2)));
  return { supply: roundTo(share(leftSupply), 2), vat: roundTo(share(leftVat), 2) };
}
