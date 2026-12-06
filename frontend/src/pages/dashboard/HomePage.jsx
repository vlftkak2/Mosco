// 대시보드 (메뉴: HOME) - 실제 전표 기준.
// 숫자는 각 전용 화면과 같은 계산 (backend/services/dashboard/HomeOverview.py):
//   매출 · 매출이익 · 월별 추이 = 매출이익 현황, 미수금 = 거래처 잔액 현황, 매입 = 매입 전표 공급가액,
//   장기재고 = 현재고의 입고일 · 기초재고일부터 오늘까지 경과일.
// 매출이익 · 미수금은 그 메뉴 권한이 있는 사용자에게만 보인다.
import { memo, useCallback, useContext, useDeferredValue, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { useNavigate } from 'react-router-dom';
import { Loader } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import {
  IconBox, IconChartBar, IconChevronRight, IconCloud, IconCloudFog,
  IconCloudRain, IconCloudStorm, IconCoins, IconExternalLink, IconNews, IconSearch, IconShoppingCart, IconSnowflake,
  IconSun, IconSunHigh, IconTrendingUp,
} from '@tabler/icons-react';
import { CustomerPicker, DashboardHeader, KpiCard, KpiGrid, PeriodFilter, PillNote, TrendPill, krw, krwBig, money, useCustomerPicker } from '../../components/common/DashboardKit';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import usePageReactivated from '../../components/common/usePageReactivated';
import { MenuAccessContext } from '../../components/layout/MainLayout';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import searchClasses from '../../styles/pages/InboundSearch.module.css';
import classes from '../../styles/pages/HomeDashboard.module.css';
import { apiErrorMessage } from '../../utils/apiError';
import HomeMonthlyChart from './HomeMonthlyChart';

// 요약 카드 색 (요약 카드는 공통 부품 그대로) · 차트 · 장기재고 색은 HomeDashboard.module.css 변수 (라이트 / 다크)
// 카드별 색 (매출 파랑 · 매입 초록 · 매출이익 남색 · 미수금 빨강 · 현재고 주황) — 값은 HomeDashboard.module.css 의 --hd-k-* (라이트 / 다크)
const cardPalette = (name) => ({ color: `var(--hd-k-${name})`, tint: `var(--hd-k-${name}-bg)`, soft: `var(--hd-k-${name}-bg)` });
const KPI_COLOR = { sales: cardPalette('blue'), purchase: cardPalette('green'), profit: cardPalette('indigo'), recv: cardPalette('red'), stock: cardPalette('amber') };
const AGING_TONE = { m3: 'age1', m6: 'age2', m9: 'age3', y1: 'age4', over1: 'ageHot', unknown: 'ageUnknown' };

const pad = (value) => String(value).padStart(2, '0');
const toDate = (date) => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
const thisMonth = () => { const now = new Date(); return { date_from: toDate(new Date(now.getFullYear(), now.getMonth(), 1)), date_to: toDate(now) }; };
const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
const toNumber = (value) => Number(value || 0);
const won = (value) => `${Math.round(toNumber(value)).toLocaleString('ko-KR')}원`;
const compact = (value) => {
  const number = toNumber(value);
  const abs = Math.abs(number);
  if (abs >= 100000000) return `${(number / 100000000).toLocaleString('ko-KR', { maximumFractionDigits: 1 })}억`;
  if (abs >= 10000) return `${Math.round(number / 10000).toLocaleString('ko-KR')}만`;
  return Math.round(number).toLocaleString('ko-KR');
};
// 대시보드 중량은 소수점 없이 반올림 (한눈에 보기 쉽게 · 정확한 값은 각 메뉴)
const kgWeight = (kg) => `${Math.round(toNumber(kg)).toLocaleString('ko-KR')}kg`;
const kgText = (kg) => Math.round(toNumber(kg)).toLocaleString('ko-KR');
const pctText = (value) => (value === null || value === undefined ? '–' : `${toNumber(value).toFixed(1)}%`);
const dateText = (value) => String(value || '').slice(0, 10);
const shortDate = (value) => dateText(value).slice(5).replace('-', '.');
const monthLabel = (month) => `${Number(String(month).slice(5, 7))}월`;
const ageText = (days) => (days >= 365 ? `${(days / 365).toFixed(1)}년` : `${Math.round(days / 30)}개월`);
// 두께 · 폭 · 길이 한 칸씩 (0 이나 빈 값은 '-')
const specNum = (value) => (toNumber(value) > 0 ? toNumber(value).toLocaleString('ko-KR', { maximumFractionDigits: 3 }) : '-');

// 전월 같은 기간 대비 알약 (공통 부품) · unit '%p' 이면 마진율처럼 %p 차이
const Trend = ({ unit = '%', ...props }) => (unit === '%p'
  ? <TrendPill {...props} colored mode="point" note="" emptyText="전월 실적 없음" />
  : <TrendPill {...props} colored mode="rate" note="" emptyText="전월 실적 없음" />);
const Kpi = ({ tone, ...props }) => <KpiCard palette={KPI_COLOR[tone]} {...props} />;

// 카드: 제목(또는 탭) · 오른쪽 동작 · 본문
function Card({ title, sub, head, action, children, className = '' }) {
  return <section className={`${classes.card} ${className}`}>
    <div className={classes.cardHead}>
      {head || <div className={classes.cardTitleWrap}><div className={classes.cardTitle}>{title}</div>{sub && <div className={classes.cardSub}>{sub}</div>}</div>}
      {action && <div className={classes.cardAction}>{action}</div>}
    </div>
    {children}
  </section>;
}
const Empty = ({ loading, text = '데이터가 없습니다.' }) => <div className={classes.empty}>{loading ? <Loader size="sm" color="red" /> : text}</div>;
// 메뉴 권한이 없는 항목: 서버가 그 항목을 보내지 않는다 (매출 · 매입 · 현재고 · 매출이익 · 미수금 각각)
const NO_ACCESS_TEXT = '이 항목을 볼 수 있는 메뉴 권한이 없습니다.';
const MoreLink = ({ onClick, children = '전체보기' }) => (onClick
  ? <button type="button" className={classes.moreLink} onClick={onClick}>{children}<IconChevronRight size={13} /></button> : null);
// 최근 매입 / 매출 전표 (전표 한 장 = 한 줄)
function RecentTable({ rows, kind, loading }) {
  if (!rows.length) return <Empty loading={loading} text="조회기간에 전표가 없습니다." />;
  return <div className={classes.tableScroll}>
    <table className={classes.table}>
      <colgroup><col style={{ width: 58 }} /><col style={{ width: '20%' }} /><col /><col style={{ width: 44 }} /><col style={{ width: 60 }} /><col style={{ width: 60 }} /><col style={{ width: 68 }} /><col style={{ width: 100 }} /></colgroup>
      <thead><tr><th>일자</th><th>거래처</th><th>품명</th><th className={classes.num}>두께</th><th className={classes.num}>폭</th><th className={classes.num}>길이</th><th className={classes.num}>중량(kg)</th><th className={classes.num}>{kind === 'in' ? '매입' : '매출'}금액</th></tr></thead>
      <tbody>{rows.map((row) => <tr key={row.receiptno} title={row.is_return ? `${row.receiptno} (${kind === 'in' ? '매입' : '매출'}반품)` : row.receiptno}>
        <td className={classes.dim}>{shortDate(row.receptdate)}</td>
        <td className={classes.strong} title={row.customname || ''}>{row.customname || '-'}</td>
        <td title={row.itemname || ''}>{row.is_return && <span className={classes.returnTag}>반품</span>}{row.itemname || '-'}{row.line_count > 1 && <span className={classes.more}>외 {row.line_count - 1}건</span>}</td>
        <td className={classes.num}>{specNum(row.thickness)}</td>
        <td className={classes.num}>{specNum(row.width)}</td>
        <td className={classes.num}>{specNum(row.length)}</td>
        <td className={classes.num}>{kgText(row.weight)}</td>
        <td className={`${classes.num} ${classes.strong}`} title={won(row.amount)}>{krw(row.amount)}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

// 최근 매입 / 최근 매출 카드 (검색은 이 카드 안에서만 · 거래처 · 품명 · 두께 · 폭 · 길이 · 전표번호)
const TradeCard = memo(function TradeCard({ title, kind, rows, loading, onMore, denied = false }) {
  const [keyword, setKeyword] = useState('');
  const query = useDeferredValue(keyword.trim().toLocaleLowerCase());   // 입력칸은 바로, 표는 한 박자 뒤 (빠르게 쳐도 끊기지 않게)
  const shown = useMemo(() => (query
    ? (rows || []).filter((row) => [row.receiptno, row.customname, row.itemname, row.thickness, row.width, row.length].some((value) => String(value || '').toLocaleLowerCase().includes(query)))
    : (rows || [])), [rows, query]);
  if (denied) return <Card title={title}><Empty text={NO_ACCESS_TEXT} /></Card>;
  return <Card title={title} action={<>
    <label className={classes.search}><IconSearch size={14} />
      <input placeholder="거래처, 품명, 두께-폭-길이, 전표번호 검색" value={keyword} onChange={(event) => setKeyword(event.currentTarget.value)} aria-label={`${title} 검색`} />
    </label>
    <MoreLink onClick={onMore} />
  </>}>
    {shown.length || !query ? <RecentTable kind={kind} rows={shown} loading={loading} /> : <Empty text="검색 결과가 없습니다." />}
  </Card>;
});

// 오래된 재고 (1년 넘은 재고 · 오래된 순)
function OldStockTable({ rows, loading }) {
  if (!rows?.length) return <Empty loading={loading} text="1년 넘은 재고가 없습니다." />;
  return <div className={classes.tableScroll}>
    <table className={classes.table}>
      <colgroup><col style={{ width: 138 }} /><col style={{ width: 50 }} /><col /><col style={{ width: 44 }} /><col style={{ width: 56 }} /><col style={{ width: 56 }} /><col style={{ width: 76 }} /><col style={{ width: 76 }} /></colgroup>
      <thead><tr><th>입고일</th><th className={classes.num}>경과</th><th>품명</th><th className={classes.num}>두께</th><th className={classes.num}>폭</th><th className={classes.num}>길이</th><th>창고</th><th className={classes.num}>중량(kg)</th></tr></thead>
      <tbody>{rows.map((row, index) => <tr key={index}>
        <td className={classes.dim}>{dateText(row.agedate)}{row.kind === 'OPENING' && <span className={classes.kindTag}>기초</span>}</td>
        <td className={`${classes.num} ${classes.strong} ${row.days >= 1096 ? classes.oldText : ''}`}>{ageText(row.days)}</td>
        <td title={row.itemname || ''}>{row.itemname || '-'}</td>
        <td className={classes.num}>{specNum(row.thickness)}</td>
        <td className={classes.num}>{specNum(row.width)}</td>
        <td className={classes.num}>{specNum(row.length)}</td>
        <td className={classes.dim}>{row.warehousecodename || '-'}</td>
        <td className={`${classes.num} ${classes.strong}`}>{kgText(row.weight)}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

// 장기재고: 경과 기간별 비율 막대 + 구간별 중량 · 비율 · 금액
function StockAging({ stock }) {
  const total = toNumber(stock.total_weight);
  if (!total) return <Empty text="남은 재고가 없습니다." />;
  const parts = stock.buckets.filter((row) => toNumber(row.weight) > 0);
  return <div className={classes.aging}>
    <div className={classes.agingHead}>
      <div><span className={classes.agingBig}>{((toNumber(stock.long_weight) / total) * 100).toFixed(1)}%</span><span className={classes.agingBigLabel}>1년 넘은 재고 비중</span></div>
      <div className={classes.agingTotals}>총 재고 <b>{kgWeight(total)}</b> · 재고금액 <b title={won(stock.total_amount)}>{krw(stock.total_amount)}</b></div>
    </div>
    <div className={classes.agingBar} role="img" aria-label="재고 경과 기간 비율">
      {parts.map((row) => {
        const share = (toNumber(row.weight) / total) * 100;
        return <div key={row.key} className={`${classes.agingPart} ${classes[AGING_TONE[row.key]] || ''}`} style={{ flexGrow: share }} title={`${row.label} ${kgWeight(row.weight)} (${share.toFixed(1)}%)`}>
          {share >= 10 && `${share.toFixed(0)}%`}
        </div>;
      })}
    </div>
    <div className={classes.agingLegend}>
      {stock.buckets.map((row) => <div key={row.key} className={`${classes.agingRow} ${row.key === 'over1' ? classes.agingHotRow : ''}`}>
        <span className={classes.agingName}><i className={`${classes.agingDot} ${classes[AGING_TONE[row.key]] || ''}`} />{row.label}</span>
        <span className={classes.agingWeight}>{kgWeight(row.weight)}</span>
        <span className={classes.agingPct}>{((toNumber(row.weight) / total) * 100).toFixed(1)}%</span>
        <span className={classes.agingAmount} title={won(row.amount)}>{krw(row.amount)}</span>
      </div>)}
    </div>
  </div>;
}

// 오늘: 시계 (1초마다, 이 칸만 다시 그림)
function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const hours = now.getHours();
  return <div className={classes.clock}>
    <span className={classes.clockAmpm}>{hours < 12 ? '오전' : '오후'}</span>
    <span className={classes.clockTime}>{(hours % 12) || 12}:{pad(now.getMinutes())}<small>{pad(now.getSeconds())}</small></span>
    <span className={classes.clockDate}>{now.toLocaleDateString('ko-KR', { month: 'long', day: 'numeric', weekday: 'long' })}</span>
  </div>;
}

const WEATHER_ICON_PROPS = { size: 30, stroke: 2, className: classes.weatherIcon };
const weatherIcon = (condition = '') => {
  if (condition.includes('뇌우')) return <IconCloudStorm {...WEATHER_ICON_PROPS} />;
  if (condition.includes('눈')) return <IconSnowflake {...WEATHER_ICON_PROPS} />;
  if (condition.includes('비') || condition.includes('소나기')) return <IconCloudRain {...WEATHER_ICON_PROPS} />;
  if (condition.includes('안개')) return <IconCloudFog {...WEATHER_ICON_PROPS} />;
  if (condition.includes('흐림') || condition.includes('구름')) return <IconCloud {...WEATHER_ICON_PROPS} />;
  if (condition === '맑음') return <IconSunHigh {...WEATHER_ICON_PROPS} />;
  return <IconSun {...WEATHER_ICON_PROPS} />;
};
const agoText = (value) => {
  const time = new Date(value).getTime();
  if (!Number.isFinite(time)) return '';
  const minutes = Math.max(Math.round((Date.now() - time) / 60000), 0);
  if (minutes < 60) return `${minutes || 1}분 전`;
  if (minutes < 60 * 24) return `${Math.round(minutes / 60)}시간 전`;
  return `${Math.round(minutes / (60 * 24))}일 전`;
};

// 오늘: 시계 · 서울 날씨 · 철강 이슈 (서버가 30분씩 캐시, 외부 연결이 안 되면 그 칸만 비움)
function TodayPanel() {
  const [today, setToday] = useState(null);
  const [failed, setFailed] = useState(false);
  const [refresh, setRefresh] = useState(0);
  // 탭에 돌아오면 다시 받아온다 (서버 캐시라 빠름)
  usePageReactivated(() => setRefresh((value) => value + 1));
  useEffect(() => {
    let alive = true;
    const fetchToday = () => axios.get('/api/dashboard/today', authConfig())
      .then((response) => { if (alive) { setToday(response.data); setFailed(false); } })
      .catch(() => { if (alive) setFailed(true); });
    void fetchToday();
    const timer = window.setInterval(() => { void fetchToday(); }, 30 * 60 * 1000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [refresh]);

  const weather = today?.weather;
  const news = (today?.news || []).slice(0, 5);
  return <section className={`${classes.card} ${classes.todayCard}`}>
    <div className={classes.todayTop}>
      <Clock />
      <div className={classes.weather}>
        {weather ? <>
          <div className={classes.weatherMain}>{weatherIcon(weather.condition)}<span>{weather.temperature}°</span></div>
          <span className={classes.weatherCondition}>{weather.location} · {weather.condition}</span>
          <span className={classes.weatherMeta}>최고 <b className={classes.high}>{weather.todayHigh}°</b> · 최저 <b className={classes.low}>{weather.todayLow}°</b><br />
            강수 {weather.rainProbability ?? 0}% · 습도 {weather.humidity ?? '–'}%</span>
        </> : <span className={classes.weatherMeta}>{failed || today ? '날씨 정보를 불러오지 못했습니다' : '날씨 불러오는 중…'}</span>}
      </div>
    </div>
    <div className={classes.newsHead}><IconNews size={16} stroke={2} />철강 이슈</div>
    <div className={classes.newsList}>
      {news.length ? news.map((item, index) => <a key={item.url} className={classes.newsItem} href={item.url} target="_blank" rel="noopener noreferrer">
        <span className={classes.newsRank}>{index + 1}</span>
        <span className={classes.newsBody}>
          <span className={classes.newsText}>{item.title}</span>
          <span className={classes.newsMeta}>{item.source}{item.published_at ? ` · ${agoText(item.published_at)}` : ''}</span>
        </span>
        <IconExternalLink size={14} className={classes.newsLink} />
      </a>) : <div className={classes.newsEmpty}>{today || failed ? '지금은 철강 기사를 불러올 수 없습니다.' : <Loader size="sm" color="red" />}</div>}
    </div>
  </section>;
}

export default function HomePage() {
  const navigate = useNavigate();
  const access = useContext(MenuAccessContext);
  const canOpen = useCallback((menuid) => (access.companyid === '001' && access.authority === 'MASTER') || (access.menuids || []).includes(menuid), [access]);
  const go = useCallback((menuid, path) => (canOpen(menuid) ? () => navigate(path) : undefined), [canOpen, navigate]);

  const [inputs, setInputs] = useState(thisMonth);
  const [period, setPeriod] = useState(thisMonth);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const requestId = useRef(0);
  const picker = useCustomerPicker('/api/dashboard/customers');

  const load = useCallback(async (requested) => {
    const id = ++requestId.current;
    setLoading(true);
    try {
      const params = { date_from: requested.date_from, date_to: requested.date_to, customcode: requested.customer?.ckey || undefined };
      const response = await axios.get('/api/dashboard/overview', { ...authConfig(), params });
      if (id === requestId.current) setData(response.data);
    } catch (error) {
      if (id === requestId.current) notifications.show({ title: '대시보드 조회 실패', message: apiErrorMessage(error, '대시보드를 불러오지 못했습니다.'), color: 'red' });
    } finally {
      if (id === requestId.current) setLoading(false);
    }
  }, []);
  useEffect(() => { void load(period); }, [load, period]);
  // 탭에 돌아오면 지금 조건 그대로 다시 불러온다 (다른 화면에서 전표가 바뀌었을 수 있음)
  usePageReactivated(() => { void load(period); });

  // 조회: 기간 + 거래처 (같은 조건이어도 새로 불러온다)
  const apply = useCallback((range, customer) => {
    if (!range.date_from || !range.date_to || range.date_from > range.date_to) {
      notifications.show({ title: '조회 조건 확인', message: '기간을 올바르게 입력해 주세요.', color: 'orange' });
      return;
    }
    setInputs({ date_from: range.date_from, date_to: range.date_to });
    setPeriod({ date_from: range.date_from, date_to: range.date_to, customer: customer || null });
  }, []);
  const search = useCallback(async () => {
    const result = await picker.resolve();
    if (result.ok) apply(inputs, result.customer);
  }, [picker, inputs, apply]);
  const pickCustomer = useCallback((item) => { picker.choose(item); apply(inputs, item); }, [picker, inputs, apply]);
  const clearCustomer = useCallback(() => {
    picker.clear();
    if (period.customer) apply(inputs, null);
    picker.inputRef.current?.focus();
  }, [picker, period.customer, inputs, apply]);
  useErpPageRibbon({ onSearch: search, useSaveColor: false });

  const sales = data?.sales;
  const purchase = data?.purchase;
  const profit = data?.profit;
  const balance = data?.balance;
  const stock = data?.stock;

  const monthly = useMemo(() => (sales?.trend || []).map((row, index) => {
    const p = profit?.trend?.[index];
    const total = toNumber(row.sales);
    const profitAmount = toNumber(p?.profit);
    return {
      name: monthLabel(row.month), month: row.month, sales: total, weight: toNumber(row.weight),
      profit: profitAmount, cost: toNumber(p?.cost), margin: p?.margin_rate,
      // 쌓은 막대: 이익이 손실이면 매출 전체를 비용으로 그린다
      profitPart: Math.max(profitAmount, 0), costPart: Math.max(total - Math.max(profitAmount, 0), 0),
      label: total > 0 ? compact(total) : '',
    };
  }), [sales, profit]);

  const moreInbound = useMemo(() => go('INBOUND_SEARCH', '/InboundSearchPage'), [go]);
  const moreOutbound = useMemo(() => go('OUTBOUND_SEARCH', '/OutboundSearchPage'), [go]);

  // 카드 마우스 올림: 숫자 구성 (각 메뉴와 같은 기준) — 다섯 창 같은 틀
  //  계산 줄 → '=' 합계(카드 색) → 참고 숫자 2칸 → 안내 · 금액은 '3억 9,269만원' 꼴, 마우스를 올리면 원 단위 (money)
  const breakdowns = {};
  if (data) {
    if (sales) breakdowns.sales = { title: '매출 구성', rows: [
      { op: '', label: '판매', hint: '매출 품목 공급가 − 매출반품', ...money(sales.total.sales_goods) },
      { op: '+', label: '매출비용', hint: '매출처가 부담한 기타비용', ...money(sales.total.sales_plus) },
      { op: '=', label: '매출', ...money(sales.total.sales), strong: true },
    ], facts: [
      { label: '판매중량', value: kgWeight(sales.total.weight) },
      { label: '매출 전표', value: `${toNumber(sales.total.slips).toLocaleString('ko-KR')}장` },
    ], note: '부가세 제외 · 누르면 매출현황' };
    // 카드 금액(매입)에는 기타비용이 빠져 있다 → 계산 줄로 이어서 '기타비용 포함 매입'까지 보여 준다 (12/06, 서버 조회 추가 없음)
    if (purchase) breakdowns.purchase = { title: '매입 구성', rows: [
      { op: '', label: '매입 공급가', hint: '매입 품목 공급가', ...money(purchase.total.gross_amount ?? purchase.total.amount) },
      { op: '−', label: '매입반품', hint: `${toNumber(purchase.total.return?.count)}장 · 반품한 날 기준`, ...money(purchase.total.return?.amount) },
      { op: '=', label: '매입', hint: '카드 금액', ...money(purchase.total.amount), strong: true },
      { op: '+', label: '매입 기타비용', hint: `운반비 등 ${toNumber(purchase.total.expense?.count)}건`, ...money(purchase.total.expense?.amount) },
      { op: '=', label: '기타비용 포함 매입', ...money(toNumber(purchase.total.amount) + toNumber(purchase.total.expense?.amount)) },
    ], facts: [
      { label: '매입중량', value: kgWeight(purchase.total.weight) },
      { label: '매입 전표', value: `${toNumber(purchase.total.count).toLocaleString('ko-KR')}장` },
    ], note: '부가세 제외 · 기타비용은 재고 원가에 들어갑니다 · 누르면 매입현황' };
    if (profit) {
      const costParts = [['매입', profit.total.purchase_amt], ['매입비용', profit.total.purchase_cost], ['가공비', profit.total.process_amt], ['원재료비', profit.total.material_amt]]
        .filter(([, amount]) => toNumber(amount)).map(([label, amount]) => `${label} ${krw(amount)}`);
      breakdowns.profit = { title: '매출이익 계산', rows: [
        { op: '', label: '매출', ...money(profit.total.sales) },
        { op: '−', label: '매출원가', hint: costParts.length ? costParts.join(' + ') : '매입 + 매입비용 + 가공비 + 원재료비', ...money(profit.total.cost_of_goods) },
        { op: '−', label: '판매비용', hint: '회사가 부담한 매출 기타비용', ...money(profit.total.selling_cost) },
        { op: '=', label: '매출이익', ...money(profit.total.profit), strong: true },
      ], facts: [
        { label: '매출이익률', value: pctText(profit.total.margin_rate) },
        { label: 'KG당 이익', value: toNumber(sales?.total.weight) > 0 ? `${Math.round(toNumber(profit.total.profit) / toNumber(sales.total.weight)).toLocaleString('ko-KR')}원` : '–' },
      ], note: '누르면 매출이익요약' };
    }
    if (balance) breakdowns.recv = { title: '미수금 구성', basis: '오늘 기준', rows: [
      ...(balance.aging || []).filter((row) => toNumber(row.amount)).map((row) => ({ op: '·', label: row.label, ...money(row.amount) })),
      { op: '=', label: '미수금', hint: `거래처 ${toNumber(balance.receivable_customers)}곳`, ...money(balance.receivable), strong: true },
    ], facts: [
      { label: '30일 넘은 미수금', ...(toNumber(balance.late) > 0 ? money(balance.late) : { value: '없음' }), warn: toNumber(balance.late) > 0 },
      { label: '미지급금', ...money(balance.payable) },
      ...(toNumber(balance.advance_amount) ? [{ label: `선수금 ${toNumber(balance.advance_count)}곳 (별도)`, ...money(balance.advance_amount) }] : []),
    ], note: '매출한 날부터 지난 기간 · 공급가 기준 · 누르면 채권채무요약' };
    if (stock) breakdowns.stock = { title: '현재고 구성', basis: '오늘 기준', rows: [
      ...(stock.buckets || []).filter((row) => toNumber(row.weight)).map((row) => ({ op: '·', label: row.label, hint: krw(row.amount), exact: won(row.amount), value: kgWeight(row.weight) })),
      { op: '=', label: '재고 중량', hint: `${toNumber(stock.lots).toLocaleString('ko-KR')}개 로트`, value: kgWeight(stock.total_weight), strong: true },
    ], facts: [
      { label: '재고금액 (남은 원가)', ...money(stock.total_amount) },
      { label: '1년 넘은 재고', value: kgWeight(stock.long_weight), warn: toNumber(stock.long_weight) > 0 },
    ], note: '입고일(원전표)부터 지난 기간 · 누르면 현재고' };
  }

  const kpis = [];
  if (data) {
    if (sales) kpis.push({ key: 'sales', tone: 'sales', icon: IconChartBar, label: '매출', value: krwBig(sales.total.sales),
      trend: <Trend current={sales.total.sales} previous={sales.prev.sales} />,
      stats: [{ label: '판매중량', value: kgWeight(sales.total.weight) }, { label: '매출 전표', value: `${toNumber(sales.total.slips)}장` }],
      onClick: go('OUTBOUND_SEARCH', '/OutboundSearchPage') });
    if (purchase) kpis.push({ key: 'purchase', tone: 'purchase', icon: IconShoppingCart, label: '매입', value: krwBig(purchase.total.amount),
      trend: <Trend current={purchase.total.amount} previous={purchase.prev.amount} neutral />,
      stats: [{ label: '매입중량', value: kgWeight(purchase.total.weight) }, { label: '매입 전표', value: `${toNumber(purchase.total.count)}장` }],
      onClick: go('INBOUND_SEARCH', '/InboundSearchPage') });
    if (profit) kpis.push({ key: 'profit', tone: 'profit', icon: IconTrendingUp, label: '매출이익', value: krwBig(profit.total.profit),
      trend: <Trend current={profit.total.profit} previous={profit.prev.profit} />,
      stats: [{ label: '매출이익률', value: pctText(profit.total.margin_rate) }, { label: 'KG당 이익', value: toNumber(sales.total.weight) > 0 ? `${Math.round(toNumber(profit.total.profit) / toNumber(sales.total.weight)).toLocaleString('ko-KR')}원` : '–' }],
      onClick: go('GROSS_PROFIT_DASHBOARD', '/GrossProfitDashboard') });
    if (balance) kpis.push({ key: 'recv', tone: 'recv', icon: IconCoins, label: '미수금', basis: '오늘 기준', value: krwBig(balance.receivable),
      trend: <PillNote>거래처 {balance.receivable_customers}곳</PillNote>,
      stats: [{ label: '30일 넘은 미수금', value: toNumber(balance.late) > 0 ? krw(balance.late) : '없음', warn: toNumber(balance.late) > 0, cardColor: true }, { label: '미지급금', value: krw(balance.payable) }],
      onClick: go('CUSTOMER_BALANCE_DASHBOARD', '/CustomerBalanceDashboard') });
    if (stock) kpis.push({ key: 'stock', tone: 'stock', icon: IconBox, label: '현재고', basis: period.customer ? '오늘 기준 · 이 거래처 매입분' : '오늘 기준', value: Math.round(toNumber(stock.total_weight)).toLocaleString('ko-KR'), unit: 'kg',
      trend: <PillNote>재고금액 {krw(stock.total_amount)}</PillNote>,
      stats: [{ label: '1년 넘은 재고', value: kgWeight(stock.long_weight), warn: toNumber(stock.long_weight) > 0, cardColor: true }, { label: '장기재고 비중', value: toNumber(stock.total_weight) ? `${((toNumber(stock.long_weight) / toNumber(stock.total_weight)) * 100).toFixed(1)}%` : '–' }],
      onClick: go('STOCK_CURRENT', '/CurrentStockPage') });
  }


  return (
    <div className={`${simpleTheme.simple} ${simpleTheme.kpiColor} ${sharedClasses.pageShell} ${searchClasses.page} ${classes.page}`}>
      <DashboardHeader title="대시보드" note="증감은 전월 같은 기간 대비">
        <PeriodFilter value={inputs} onChange={setInputs} onSearch={() => { void search(); }} loading={loading}>
          <CustomerPicker picker={picker} onPick={pickCustomer} onClear={clearCustomer} onEnter={() => { void search(); }} />
        </PeriodFilter>
      </DashboardHeader>

      <div className={classes.scroll}>
        {data ? (kpis.length ? <KpiGrid count={kpis.length} flat>
          {kpis.map(({ key, ...kpi }) => <Kpi key={key} breakdown={breakdowns[key]} {...kpi} />)}
        </KpiGrid> : <Empty text="대시보드에서 볼 수 있는 항목이 없습니다. 필요한 메뉴 권한은 관리자에게 요청해 주세요." />) : <Empty loading={loading} />}

        <div className={classes.row2_1}>
          <Card title={profit ? '월별 판매중량 · 매출이익' : '월별 판매중량 · 매출'} sub={`최근 12개월 · 눈금 ${profit ? '매출이익' : '매출'} 기준`} className={classes.chartCard}
            action={<MoreLink onClick={go('GROSS_PROFIT_DASHBOARD', '/GrossProfitDashboard')}>매출이익요약</MoreLink>}>
            {data && !sales ? <Empty text={NO_ACCESS_TEXT} /> : data ? <>
              <div className={classes.chartLegend}>
                <span><i className={classes.keyWeight} />판매중량</span>
                <span><i className={classes.keyAmount} />{profit ? '매출이익' : '매출'}</span>
                <span><i className={classes.keyAmountCurrent} />당월</span>
              </div>
              <HomeMonthlyChart data={monthly} showProfit={Boolean(profit)} compact={compact} won={krw} kgWeight={kgWeight} pctText={pctText} />
            </> : <Empty loading={loading} />}
          </Card>
          <TodayPanel />
        </div>

        <div className={classes.row1_1}>
          <Card title="장기재고" sub="오늘 기준 · 입고 후 지난 기간" action={<MoreLink onClick={go('STOCK_CURRENT', '/CurrentStockPage')}>현재고현황</MoreLink>}>
            {stock ? <StockAging stock={stock} /> : <Empty loading={loading} text={data ? NO_ACCESS_TEXT : undefined} />}
          </Card>
          <Card title="오래된 재고" sub="1년 넘은 재고 · 오래된 순" action={<MoreLink onClick={go('STOCK_CURRENT', '/CurrentStockPage')}>현재고현황</MoreLink>}>
            {data && !stock ? <Empty text={NO_ACCESS_TEXT} /> : <OldStockTable rows={stock?.oldest} loading={loading} />}
          </Card>
        </div>

        <div className={classes.row1_1}>
          <TradeCard title="최근 매입" kind="in" rows={data?.recent_inbound} loading={loading} onMore={moreInbound} denied={Boolean(data) && !purchase} />
          <TradeCard title="최근 매출" kind="out" rows={data?.recent_outbound} loading={loading} onMore={moreOutbound} denied={Boolean(data) && !sales} />
        </div>
      </div>
    </div>
  );
}
