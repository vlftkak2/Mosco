import { useContext, useLayoutEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  IconAdjustments, IconArrowsExchange, IconBook, IconBuilding, IconBuildingSkyscraper, IconBuildingStore, IconCalendarCheck, IconCalendarCog,
  IconCash, IconChartBar, IconChartLine, IconChecklist, IconClipboardList, IconCoin, IconCut, IconFileInvoice, IconFilePencil, IconFileSearch,
  IconFileText, IconHistory, IconId, IconInbox, IconListDetails, IconLock, IconLockAccess, IconPackageImport, IconPackages, IconReceipt,
  IconReportAnalytics, IconReportSearch, IconRoute, IconScale, IconScan, IconShieldCheck, IconSparkles, IconTags, IconTool, IconTruckDelivery,
  IconTruckLoading, IconUsers,
} from '@tabler/icons-react';
import { MENU_INDEX, MenuAccessContext } from '../../components/layout/MainLayout';
import { PROCESS_FLOWS, defaultFlowKey } from '../../components/common/processFlows';
import { preloadPage } from '../../utils/pagePreload';
import search from '../../styles/pages/InboundSearch.module.css';
import classes from '../../styles/pages/ProcessMap.module.css';

const lower = (path) => String(path || '').split(/[?#]/)[0].replace(/\/+$/, '').toLowerCase();

// 화면마다 그림 (흐름도 노드 · 조회 목록)
const ICONS = {
  '/customerpage': IconBuildingStore, '/itemmasterpage': IconTags, '/codemasterpage': IconListDetails, '/stockstandpage': IconPackageImport,
  '/inboundregisterpage': IconTruckDelivery, '/inboundsearchpage': IconReportSearch, '/currentstockpage': IconPackages,
  '/outboundregisterpage': IconTruckLoading, '/outboundsearchpage': IconReportSearch, '/grossprofit': IconChartLine, '/grossprofitdashboard': IconChartBar,
  '/aiorderpage': IconScan, '/aiordermanage': IconClipboardList, '/aiorderoptimization': IconCut, '/itemprocessregister': IconTool,
  '/itemprocesssearch': IconFileSearch, '/itemprocessmaster': IconAdjustments, '/iniopstockpage': IconHistory, '/inoutmoveregister': IconArrowsExchange,
  '/inoutmovesearch': IconFileSearch, '/receiptpayment': IconCash, '/receiptpaymentsearch': IconReportSearch, '/instrumentstatus': IconReceipt,
  '/customerledger': IconScale, '/customerbalancedashboard': IconReportAnalytics, '/monthclose': IconLock,
  '/userinfo': IconId, '/leavesetting': IconCalendarCog, '/leavestatus': IconCalendarCheck, '/payrollentry': IconCoin, '/payrollledger': IconBook,
  '/mypayroll': IconFileInvoice, '/eapproval': IconFilePencil, '/eapprovaldrafts': IconFileText, '/eapprovalinbox': IconInbox, '/eapprovaldone': IconChecklist,
  '/eapprovalmine': IconChecklist, '/eapprovalform': IconRoute, '/eapprovalformmanage': IconFileText, '/workplace': IconBuilding, '/controlmanagement': IconShieldCheck,
  '/company': IconBuildingSkyscraper, '/user': IconUsers, '/usermenu': IconLockAccess, '/licenserevenue': IconChartBar,
  '/sharedstock': IconPackages, '/aicost': IconSparkles,
};
const iconFor = (path) => ICONS[lower(path)] || IconFileText;

// 흐름도 배치 (px)
const TILE = 56;          // 그림 타일
const ROW_H = 164;        // 줄 간격
const PAD_TOP = 34;       // 위 여백 (업무 이름 알약 자리)
const PAD_X = 16;
const COL_MIN = 136;
const LANE_H = TILE + 58 + 44;   // 줄 띠 높이 (타일 + 이름 · 설명 + 위아래 여백)
const COL_MAX = 250;

// 꺾인 선을 둥근 모서리 경로로 (길이 0 인 마디는 건너뛴다)
function roundedPath(points, radius = 8) {
  const pts = points.filter((point, index) => index === 0 || Math.hypot(point[0] - points[index - 1][0], point[1] - points[index - 1][1]) > 0.5);
  if (pts.length < 2) return '';
  let d = `M${pts[0][0]},${pts[0][1]}`;
  for (let index = 1; index < pts.length - 1; index += 1) {
    const [px, py] = pts[index - 1];
    const [cx, cy] = pts[index];
    const [nx, ny] = pts[index + 1];
    const r = Math.min(radius, Math.hypot(cx - px, cy - py) / 2, Math.hypot(nx - cx, ny - cy) / 2);
    const ax = cx - Math.sign(cx - px) * r; const ay = cy - Math.sign(cy - py) * r;
    const bx = cx + Math.sign(nx - cx) * r; const by = cy + Math.sign(ny - cy) * r;
    d += ` L${ax},${ay} Q${cx},${cy} ${bx},${by}`;
  }
  const last = pts[pts.length - 1];
  return `${d} L${last[0]},${last[1]}`;
}

// 선 그리기: 오른쪽으로 나가서 받는 칸 바로 앞 기둥(bend)에서 꺾어 들어간다.
//  기둥은 늘 두 칸 사이 정가운데 → 선 길이가 어디서나 같다.
//  여러 곳에서 한 화면으로 모이면 → 기둥에서 합쳐 화살표 하나(줄기)로 들어가고, 합치는 곳에 점.
//  한 화면에서 여러 곳으로 나가면 → 줄기 하나로 나가 기둥에서 갈라지고, 갈라지는 곳에 점.
//  같은 칸이면 위아래 선.
function buildLines(edges, colW, hover) {
  const half = TILE / 2;
  const cross = edges.filter((edge) => edge.from.c !== edge.to.c);
  const incoming = new Map(); const outgoing = new Map();
  cross.forEach((edge) => {
    incoming.set(edge.to.id, [...(incoming.get(edge.to.id) || []), edge]);
    outgoing.set(edge.from.id, [...(outgoing.get(edge.from.id) || []), edge]);
  });
  const isHot = (edge) => Boolean(hover) && (edge.from.id === hover || edge.to.id === hover);
  const paths = []; const dots = []; const labels = [];

  edges.forEach((edge) => {
    const { from, to } = edge;
    const hot = isHot(edge);
    if (from.c === to.c) {
      const down = to.y > from.y;
      const y1 = down ? from.y + half + from.textH + 6 : from.y - half - 8;
      const y2 = down ? to.y - half - 10 : to.y + half + to.textH + 8;
      paths.push({ key: edge.key, d: `M${from.x},${y1} L${to.x},${y2}`, hot, dashed: edge.dashed, arrow: true });
      if (edge.label) labels.push({ key: edge.key, x: from.x + 9, y: (y1 + y2) / 2 + 4, anchor: 'start', text: edge.label, hot });
      return;
    }
    const x1 = from.x + half + 8;
    const x2 = to.x - half - 10;
    const bend = to.x - colW / 2;   // 꺾는 기둥 = 두 칸 사이 정가운데 → 모이는 쪽 · 갈라지는 쪽 길이가 같다
    const outs = outgoing.get(from.id) || [];
    const ins = incoming.get(to.id) || [];
    const outGrouped = outs.length > 1 && outs.every((other) => other.to.c === to.c);
    const inGrouped = ins.length > 1;
    const straight = Math.abs(from.y - to.y) < 1 && !outGrouped && !inGrouped;
    if (straight) {
      paths.push({ key: edge.key, d: `M${x1},${from.y} L${x2},${to.y}`, hot, dashed: edge.dashed, arrow: true });
      if (edge.label) labels.push({ key: edge.key, x: (x1 + x2) / 2, y: from.y - 8, anchor: 'middle', text: edge.label, hot });
      return;
    }
    const points = [[x1, from.y], [bend, from.y], [bend, to.y], [x2, to.y]];
    if (outGrouped) points.shift();
    if (inGrouped) points.pop();
    paths.push({ key: edge.key, d: roundedPath(points), hot, dashed: edge.dashed, arrow: !inGrouped });
    if (edge.label) {
      const pos = outGrouped
        ? (Math.abs(from.y - to.y) < 1 ? { x: (x1 + bend) / 2, y: from.y - 8, anchor: 'middle' } : { x: bend - 9, y: to.y + 4, anchor: 'end' })
        : bend - x1 > 70 ? { x: (x1 + bend) / 2, y: from.y - 8, anchor: 'middle' } : { x: (bend + x2) / 2, y: to.y - 8, anchor: 'middle' };
      labels.push({ key: edge.key, ...pos, text: edge.label, hot });
    }
  });
  // 갈라지는 줄기 · 모이는 줄기 (한 번씩)
  outgoing.forEach((outs, id) => {
    if (outs.length < 2 || !outs.every((other) => other.to.c === outs[0].to.c)) return;
    const { from } = outs[0];
    const bend = outs[0].to.x - colW / 2;
    const hot = outs.some(isHot);
    paths.push({ key: `${id}>stem`, d: `M${from.x + half + 8},${from.y} L${bend},${from.y}`, hot, arrow: false });
    dots.push({ key: `${id}>dot`, x: bend, y: from.y, hot });
  });
  incoming.forEach((ins, id) => {
    if (ins.length < 2) return;
    const { to } = ins[0];
    const x2 = to.x - half - 10;
    const hot = ins.some(isHot);
    const bend = to.x - colW / 2;
    paths.push({ key: `${id}<trunk`, d: `M${bend},${to.y} L${x2},${to.y}`, hot, arrow: true });
    dots.push({ key: `${id}<dot`, x: bend, y: to.y, hot });
  });
  // 빨간(강조) 선이 위로 오게
  paths.sort((a, b) => Number(a.hot) - Number(b.hot));
  return { paths, dots, labels };
}

// 업무 흐름 (영림원 프로세스 맵처럼, 우리 ERP 색 · 모양으로): 그림 노드 + 선 + 아래 조회 · 분석 화면.
//  열기: 왼쪽 메뉴 소제목 · 화면 경로 줄의 '업무 흐름' 링크 → /ProcessMap?flow=가공&from=/AIOrderOptimization
//  노드를 누르면 그 화면 탭이 열린다. 권한 없는 메뉴는 흐리게 · 누를 수 없음. 다른 업무 화면은 동그라미(연계 업무).
export default function ProcessMap() {
  const navigate = useNavigate();
  const location = useLocation();
  const { visiblePaths } = useContext(MenuAccessContext);
  const params = new URLSearchParams(location.search);
  const fromPath = lower(params.get('from'));
  const [tab, setTab] = useState(() => defaultFlowKey(params.get('flow')));
  const [hover, setHover] = useState(null);
  const canvasRef = useRef(null);
  const [width, setWidth] = useState(1200);

  useLayoutEffect(() => {
    const element = canvasRef.current;
    if (!element) return undefined;
    const observer = new ResizeObserver(([entry]) => { if (entry.contentRect.width > 0) setWidth(Math.round(entry.contentRect.width)); });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const canOpen = (path) => Boolean(visiblePaths?.has(lower(path)));
  // 열 수 있는 화면이 하나도 없는 업무는 탭에서 뺀다 (전체는 늘)
  const flows = PROCESS_FLOWS.filter((flow) => flow.key === '전체'
    || [...flow.nodes.map(([id]) => id.split('#')[0]), ...flow.views].some(canOpen));
  const flow = flows.find((item) => item.key === tab) || flows[0];
  const isOverview = flow.key === '전체';

  // 배치 계산
  const cols = Math.max(...flow.nodes.map(([, c]) => c)) + 1;
  const rows = Math.max(...flow.nodes.map(([, , r]) => r)) + 1;
  // 중심 화면(core)이 있으면 그 칸을 가운데(위 업무 알약 바로 아래)에 둔다. 없으면 전체를 가운데로.
  const coreC = flow.core ? flow.nodes.find(([id]) => id === flow.core)?.[1] : undefined;
  const reach = coreC === undefined ? cols / 2 : Math.max(coreC, cols - 1 - coreC) + 0.5;   // 가운데에서 양끝까지 칸 수
  const colW = Math.max(COL_MIN, Math.min(COL_MAX, (width / 2 - PAD_X) / reach));
  const canvasW = Math.max(width, reach * 2 * colW + PAD_X * 2);
  const offsetX = coreC === undefined ? (canvasW - colW * cols) / 2 : canvasW / 2 - (coreC + 0.5) * colW;
  const lanes = flow.lanes || [];
  const padTop = lanes.length ? 52 : PAD_TOP;
  const nodes = flow.nodes
    .map(([id, c, r, desc]) => {
      const path = id.split('#')[0];
      const menu = MENU_INDEX.get(lower(path));
      if (!menu) return null;
      return {
        id, path, c, r, desc, menu,
        x: offsetX + c * colW + colW / 2,
        y: padTop + r * ROW_H + TILE / 2,
        textH: (desc ? 58 : 26) + (canOpen(path) ? 0 : 18),   // 권한 없음 줄만큼 더 (위아래 선이 글자와 겹치지 않게)
        linked: !isOverview && menu.group !== flow.key,   // 다른 업무 화면 = 연계 업무
        allowed: canOpen(path),
        wasHere: lower(path) === fromPath,
      };
    })
    .filter(Boolean);
  const byId = new Map(nodes.map((node) => [node.id, node]));
  // 아래 여백: 맨 아래 노드의 글자 끝(또는 줄 띠 끝) + 24px — 아래 '조회 · 분석' 칸과 늘 같은 간격
  const nodeBottom = Math.max(...nodes.map((node) => node.y + TILE / 2 + 10 + node.textH));
  const laneBottom = lanes.length ? Math.max(...lanes.map(([, r]) => padTop + r * ROW_H - 26 + LANE_H)) : 0;
  const canvasH = Math.max(nodeBottom, laneBottom) + 24;
  const edges = flow.edges
    .map(([fromId, toId, label, opts]) => {
      const from = byId.get(fromId);
      const to = byId.get(toId);
      if (!from || !to) return null;
      return { key: `${fromId}>${toId}`, from, to, label, dashed: Boolean(opts?.dashed) };
    })
    .filter(Boolean);
  const lines = buildLines(edges, colW, hover);
  const views = flow.views.map((path) => ({ path, menu: MENU_INDEX.get(lower(path)) })).filter((item) => item.menu);

  const open = (path) => { if (canOpen(path)) navigate(path); };

  return <div className={`${search.page} ${classes.page}`}>
    <nav aria-label="현재 위치" className={search.pageBreadcrumb}>
      <div className={search.breadcrumbTrail} style={{ display: 'flex', gap: 7, alignItems: 'center' }}>
        <span className={search.breadcrumbParent}>업무 흐름</span>
        <span className={search.breadcrumbChevron}>›</span>
        <span className={search.breadcrumbCurrent}>{flow.key}</span>
      </div>
    </nav>

    <div className={classes.scroll}>
      {/* 머리: 제목 · 요약 · 업무 탭 */}
      <section className={classes.hero}>
        <div className={classes.heroText}>
          <span className={classes.eyebrow}>PROCESS MAP</span>
          <h2>{flow.title}</h2>
          <p>{flow.summary}</p>
        </div>
        <div className={classes.seg} role="tablist" aria-label="업무">
          {flows.map((item) => <button key={item.key} type="button" role="tab" aria-selected={item.key === flow.key}
            className={item.key === flow.key ? classes.segOn : ''} onClick={() => { setTab(item.key); setHover(null); }}>{item.key}</button>)}
        </div>
      </section>

      {/* 흐름도 */}
      <section className={classes.frame} aria-label={flow.title}>
        <span className={classes.framePill}>{isOverview ? '전체 업무' : `${flow.key} 업무`}</span>
        <div className={classes.canvasWrap} ref={canvasRef}>
          <div className={classes.canvas} style={{ width: canvasW, height: canvasH }}>
            <svg className={classes.edges} width={canvasW} height={canvasH} aria-hidden="true">
              <defs>
                <marker id="pm-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                  <path d="M0,0 L10,5 L0,10 z" className={classes.arrowHead} />
                </marker>
                <marker id="pm-arrow-hot" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                  <path d="M0,0 L10,5 L0,10 z" className={classes.arrowHeadHot} />
                </marker>
              </defs>
              {/* 줄 띠 (AI 가공 / 수기 가공 등) */}
              {lanes.map(([label, r]) => {
                const top = padTop + r * ROW_H - 26;
                return <g key={label}>
                  <rect x={10} y={top} width={canvasW - 20} height={LANE_H} rx={12} className={classes.laneBand} />
                  <text x={26} y={top + 20} className={classes.laneLabel}>{label}</text>
                </g>;
              })}
              {lines.paths.map((line) => <path key={line.key} d={line.d} fill="none"
                markerEnd={line.arrow ? `url(#${line.hot ? 'pm-arrow-hot' : 'pm-arrow'})` : undefined}
                className={`${classes.edge} ${line.dashed ? classes.edgeDashed : ''} ${line.hot ? classes.edgeHot : ''}`} />)}
              {lines.dots.map((dot) => <circle key={dot.key} cx={dot.x} cy={dot.y} r={3.5} className={dot.hot ? classes.dotHot : classes.dot} />)}
              {lines.labels.map((label) => <text key={`${label.key}-t`} x={label.x} y={label.y}
                textAnchor={label.anchor} className={`${classes.edgeLabel} ${label.hot ? classes.edgeLabelHot : ''}`}>{label.text}</text>)}
            </svg>
            {nodes.map((node) => {
              const Icon = iconFor(node.path);
              return <button key={node.id} type="button" disabled={!node.allowed}
                className={`${classes.node} ${node.linked ? classes.nodeLinked : ''} ${node.wasHere ? classes.nodeFrom : ''} ${node.allowed ? '' : classes.nodeOff}`}
                style={{ left: node.x - colW / 2, top: node.y - TILE / 2, width: colW }}
                title={node.allowed ? `${node.menu.label} 열기${node.linked ? ` (${node.menu.group} 업무)` : ''}` : '메뉴 권한이 없습니다'}
                onPointerEnter={() => { setHover(node.id); if (node.allowed) preloadPage(node.path); }}
                onPointerLeave={() => setHover(null)} onFocus={() => setHover(node.id)} onBlur={() => setHover(null)}
                onClick={() => open(node.path)}>
                <span className={classes.tile}>
                  <Icon size={26} stroke={1.7} />
                  {node.wasHere && <span className={classes.fromBadge}>보던 화면</span>}
                </span>
                <span className={classes.nodeName}>{node.menu.label}{node.menu.ai && <i className={classes.ai}>AI</i>}</span>
                {node.desc && <span className={classes.nodeDesc}>{node.desc}</span>}
                {!node.allowed && <span className={classes.nodeOffText}>권한 없음</span>}
              </button>;
            })}
          </div>
        </div>

        {/* 조회 · 분석 화면 */}
        {views.length > 0 && <div className={classes.views}>
          <div className={classes.viewsTitle}>조회 · 분석 화면</div>
          <div className={classes.viewsGrid}>
            {views.map(({ path, menu }) => {
              const Icon = iconFor(path);
              const allowed = canOpen(path);
              const wasHere = lower(path) === fromPath;
              return <button key={path} type="button" disabled={!allowed}
                className={`${classes.view} ${allowed ? '' : classes.viewOff} ${wasHere ? classes.viewFrom : ''}`}
                title={allowed ? `${menu.label} 열기` : '메뉴 권한이 없습니다'}
                onPointerEnter={allowed ? () => preloadPage(path) : undefined} onClick={() => open(path)}>
                <span className={classes.viewIcon}><Icon size={17} stroke={1.8} /></span>
                <span className={classes.viewName}>{menu.label}</span>
                {wasHere && <span className={classes.viewTag}>보던 화면</span>}
                {!allowed && <span className={classes.viewTagOff}>권한 없음</span>}
              </button>;
            })}
          </div>
        </div>}

        <div className={classes.legend}>
          <span><i className={classes.lgTile} />{isOverview ? '업무 화면' : '이 업무 화면'}</span>
          {!isOverview && <span><i className={classes.lgCircle} />다른 업무와 이어지는 화면</span>}
          {edges.some((edge) => edge.dashed) && <span><i className={classes.lgDash} />참고 관계</span>}
          <span className={classes.legendHint}>그림을 누르면 그 화면이 열립니다</span>
        </div>
      </section>

      {/* 알아두기 */}
      {flow.notes.length > 0 && <section className={classes.notes}>
        <h3>알아두기</h3>
        <ul>{flow.notes.map((note) => <li key={note}>{note}</li>)}</ul>
      </section>}
    </div>
  </div>;
}
