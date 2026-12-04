// MOCK: 출고 상차 시뮬레이션 (왼쪽 = 품목 · 차종 비교 · 결과, 오른쪽 = 3D)
import { Component, Suspense, lazy, useMemo, useState } from 'react';
import { notifications } from '@mantine/notifications';
import classes from './MockIdeas.module.css';
import { ITEMS, ORDER, TRUCKS, fmt, pack } from './mockTruckData';

const Truck3D = lazy(() => import('./MockTruck3D'));

class GLBoundary extends Component {
  constructor(props) { super(props); this.state = { failed: false }; }
  static getDerivedStateFromError() { return { failed: true }; }
  render() { return this.state.failed ? <div className={classes.glLoading}>3D 를 불러오지 못했습니다.</div> : this.props.children; }
}

export default function MockTruck() {
  const results = useMemo(() => Object.fromEntries(TRUCKS.map((t) => [t.key, pack(t)])), []);
  const best = TRUCKS.map((t) => results[t.key]).filter((r) => !r.cannot.length).sort((a, b) => a.cost - b.cost)[0]?.truck.key;
  const [key, setKey] = useState(best || '11');
  const result = results[key];
  const total = ITEMS.reduce((s, i) => s + i.qty * i.weight, 0);

  return <div className={classes.layout}>
    <div className={classes.panel}>
      <div className={classes.section}>
        <div className={classes.panelTitle}>출고 품목<span className={classes.panelMeta}>{ORDER.receiptno} · {ORDER.customer}</span></div>
        <table className={classes.table}>
          <thead><tr><th>품명</th><th className={classes.num}>수량</th><th className={classes.num}>중량(KG)</th></tr></thead>
          <tbody>
            {ITEMS.map((i) => <tr key={i.key}>
              <td><span className={classes.dot} style={{ background: i.color }} />{i.name}</td>
              <td className={classes.num}>{i.qty}</td>
              <td className={classes.num}>{fmt(i.qty * i.weight)}</td>
            </tr>)}
            <tr><td><b>합계</b></td><td className={classes.num}><b>{ITEMS.reduce((s, i) => s + i.qty, 0)}</b></td><td className={classes.num}><b>{fmt(total)}</b></td></tr>
          </tbody>
        </table>
      </div>

      <div className={classes.section}>
        <div className={classes.label}>차종별 비교 (줄을 누르면 3D 가 바뀝니다)</div>
        <table className={classes.table}>
          <thead><tr><th>차종</th><th className={classes.num}>대수</th><th className={classes.num}>운반비</th><th className={classes.num}>적재율</th></tr></thead>
          <tbody>
            {TRUCKS.map((t) => { const r = results[t.key]; return <tr key={t.key} className={`${classes.click} ${key === t.key ? classes.rowOn : ''}`} onClick={() => setKey(t.key)}>
              <td><b>{t.label}</b>{best === t.key && <span className={`${classes.pill} ${classes.pillGreen}`} style={{ marginLeft: 6 }}>추천</span>}</td>
              <td className={classes.num}>{r.cannot.length ? <span style={{ color: '#e0434b' }}>불가</span> : `${r.trucks.length}대`}</td>
              <td className={classes.num}>{r.cannot.length ? '-' : `${fmt(r.cost)}원`}</td>
              <td className={classes.num}>{r.cannot.length ? '-' : `${Math.round(r.fill * 100)}%`}</td>
            </tr>; })}
          </tbody>
        </table>
        {result.cannot.length > 0 && <div className={classes.warn}>
          {result.cannot.map((u) => <div key={u.id}>{u.name} {fmt(u.weight)}kg 은 {result.truck.label} 차 한도({fmt(result.truck.cap)}kg)를 넘어 실을 수 없습니다.</div>)}
        </div>}
      </div>

      <div className={classes.section}>
        <div className={classes.label}>차량별 적재 ({result.truck.label} · 한도 {fmt(result.truck.cap)}kg)</div>
        {result.trucks.map((t) => { const pct = t.weight / result.truck.cap; const front = Math.round((1 - t.cog) * 100);
          return <div key={t.no} style={{ marginBottom: 10 }}>
            <div className={classes.barRow}><span>{t.no}호차</span><div className={classes.bar}><i style={{ width: `${Math.min(100, pct * 100)}%`, background: pct > 0.95 ? '#e0434b' : '#64748b' }} /></div><b>{Math.round(pct * 100)}%</b></div>
            <div className={classes.barRow}><span style={{ color: '#888' }}>앞 / 뒤</span>
              <div className={classes.balance}><span style={{ flex: front, background: '#475569' }}>{front}%</span><span style={{ flex: 100 - front, background: '#a3b1c2' }}>{100 - front}%</span></div>
              <b style={{ color: Math.abs(front - 50) <= 10 ? '#16a34a' : '#e0434b', fontSize: 11.5 }}>{Math.abs(front - 50) <= 10 ? '균형 좋음' : '쏠림'}</b></div>
          </div>; })}
        <div className={classes.kpis}>
          <div className={classes.kpi}><div className={classes.kpiLabel}>필요 차량</div><div className={classes.kpiValue}>{result.trucks.length}<small>대</small></div></div>
          <div className={classes.kpi}><div className={classes.kpiLabel}>예상 운반비</div><div className={`${classes.kpiValue} ${classes.kpiRed}`}>{fmt(result.cost)}<small>원</small></div></div>
        </div>
        <button type="button" className={classes.primary}
          onClick={() => notifications.show({ color: 'gray', title: 'MOCK', message: `운반비 ${fmt(result.cost)}원을 매출전표 기타비용(운반비)에 넣는 버튼입니다. (예시 화면이라 저장되지 않습니다)` })}>
          운반비 기타비용에 넣기
        </button>
        <div className={classes.note}>무거운 짐을 짐칸 가운데(살짝 앞)로 모읍니다. 코일 지름 · 차량 치수는 예시 값입니다.</div>
      </div>
    </div>

    <div className={classes.panel}>
      <div className={classes.panelTitle}>상차 모습<span className={classes.panelMeta}>{result.truck.label} {result.trucks.length}대 · 도착지 {ORDER.dest}</span></div>
      <GLBoundary>
        <Suspense fallback={<div className={classes.glLoading}>3D 를 준비하고 있습니다…</div>}>
          <Truck3D result={result} />
        </Suspense>
      </GLBoundary>
    </div>
  </div>;
}
