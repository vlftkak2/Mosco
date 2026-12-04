// MOCK: 로트 족보 — 매입 코일 하나가 가공 · 이동 · 판매 · 반품으로 갈라지는 흐름 (선 굵기 = 중량)
import { useId, useMemo, useState } from 'react';
import classes from './MockIdeas.module.css';

const fmt = (v) => Number(v).toLocaleString('ko-KR', { maximumFractionDigits: 0 });
const TYPE = {
  매입: '#475569', 매출: '#e0434b', 반품: '#8b5cf6', 가공: '#d97706', 가공품: '#b45309', 이동: '#0d9488', 재고: '#16a34a', 로스: '#94a3b8',
};

const TREE = {
  id: 'root', type: '매입', no: 'IN2026112000012', title: 'SPHC 2.3 × 1219 코일', weight: 12400, cost: 12648000, date: '2026-11-20', who: 'KM철강', place: '본사 창고',
  formula: ['매입 공급가 12,400,000 + 운반비 248,000 (중량 배부)', '= 원가 <b>12,648,000</b> · kg당 <b>1,020원</b>'],
  children: [
    { id: 's1', type: '매출', no: 'OUT2026112500031', title: '대성금속 판매', weight: 3200, cost: 3264000, sales: 4480000, date: '2026-11-25', who: '대성금속',
      formula: ['남은 원가 12,648,000 × 3,200kg ÷ 남은 12,400kg', '= 매출원가 <b>3,264,000</b> (kg당 1,020원 그대로)', '매출 4,480,000 − 원가 3,264,000 = 이익 <b>1,216,000</b>'],
      children: [{ id: 'r1', type: '반품', no: 'RO2026112800004', title: '대성금속 반품', weight: 200, cost: 204000, date: '2026-11-28', who: '대성금속',
        formula: ['판매 원가 3,264,000 × 200kg ÷ 3,200kg', '= 되돌린 원가 <b>204,000</b> · 매출 280,000 취소'],
        children: [{ id: 'k1', type: '재고', no: '본사 창고', title: '반품 입고 재고', weight: 200, cost: 204000, place: '본사 창고', formula: ['반품된 200kg 이 원가 204,000 으로 다시 재고가 됨'] }] }] },
    { id: 'p1', type: '가공', no: 'PR2026112600008', title: '슬리팅 (영진가공)', weight: 6000, cost: 6420000, date: '2026-11-26', who: '영진가공',
      formula: ['투입 원가 12,648,000 × 6,000 ÷ 12,400 = 6,120,000', '+ 가공비 300,000 = <b>6,420,000</b>', '제품 5,940kg 에 중량으로 나눔 → kg당 <b>1,080.8원</b>'],
      children: [
        { id: 'p1a', type: '가공품', no: 'PR2026112600008-1', title: '300폭 롤 × 4', weight: 3000, cost: 3242424,
          formula: ['6,420,000 × 3,000 ÷ 5,940', '= <b>3,242,424</b>'],
          children: [{ id: 's2', type: '매출', no: 'OUT2026112900040', title: '한빛산업 판매', weight: 3000, cost: 3242424, sales: 4050000, date: '2026-11-29', who: '한빛산업',
            formula: ['300폭 롤 전량 판매 · 원가 3,242,424', '매출 4,050,000 − 원가 = 이익 <b>807,576</b>'] }] },
        { id: 'p1b', type: '가공품', no: 'PR2026112600008-2', title: '600폭 롤 × 2', weight: 2940, cost: 3177576,
          formula: ['6,420,000 × 2,940 ÷ 5,940', '= <b>3,177,576</b>'],
          children: [{ id: 'k2', type: '재고', no: '본사 창고', title: '600폭 롤 재고', weight: 2940, cost: 3177576, place: '본사 창고', formula: ['아직 판매되지 않은 가공품'] }] },
        { id: 'p1c', type: '로스', no: '가공 손실', title: '절단 로스', weight: 60, cost: 0, formula: ['로스 60kg 의 원가는 제품 두 개에 나눠 들어감 (따로 비용 아님)'] },
      ] },
    { id: 'm1', type: '이동', no: 'MV2026112700012', title: '본사 → 평택 창고', weight: 2000, cost: 2040000, date: '2026-11-27',
      formula: ['12,648,000 × 2,000 ÷ 12,400', '= <b>2,040,000</b> (창고만 바뀌고 원가 그대로)'],
      children: [{ id: 'k3', type: '재고', no: '평택 창고', title: '원코일 재고', weight: 2000, cost: 2040000, place: '평택 창고', formula: ['평택 창고에 있는 원코일'] }] },
    { id: 'k4', type: '재고', no: '본사 창고', title: '남은 원코일', weight: 1200, cost: 1224000, place: '본사 창고', formula: ['처음 12,400kg 중 아직 쓰지 않은 1,200kg', '원가 <b>1,224,000</b> (kg당 1,020원)'] },
  ],
};

const COL = 312, ROW = 92, CW = 200, CH = 70, PAD = 16;

function layout(root) {
  const nodes = [];
  const links = [];
  let leaf = 0;
  const walk = (n, depth, parent) => {
    const node = { ...n, depth };
    nodes.push(node);
    if (parent) links.push({ from: parent, to: node });
    if (n.children?.length) {
      const kids = n.children.map((c) => walk(c, depth + 1, node));
      node.y = (kids[0].y + kids[kids.length - 1].y) / 2;
    } else { node.y = leaf * ROW; leaf += 1; }
    node.x = depth * COL;
    return node;
  };
  walk(root, 0, null);
  return { nodes, links, height: leaf * ROW };
}

export default function MockLotTree() {
  const { nodes, links, height } = useMemo(() => layout(TREE), []);
  const [selected, setSelected] = useState('root');
  const clip = `card${useId().replace(/[^a-zA-Z0-9]/g, '')}`;
  const node = nodes.find((n) => n.id === selected);
  // 연결선: 같은 굵기 · 직각 + 둥근 모서리 (부모 가운데 → 세로 줄기 → 자식 가운데). 고른 카드까지 가는 길만 빨강
  const path = useMemo(() => {
    const on = new Set();
    let cur = nodes.find((n) => n.id === selected);
    while (cur) { on.add(cur.id); const up = links.find((l) => l.to === cur); cur = up?.from; }
    return on;
  }, [nodes, links, selected]);
  const ribbons = useMemo(() => links.map(({ from, to }) => {
    const R = 10;
    const x1 = from.x + CW, y1 = from.y + CH / 2, x2 = to.x, y2 = to.y + CH / 2, xm = x1 + (x2 - x1) / 2;
    const dy = y2 - y1, r = Math.min(R, Math.abs(dy) / 2), dir = Math.sign(dy);
    const d = Math.abs(dy) < 0.5 ? `M${x1},${y1} H${x2}`
      : `M${x1},${y1} H${xm - r} Q${xm},${y1} ${xm},${y1 + dir * r} V${y2 - dir * r} Q${xm},${y2} ${xm + r},${y2} H${x2}`;
    return { id: to.id, d, on: path.has(to.id) && path.has(from.id) };
  }), [links, path]);
  const w = Math.max(...nodes.map((n) => n.x)) + CW + PAD * 2;
  const h = height + PAD * 2;

  return <div className={classes.layoutWide}>
    <div className={classes.panel}>
      <div className={classes.panelTitle}>
        <span>SPHC 2.3 × 1219 코일 · 로트 IN2026112000012-01</span>
        <div className={classes.search}><input defaultValue="IN2026112000012" aria-label="로트 · 전표번호" /><button type="button" className={classes.ghost}>찾기</button></div>
      </div>
      <div className={classes.kpis4} style={{ marginBottom: 14 }}>
        <div className={classes.kpi}><div className={classes.kpiLabel}>들어온 중량</div><div className={classes.kpiValue}>12,400<small>kg</small></div></div>
        <div className={classes.kpi}><div className={classes.kpiLabel}>판매 (반품 뺀)</div><div className={`${classes.kpiValue} ${classes.kpiRed}`}>6,000<small>kg</small></div></div>
        <div className={classes.kpi}><div className={classes.kpiLabel}>남은 재고 (3곳)</div><div className={`${classes.kpiValue} ${classes.kpiGreen}`}>6,340<small>kg</small></div></div>
        <div className={classes.kpi}><div className={classes.kpiLabel}>지금까지 판매이익</div><div className={classes.kpiValue}>1,947,576<small>원</small></div></div>
      </div>
      <div className={classes.treeWrap}>
        <svg className={classes.treeSvg} width="100%" viewBox={`0 0 ${w} ${h}`}>
          <defs><clipPath id={clip}><rect width={CW} height={CH} rx={7} /></clipPath></defs>
          <g transform={`translate(${PAD},${PAD})`}>
            {ribbons.filter((r) => !r.on).map(({ id, d }) => <path key={id} d={d} fill="none" stroke="#c3cad4" strokeWidth={1.5} />)}
            {ribbons.filter((r) => r.on).map(({ id, d }) => <path key={id} d={d} fill="none" stroke="#e0434b" strokeWidth={2} />)}
            {nodes.map((n) => <g key={n.id} transform={`translate(${n.x},${n.y})`} className={`${classes.node} ${selected === n.id ? classes.nodeOn : ''}`} onClick={() => setSelected(n.id)}>
              <rect className={classes.cardBg} width={CW} height={CH} rx={7} />
              <rect width={4} height={CH} fill={TYPE[n.type]} clipPath={`url(#${clip})`} />
              <text x={14} y={18} className={classes.nodeType} fill={TYPE[n.type]}>{n.type}</text>
              <text x={CW - 10} y={18} textAnchor="end" className={classes.nodeNo}>{n.no}</text>
              <text x={14} y={39} className={classes.nodeMain}>{n.title}</text>
              <text x={14} y={58} className={classes.nodeSub}>{fmt(n.weight)} kg{n.cost ? ` · 원가 ${fmt(n.cost)}` : ''}</text>
              <rect className={classes.cardLine} x={0.5} y={0.5} width={CW - 1} height={CH - 1} rx={6.5} />
            </g>)}
          </g>
        </svg>
      </div>
      <div className={classes.legend} style={{ marginTop: 10 }}>
        {Object.entries(TYPE).map(([k, c]) => <span key={k}><span className={classes.dot} style={{ background: c }} />{k}</span>)}
        <span style={{ marginLeft: 'auto' }}>빨간 선 = 원코일에서 고른 카드까지 · 카드를 누르면 원가 계산이 오른쪽에 나옵니다</span>
      </div>
    </div>

    <div className={classes.panel}>
      <div className={classes.panelTitle}><span><span className={classes.typeTag} style={{ background: TYPE[node.type] }}>{node.type}</span> {node.title}</span></div>
      <dl className={classes.dl}>
        <dt>전표 · 위치</dt><dd>{node.no}</dd>
        {node.date && <><dt>일자</dt><dd>{node.date}</dd></>}
        {node.who && <><dt>거래처</dt><dd>{node.who}</dd></>}
        {node.place && <><dt>창고</dt><dd>{node.place}</dd></>}
        <dt>중량</dt><dd>{fmt(node.weight)} kg <span style={{ color: '#888', fontWeight: 500 }}>(원코일의 {((node.weight / TREE.weight) * 100).toFixed(1)}%)</span></dd>
        <dt>원가</dt><dd>{node.cost ? `${fmt(node.cost)} 원` : '-'}</dd>
        {node.cost > 0 && node.type !== '가공' && <><dt>kg당 원가</dt><dd>{fmt(node.cost / node.weight)} 원</dd></>}
        {node.sales && <><dt>매출</dt><dd>{fmt(node.sales)} 원</dd><dt>이익</dt><dd style={{ color: '#16a34a' }}>{fmt(node.sales - node.cost)} 원</dd></>}
      </dl>
      <div className={classes.formula}>
        <div style={{ marginBottom: 4, color: '#666', fontWeight: 700 }}>원가는 이렇게 나왔습니다</div>
        {node.formula.map((line) => <div key={line} dangerouslySetInnerHTML={{ __html: line }} />)}
      </div>
      <button type="button" className={classes.primary} style={{ background: '#334155' }}>이 전표 열기</button>
      <div className={classes.note}>실제 기능에서는 삭제 불가 배지의 "막는 전표"와 같은 연결 정보로 이 그림을 그립니다.</div>
    </div>
  </div>;
}
