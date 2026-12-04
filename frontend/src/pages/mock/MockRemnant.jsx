// MOCK: 자투리 재고 자동 매칭 — 새 주문을 자투리(잔여 롤 · 원판 잔재)로 먼저 채울 수 있는지
import { useId, useState } from 'react';
import classes from './MockIdeas.module.css';

const fmt = (v) => Number(v).toLocaleString('ko-KR', { maximumFractionDigits: 0 });
const SCRAP = 420;   // 고철 처분 단가 (원/kg, 예시)

const ORDERS = [
  { id: 'O1', customer: '한빛산업', spec: 'SPHC 2.3t × 폭 300 코일', need: '2,400 kg', kind: 'coil', status: 'full',
    remnants: [
      { no: 'RM-0412', spec: 'SPHC 2.3 × 320 잔여 롤', size: 320, weight: 1260, from: 'PR2026111800021', days: 41, use: '1,260 kg' },
      { no: 'RM-0398', spec: 'SPHC 2.3 × 310 잔여 롤', size: 310, weight: 1180, from: 'PR2026102500007', days: 68, use: '1,180 kg' },
    ],
    newWay: [['슬리팅 가공비 (2,400kg × 50)', 120000], ['자투리 2,440kg 결국 고철 처분 손실', (1020 - SCRAP) * 2440]],
    remWay: [['폭 맞춤 트리밍 가공비 (2,440kg × 15)', 36600], ['트리밍 로스 40kg 손실', (1020 - SCRAP) * 40]],
    note: '' },
  { id: 'O2', customer: '대성금속', spec: 'SS275 6.0t × 500 × 1,200 시트', need: '24 매', kind: 'sheet', status: 'part',
    remnants: [
      { no: 'RM-0377', spec: 'SS275 6.0 × 1,524 × 1,450 잔재', size: [1524, 1450], weight: 312, count: 3, from: 'PR2026090300014', days: 95, use: '9 매 (장당 3)' },
      { no: 'RM-0402', spec: 'SS275 6.0 × 1,524 × 2,100 잔재', size: [1524, 2100], weight: 452, count: 2, from: 'PR2026110600002', days: 27, use: '8 매 (장당 4)' },
    ],
    newWay: [['원판 2장 절단 가공비', 96000], ['잔재 5장 고철 처분 손실', (1020 - SCRAP) * (312 * 3 + 452 * 2)]],
    remWay: [['잔재 절단 가공비 (17매)', 68000], ['원판 1장 절단 (나머지 7매)', 48000], ['남는 조각 고철 처분 손실', (1020 - SCRAP) * 260]],
    note: '24매 중 17매를 잔재로 채우고 7매만 새 원판에서 자릅니다.' },
  { id: 'O3', customer: 'KM철강', spec: 'SGCC 0.8t × 폭 1,000 코일', need: '3,000 kg', kind: 'none', status: 'none', remnants: [],
    newWay: [], remWay: [], note: '맞는 자투리가 없어 새 코일을 씁니다. (폭 1,000 이상 · 같은 두께 · 같은 재질 자투리 없음)' },
];
const STATUS = { full: ['자투리로 전부', classes.pillGreen], part: ['일부 충당 17/24', classes.pillAmber], none: ['맞는 자투리 없음', classes.pillGray] };
const AGING = [['30일 이내', 6, 2140, '#94a3b8'], ['31~90일', 7, 3580, '#d97706'], ['91~180일', 3, 2470, '#e0434b'], ['180일 넘음', 2, 1650, '#991b1b']];

function CoilDiagram({ order }) {
  const hatch = `h${useId().replace(/[^a-z0-9]/gi, '')}`;
  const k = 0.62;   // mm → px
  return <svg className={classes.diagram} viewBox="0 0 860 176" role="img" aria-label="폭 배치 그림">
    <defs><pattern id={hatch} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="#eef1f4" /><line x1="0" y1="0" x2="0" y2="6" stroke="#b6bfcb" strokeWidth="2" /></pattern></defs>
    <text x="0" y="14" fontSize="12" fontWeight="700" fill="#16a34a">자투리로 (추천)</text>
    {order.remnants.map((r, i) => { const x = 0 + i * 260; return <g key={r.no} transform={`translate(${x},24)`}>
      <rect width={300 * k} height="34" rx="3" fill="#a9d8bf" /><rect x={300 * k} width={(r.size - 300) * k} height="34" fill={`url(#${hatch})`} />
      <text x={150 * k} y="22" textAnchor="middle" fontSize="12" fontWeight="700" fill="#14532d">300</text>
      <text x="0" y="52" fontSize="11" fill="#64748b">{r.no} · {r.size}폭 → 300 + 트림 {r.size - 300}</text>
    </g>; })}
    <text x="0" y="104" fontSize="12" fontWeight="700" fill="#64748b">새 코일로 자르면</text>
    <g transform="translate(0,114)">
      {[0, 1, 2, 3].map((i) => <g key={i}><rect x={i * 300 * k} width={300 * k - 2} height="34" rx="3" fill="#a6c8ec" /><text x={i * 300 * k + 150 * k} y="22" textAnchor="middle" fontSize="12" fontWeight="700" fill="#1e3a5f">300</text></g>)}
      <rect x={1200 * k} width={19 * k + 4} height="34" fill={`url(#${hatch})`} />
      <text x="0" y="52" fontSize="11" fill="#64748b">원코일 1,219폭 → 300 × 4 = 1,200 + 19mm 자투리 · 그리고 기존 자투리 2개는 그대로 남음</text>
    </g>
  </svg>;
}

function SheetDiagram({ order }) {
  const hatch = `s${useId().replace(/[^a-z0-9]/gi, '')}`;
  const k = 0.085;
  const flat = order.remnants.flatMap((r) => Array.from({ length: r.count }, (_, i) => ({ ...r, key: `${r.no}-${i}` })));
  const plates = flat.map((p, i) => ({ ...p, gx: flat.slice(0, i).reduce((s, q) => s + q.size[0] * k + 14, 0) }));
  return <svg className={classes.diagram} viewBox="0 0 860 228" role="img" aria-label="잔재 배치 그림">
    <defs><pattern id={hatch} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="#eef1f4" /><line x1="0" y1="0" x2="0" y2="6" stroke="#b6bfcb" strokeWidth="2" /></pattern></defs>
    {plates.map((p) => {
      const [W, L] = p.size; const pw = W * k, ph = L * k; const { gx } = p;
      const pieces = [];
      if (L === 1450) for (let c = 0; c < 3; c += 1) pieces.push([c * 500, 0, 500, 1200]);
      else for (let r = 0; r < 4; r += 1) pieces.push([0, r * 500, 1200, 500]);
      return <g key={p.key} transform={`translate(${gx},6)`}>
        <rect width={pw} height={ph} fill={`url(#${hatch})`} stroke="#b6bfcb" />
        {pieces.map(([px, py, w, h]) => <rect key={`${px}-${py}`} x={px * k + 1} y={py * k + 1} width={w * k - 2} height={h * k - 2} rx="2" fill="#c9b9ee" />)}
        <text x={pw / 2} y={ph + 14} textAnchor="middle" fontSize="10.5" fill="#64748b">{p.no}</text>
        <text x={pw / 2} y={ph + 27} textAnchor="middle" fontSize="10.5" fill="#64748b">{W}×{L}</text>
      </g>;
    })}
  </svg>;
}

export default function MockRemnant() {
  const [id, setId] = useState('O1');
  const order = ORDERS.find((o) => o.id === id);
  const sum = (rows) => rows.reduce((s, [, v]) => s + v, 0);
  const saving = sum(order.newWay) - sum(order.remWay);
  const agingTotal = AGING.reduce((s, a) => s + a[2], 0);

  return <div className={classes.layout}>
    <div>
      <div className={classes.panel}>
        <div className={classes.panelTitle}>오늘 들어온 주문<span className={classes.panelMeta}>주문서 자동인식 3건</span></div>
        {ORDERS.map((o) => <div key={o.id} role="button" tabIndex={0} className={`${classes.orderCard} ${id === o.id ? classes.orderCardOn : ''}`}
          onClick={() => setId(o.id)} onKeyDown={(e) => { if (e.key === 'Enter') setId(o.id); }}>
          <div className={classes.orderName}>{o.customer}</div>
          <span className={`${classes.pill} ${STATUS[o.status][1]}`}>{STATUS[o.status][0]}</span>
          <div className={classes.orderSpec}>{o.spec} · {o.need}</div>
        </div>)}
      </div>
      <div className={classes.panel} style={{ marginTop: 14 }}>
        <div className={classes.panelTitle}>자투리 보관 현황<span className={classes.panelMeta}>18건 · {fmt(agingTotal)} kg</span></div>
        <div className={classes.aging}>{AGING.map(([l, , kg, c]) => <span key={l} style={{ flex: kg, background: c }}>{Math.round((kg / agingTotal) * 100)}%</span>)}</div>
        <table className={classes.table} style={{ marginTop: 10 }}>
          <tbody>{AGING.map(([l, n, kg, c]) => <tr key={l}><td><span className={classes.dot} style={{ background: c }} />{l}</td><td className={classes.num}>{n}건</td><td className={classes.num}>{fmt(kg)} kg</td></tr>)}</tbody>
        </table>
        <div className={classes.note}>90일 넘은 자투리 {fmt(4120)}kg 은 고철로 팔면 장부원가 대비 약 {fmt(4120 * (1020 - SCRAP))}원 손실입니다. 주문에 먼저 매칭해 줄입니다.</div>
      </div>
    </div>

    <div className={classes.panel}>
      <div className={classes.panelTitle}>{order.customer} · {order.spec}<span className={classes.panelMeta}>필요 {order.need}</span></div>
      {order.remnants.length ? <>
        <table className={classes.table}>
          <thead><tr><th>자투리 번호</th><th>규격</th><th className={classes.num}>중량(KG)</th><th>생긴 전표</th><th className={classes.num}>보관</th><th className={classes.num}>쓸 양</th></tr></thead>
          <tbody>{order.remnants.map((r) => <tr key={r.no}>
            <td><b>{r.no}</b></td><td>{r.spec}{r.count ? ` × ${r.count}장` : ''}</td><td className={classes.num}>{fmt(r.weight * (r.count || 1))}</td>
            <td>{r.from}</td><td className={classes.num} style={{ color: r.days > 90 ? '#e0434b' : undefined }}>{r.days}일</td><td className={classes.num}><b>{r.use}</b></td>
          </tr>)}</tbody>
        </table>
        <div className={classes.section} style={{ marginTop: 14 }}>
          {order.kind === 'coil' ? <CoilDiagram order={order} /> : <SheetDiagram order={order} />}
          {order.note && <div className={classes.note}>{order.note}</div>}
        </div>
        <div className={classes.section}>
          <div className={classes.compare}>
            <div className={classes.compareBox}>
              <div className={classes.compareTitle}>새 코일 · 원판으로 자르면</div>
              {order.newWay.map(([l, v]) => <div key={l} className={classes.compareRow}><span>{l}</span>{fmt(v)}원</div>)}
              <div className={`${classes.compareRow} ${classes.compareTotal}`}><span>부담</span>{fmt(sum(order.newWay))}원</div>
            </div>
            <div className={`${classes.compareBox} ${classes.compareBoxOn}`}>
              <div className={classes.compareTitle} style={{ color: '#16a34a' }}>자투리로 채우면 (추천)</div>
              {order.remWay.map(([l, v]) => <div key={l} className={classes.compareRow}><span>{l}</span>{fmt(v)}원</div>)}
              <div className={`${classes.compareRow} ${classes.compareTotal}`}><span>부담</span>{fmt(sum(order.remWay))}원</div>
            </div>
          </div>
          <div className={classes.saving}>자투리를 쓰면 약 {fmt(saving)}원 아낍니다</div>
          <button type="button" className={classes.primary}>이 자투리로 가공계획 만들기</button>
          <div className={classes.note}>고철 처분 단가 {SCRAP}원/kg · 장부원가 1,020원/kg 기준 예시 계산입니다.</div>
        </div>
      </> : <div className={classes.glLoading} style={{ height: 260 }}>{order.note}</div>}
    </div>
  </div>;
}
