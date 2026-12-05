import { useEffect, useMemo, useRef } from 'react';
import classes from '../../styles/pages/StockCostHistoryModal.module.css';

// 재고 원가 이력 > 로트 흐름 그림.
// 서버가 준 값(tree · 없으면 origin + steps)을 그대로 그림으로만 보여준다 — 새로 계산하지 않는다.
//  - 카드 = 로트(입고) 또는 끝 단계(매출 · 반품). 이동 · 가공은 카드 사이 선 위 이름표
//  - 맨 앞 로트(원 전표)에서 시작해 형제 가공품 · 다음 흐름까지. 지금 보는 재고까지 가는 길은 빨간 선
//  - 카드 · 이름표를 누르면 아래 표의 같은 줄로 (onPick · 표에 없는 다른 가지는 강조만)

const toNumber = (value) => { const number = Number(value); return Number.isFinite(number) ? number : 0; };
const num = (value) => toNumber(value).toLocaleString('ko-KR', { maximumFractionDigits: 2 });
const docNo = (no, line) => (no ? `${no}-${line}` : '');
const short = (text, max = 9) => { const value = String(text || ''); return value.length > max ? `${value.slice(0, max - 1)}…` : value; };

const KIND_COLOR = {
  IN: '#3b4a62', ST: '#3b4a62', MOVE_IN: '#0d9488', PROCESS_IN: '#d97706',
  OUT: '#e0434b', PROCESS_OUT: '#d97706', MOVE_OUT: '#0d9488', PUR_RET: '#7c6f9b', SAL_RET: '#8b5cf6',
};
const colorOf = (kind) => KIND_COLOR[kind] || '#98a1b0';
const EDGE_LABEL = { MOVE_OUT: '이동', PROCESS_OUT: '가공' };

export const flowKey = (prefix, receiptno, lineno) => `${prefix}:${receiptno}:${lineno}`;

const CW = 172, CH = 66, GAP = 108, ROW = 76, PAD = 10, MAX_ENDS = 6;
export const FLOW_NODE_LIMIT = 200;   // 서버 _FLOW_NODE_LIMIT 와 같게

// 예전 서버(tree 없음): 원가 구성 한 줄 + 지금 재고의 출고로 같은 모양을 만든다
function treeFromOrigin(origin, steps) {
  const lots = [];
  let via = null;
  origin.forEach((entry) => { if (entry.is_out) via = entry; else { lots.push({ entry, via }); via = null; } });
  let child = null;
  for (let i = lots.length - 1; i >= 0; i -= 1) {
    const node = { ...lots[i].entry, steps: [] };
    if (child) node.steps.push({ ...child.via, next: [child.node] });
    else node.steps = steps.map((step) => ({ ...step, next: [] }));
    child = { node, via: lots[i].via };
  }
  return child?.node || null;
}

// 나무 → 카드 위치 (잎을 위에서부터 한 줄씩, 부모는 자식들 가운데)
function layout(root) {
  const cards = [];
  const edges = [];
  const onPath = new Set();
  let row = 0;
  const markPath = (node) => {   // 지금 재고까지 가는 로트들
    if (node.is_this) { onPath.add(node); return true; }
    const hit = node.steps.some((step) => step.next.some((child) => markPath(child)));
    if (hit) onPath.add(node);
    return hit;
  };
  markPath(root);
  const place = (node, depth) => {
    const card = { type: 'lot', node, x: PAD + depth * (CW + GAP), key: flowKey('lot', node.receiptno, node.lineno) };
    cards.push(card);
    const nextX = PAD + (depth + 1) * (CW + GAP);
    const ends = node.steps.filter((step) => !step.next.length);
    const children = [];
    node.steps.forEach((step) => {
      if (step.next.length) step.next.forEach((child) => children.push({ card: place(child, depth + 1), via: step, path: onPath.has(child) && onPath.has(node) }));
    });
    ends.slice(0, MAX_ENDS).forEach((step) => {
      const end = { type: 'end', step, x: nextX, y: PAD + row * ROW, key: flowKey('step', step.receiptno, step.lineno) };
      row += 1;
      cards.push(end);
      children.push({ card: end, via: null, path: false });
    });
    if (ends.length > MAX_ENDS) {
      const more = { type: 'more', count: ends.length - MAX_ENDS, x: nextX, y: PAD + row * ROW, key: `more:${card.key}` };
      row += 1;
      cards.push(more);
      children.push({ card: more, via: null, path: false });
    }
    if (children.length) card.y = (children[0].card.y + children[children.length - 1].card.y) / 2;
    else { card.y = PAD + row * ROW; row += 1; }
    children.forEach(({ card: to, via, path }) => edges.push({ from: card, to, via, path }));
    return card;
  };
  place(root, 0);
  const width = Math.max(...cards.map((c) => c.x)) + CW + PAD;
  const height = Math.max(1, row) * ROW - (ROW - CH) + PAD * 2;
  return { cards, edges, width, height };
}

const elbow = (x1, y1, x2, y2) => {
  const xm = x1 + (x2 - x1) / 2, dy = y2 - y1, r = Math.min(8, Math.abs(dy) / 2), dir = Math.sign(dy);
  return Math.abs(dy) < 0.5 ? `M${x1},${y1} H${x2}`
    : `M${x1},${y1} H${xm - r} Q${xm},${y1} ${xm},${y1 + dir * r} V${y2 - dir * r} Q${xm},${y2} ${xm + r},${y2} H${x2}`;
};

export default function LotFlowDiagram({ tree, origin, steps, truncated, focusKey, onPick }) {
  const scrollRef = useRef(null);
  const svgRef = useRef(null);
  const model = useMemo(() => {
    const root = tree || treeFromOrigin(origin, steps);
    return root ? layout(root) : null;
  }, [tree, origin, steps]);

  // 처음 열 때 지금 재고 카드가 보이게 (가로로 길면 그 카드를 가운데로)
  useEffect(() => {
    const box = scrollRef.current, svg = svgRef.current;
    if (!box || !svg || !model) return;
    const target = model.cards.find((c) => c.type === 'lot' && c.node.is_this);
    if (!target) return;
    const scale = svg.getBoundingClientRect().width / model.width || 1;
    box.scrollLeft = Math.max(0, (target.x + CW / 2) * scale - box.clientWidth / 2);
  }, [model]);

  if (!model) return null;
  const { cards, edges, width, height } = model;

  const keyDown = (key) => (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onPick(key); } };
  const renderCard = (card) => {
    if (card.type === 'more') {
      return <g key={card.key} transform={`translate(${card.x},${card.y})`} className={classes.flowMore}>
        <rect width={CW} height={CH} rx={7} />
        <text x={CW / 2} y={CH / 2 + 4} textAnchor="middle">외 {card.count}건</text>
      </g>;
    }
    const isLot = card.type === 'lot';
    const item = isLot ? card.node : card.step;
    const isThis = isLot && item.is_this;
    const sign = isLot ? '' : (item.restore ? '+' : '−');
    const doc = docNo(item.receiptno, item.lineno);
    const sub = item.customname || '';
    return <g key={card.key} transform={`translate(${card.x},${card.y})`} role="button" tabIndex={0}
      className={`${classes.flowNode} ${focusKey === card.key ? classes.flowNodeOn : ''} ${isThis ? classes.flowNodeThis : ''}`}
      onClick={() => onPick(card.key)} onKeyDown={keyDown(card.key)}>
      <title>{`${item.kindname} ${doc}${sub ? ` · ${sub}` : ''}${isLot && item.warehousecodename ? ` · ${item.warehousecodename}` : ''}`}</title>
      <rect className={classes.flowCardBg} width={CW} height={CH} rx={7} />
      <text x={12} y={17} className={classes.flowKind} fill={colorOf(item.kind)}>{item.kindname}</text>
      {isThis ? <text x={CW - 9} y={17} textAnchor="end" className={classes.flowThis}>현재 재고</text>
        : sub && <text x={CW - 9} y={17} textAnchor="end" className={classes.flowCustom}>{short(sub)}</text>}
      <text x={12} y={35} className={classes.flowDoc}>{doc}</text>
      <text x={12} y={54} className={classes.flowSub}>{sign}{num(item.weight)} kg · {sign}{num(item.costamt)}원</text>
      <rect className={classes.flowCardLine} x={0.5} y={0.5} width={CW - 1} height={CH - 1} rx={6.5} />
    </g>;
  };

  return <>
    <div ref={scrollRef} className={classes.flowScroll}>
      {/* 창 폭에 맞춰 조금(최대 25%)까지 줄여 한 화면에 · 그보다 길면 가로 스크롤 */}
      <svg ref={svgRef} className={classes.flowSvg} width="100%" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="로트 흐름"
        style={{ maxWidth: width, minWidth: Math.round(width * 0.75) }}>
        {edges.filter((e) => !e.path).map((e) => <path key={`e-${e.to.key}`} className={classes.flowLine}
          d={elbow(e.from.x + CW, e.from.y + CH / 2, e.to.x, e.to.y + CH / 2)} />)}
        {edges.filter((e) => e.path).map((e) => <path key={`p-${e.to.key}`} className={classes.flowLinePath}
          d={elbow(e.from.x + CW, e.from.y + CH / 2, e.to.x, e.to.y + CH / 2)} />)}
        {/* 이동 · 가공 이름표 */}
        {edges.filter((e) => e.via).map((e) => {
          const outKey = flowKey('out', e.via.receiptno, e.via.lineno);
          // 곧은 선이면 카드 사이 한가운데, 꺾이면 꺾인 뒤 가로선(자식 쪽) 한가운데
          const straight = Math.abs(e.from.y - e.to.y) < 0.5;
          const chipX = straight ? e.to.x - GAP / 2 : e.to.x - GAP / 4;
          return <g key={`c-${e.to.key}`} transform={`translate(${chipX},${e.to.y + CH / 2})`} role="button" tabIndex={0}
            className={`${classes.flowChip} ${focusKey === outKey ? classes.flowChipOn : ''}`}
            onClick={() => onPick(outKey)} onKeyDown={keyDown(outKey)}>
            <title>{`${e.via.kindname} ${docNo(e.via.receiptno, e.via.lineno)} · ${num(e.via.weight)} kg`}</title>
            <rect x={-19} y={-10} width={38} height={20} rx={10} />
            <text y={4} textAnchor="middle">{EDGE_LABEL[e.via.kind] || e.via.kindname}</text>
          </g>;
        })}
        {cards.map(renderCard)}
      </svg>
    </div>
    {truncated && <p className={classes.flowNote}>흐름이 길어 앞쪽 {FLOW_NODE_LIMIT}개 로트까지만 그렸습니다. 나머지는 각 재고의 원가 이력에서 볼 수 있습니다.</p>}
  </>;
}
