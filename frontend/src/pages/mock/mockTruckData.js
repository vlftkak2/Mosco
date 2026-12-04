// MOCK: 트럭 적재 예시 데이터 + 간단한 배치 계산 (실제 데이터와 연결 안 됨)
export const ORDER = { receiptno: 'OUT2026120300015', customer: '대성금속', date: '2026-12-03', dest: '경기 평택시 포승읍' };

// 길이(m): coil = 폭(width) · 지름(dia), sheet = 길이(len) · 폭(wid) · 한 묶음 높이(h)
export const ITEMS = [
  { key: 'C1', kind: 'coil', name: 'SPHC 2.3 × 1219 코일', qty: 1, weight: 6200, width: 1.219, dia: 1.45, color: '#a6c8ec' },
  { key: 'C2', kind: 'coil', name: 'SGCC 1.0 × 914 코일', qty: 1, weight: 4850, width: 0.914, dia: 1.3, color: '#a9d8bf' },
  { key: 'C3', kind: 'coil', name: 'SPHC 1.2 × 300 슬리팅 코일', qty: 4, weight: 1150, width: 0.3, dia: 1.1, color: '#eed48f' },
  { key: 'S1', kind: 'sheet', name: 'SS275 6.0 × 1524 × 3048 (10매)', qty: 3, weight: 2190, len: 3.048, wid: 1.524, h: 0.16, color: '#c9b9ee' },
];

export const TRUCKS = [
  { key: '5', label: '5톤', cap: 5000, len: 6.2, wid: 2.35, cost: 180000 },
  { key: '11', label: '11톤', cap: 11000, len: 9.1, wid: 2.35, cost: 290000 },
  { key: '25', label: '25톤', cap: 25000, len: 10.1, wid: 2.45, cost: 430000 },
];

const GAP = 0.25;          // 짐 사이 띄움 (고임목 · 밴딩 자리)
const SHEET_STACK = 2;     // 시트 묶음은 2단까지 쌓기

export const units = () => ITEMS.flatMap((item) => Array.from({ length: item.qty }, (_, i) => ({
  ...item, id: `${item.key}-${i + 1}`,
  depth: item.kind === 'coil' ? item.dia : item.len,     // 차 길이 방향
  across: item.kind === 'coil' ? item.width : item.wid,  // 차 폭 방향
})));

// 무거운 것부터: 들어가는 첫 차에 · 줄(row) 단위로 차 길이 방향을 채운다
export function pack(truck) {
  const list = units().sort((a, b) => b.weight - a.weight);
  const trucks = [];
  const cannot = [];
  const newTruck = () => { const t = { no: trucks.length + 1, rows: [], weight: 0, usedLen: 0 }; trucks.push(t); return t; };
  const tryPlace = (t, u) => {
    if (t.weight + u.weight > truck.cap) return false;
    for (const row of t.rows) {   // 같은 줄에 옆으로 · 시트는 위로
      if (row.kind !== u.kind || u.depth > row.depth + 0.01) continue;
      if (u.kind === 'sheet' && row.items.length < SHEET_STACK) { row.items.push(u); row.weight += u.weight; t.weight += u.weight; return true; }
      if (u.kind === 'coil' && row.across + GAP + u.across <= truck.wid - 0.1) { row.items.push(u); row.across += GAP + u.across; row.weight += u.weight; t.weight += u.weight; return true; }
    }
    const need = (t.rows.length ? GAP : 0) + u.depth;
    if (t.usedLen + need > truck.len - 0.2) return false;
    t.rows.push({ kind: u.kind, depth: u.depth, across: u.across, items: [u], weight: u.weight });
    t.usedLen += need; t.weight += u.weight;
    return true;
  };
  for (const u of list) {
    if (u.weight > truck.cap || u.depth > truck.len) { cannot.push(u); continue; }
    if (!trucks.some((t) => tryPlace(t, u))) tryPlace(newTruck(), u);
  }
  // 무거운 줄을 가운데로 (가운데 → 앞 → 뒤 순) · 묶음 전체를 적재함 가운데에서 살짝 앞으로
  for (const t of trucks) {
    const sorted = [...t.rows].sort((a, b) => b.weight - a.weight);
    const arranged = [];
    sorted.forEach((row, i) => (i % 2 ? arranged.unshift(row) : arranged.push(row)));
    const start = Math.max(0.1, (truck.len - t.usedLen) * 0.42);
    let x = start;
    let moment = 0;
    arranged.forEach((row) => { row.x = x + row.depth / 2; moment += row.weight * row.x; x += row.depth + GAP; });
    t.rows = arranged;
    t.cog = t.weight ? moment / t.weight / truck.len : 0.5;  // 0 = 앞 끝, 1 = 뒤 끝
  }
  const total = list.reduce((s, u) => s + u.weight, 0);
  return { truck, trucks, cannot, total, cost: trucks.length * truck.cost, fill: trucks.length ? total / (trucks.length * truck.cap) : 0 };
}

export const fmt = (v, d = 0) => Number(v).toLocaleString('ko-KR', { maximumFractionDigits: d });
