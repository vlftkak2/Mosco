// 대시보드 월별 차트: 판매중량 · 매출이익(권한이 없으면 매출) 묶음 막대 (단위가 달라 각자 눈금, 왼쪽 눈금은 금액).
// 조회한 마지막 달(당월)은 빨강 계열 + 바탕 강조. 색은 CSS 변수(HomeDashboard.module.css) → 라이트 / 다크가 바로 바뀐다.
// 직접 그린 SVG (차트 라이브러리 없음): 칸 크기만 재서 그린다.
import { memo, useLayoutEffect, useRef, useState } from 'react';
import classes from '../../styles/pages/HomeDashboard.module.css';

const niceMax = (max) => {
  if (!(max > 0)) return 1;
  const power = 10 ** Math.floor(Math.log10(max));
  for (const step of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (step * power >= max * 1.12) return step * power;
  return 10 * power;
};
// 위만 둥근 막대
const barPath = (x, y, w, base) => {
  const r = Math.min(4, (base - y) / 2);
  if (r <= 0) return '';
  return `M${x},${base}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${base}Z`;
};

const HomeMonthlyChart = memo(function HomeMonthlyChart({ data, showProfit, compact, won, kgWeight, pctText }) {
  const boxRef = useRef(null);
  const tipRef = useRef(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [hover, setHover] = useState(null);
  const [tipPos, setTipPos] = useState(null);
  useLayoutEffect(() => {
    const box = boxRef.current;
    if (!box) return undefined;
    const measure = () => setSize({ w: box.clientWidth, h: box.clientHeight });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => observer.disconnect();
  }, []);

  const W = size.w;
  const H = size.h;
  const L = 52; const R = 8; const T = 18; const B = 30;
  const chartW = Math.max(W - L - R, 0);
  const chartH = Math.max(H - T - B, 0);
  const base = T + chartH;
  const amountOf = (row) => (showProfit ? row.profit : row.sales);
  const maxAmount = niceMax(Math.max(0, ...data.map(amountOf)));
  const maxWeight = niceMax(Math.max(0, ...data.map((row) => row.weight)));
  const n = data.length;
  const slot = n ? chartW / n : 0;
  const barW = Math.min(22, slot * 0.3);
  const gap = 4;
  const last = n - 1;
  const yAmount = (value) => base - (chartH * Math.max(value, 0)) / maxAmount;
  const yWeight = (value) => base - (chartH * Math.max(value, 0)) / maxWeight;

  // 툴팁: 막대 위 · 칸 안에서 벗어나지 않게
  useLayoutEffect(() => {
    if (hover === null || !tipRef.current) { setTipPos(null); return; }
    const row = data[hover];
    if (!row) return;
    const cx = L + slot * hover + slot / 2;
    const tw = tipRef.current.offsetWidth;
    const th = tipRef.current.offsetHeight;
    const top = Math.min(yWeight(row.weight), yAmount(amountOf(row)));
    setTipPos({ left: Math.max(tw / 2 + 8, Math.min(W - tw / 2 - 8, cx)), top: Math.max(th + 12, top) });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hover, W, H, data]);

  const amountLabel = showProfit ? '매출이익' : '매출';
  const hoverRow = hover !== null ? data[hover] : null;
  return <div ref={boxRef} className={classes.chartBox}>
    {W > 0 && H > 0 && n > 0 && <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className={classes.chartSvg} role="img" aria-label={`월별 판매중량 · ${amountLabel}`}>
      {[0, 1, 2, 3, 4].map((i) => {
        const y = base - (chartH * i) / 4;
        return <g key={i}>
          <line x1={L} x2={W - R} y1={y} y2={y} className={classes.gridLine} />
          <text x={L - 10} y={y + 4} textAnchor="end" className={classes.axisText}>{i === 0 ? '0' : compact((maxAmount * i) / 4)}</text>
        </g>;
      })}
      {/* 당월 바탕 */}
      {(() => {
        const row = data[last];
        const top = Math.max(T - 10, Math.min(yWeight(row.weight), yAmount(amountOf(row))) - 34);
        return <rect x={L + slot * last + slot * 0.08} y={top} width={slot * 0.84} height={base + B - 2 - top} rx={8} className={classes.currentBg} />;
      })()}
      {data.map((row, index) => {
        const cx = L + slot * index + slot / 2;
        const current = index === last;
        const dim = hover !== null && hover !== index;
        return <g key={row.month} className={classes.barGroup} style={dim ? { opacity: 0.4 } : undefined}>
          <path d={barPath(cx - barW - gap / 2, yWeight(row.weight), barW, base)} className={current ? classes.barWeightCurrent : classes.barWeight} />
          <path d={barPath(cx + gap / 2, yAmount(amountOf(row)), barW, base)} className={current ? classes.barAmountCurrent : classes.barAmount} />
          <text x={cx} y={H - 10} textAnchor="middle" className={current ? classes.axisTextCurrent : classes.axisText}>{current ? `${row.name}(당월)` : row.name}</text>
        </g>;
      })}
      {data.map((row, index) => <rect key={row.month} x={L + slot * index} y={T} width={slot} height={chartH} fill="transparent"
        onMouseEnter={() => setHover(index)} onMouseLeave={() => setHover((value) => (value === index ? null : value))} />)}
    </svg>}
    {hoverRow && <div ref={tipRef} className={classes.chartTip}
      style={tipPos ? { left: tipPos.left, top: tipPos.top, opacity: 1 } : { left: 0, top: 0, opacity: 0 }}>
      <b>{hoverRow.month}</b>
      <div className={classes.tipRow}><span><i className={hover === last ? classes.keyWeightCurrent : classes.keyWeight} />판매중량</span><span>{kgWeight(hoverRow.weight)}</span></div>
      <div className={classes.tipRow}><span><i className={hover === last ? classes.keyAmountCurrent : classes.keyAmount} />{amountLabel}</span><span>{won(amountOf(hoverRow))}</span></div>
      {showProfit && <>
        <hr />
        <div className={`${classes.tipRow} ${classes.tipSub}`}><span>매출</span><span>{won(hoverRow.sales)}</span></div>
        <div className={`${classes.tipRow} ${classes.tipSub}`}><span>마진율</span><span>{pctText(hoverRow.margin)}</span></div>
      </>}
    </div>}
  </div>;
});

export default HomeMonthlyChart;
