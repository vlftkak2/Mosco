import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { createPortal } from 'react-dom';
import usePointerSort from './usePointerSort';
import { HoverCard } from '@mantine/core';
import {
  IconCheck, IconChevronDown, IconFolder, IconFolderOpen, IconGripVertical, IconLayoutSidebar, IconMoon, IconPencil, IconPlus, IconStar, IconStarFilled, IconSun, IconX,
} from '@tabler/icons-react';
import AIBotIcon from './AIBotIcon';
import NavIcon from './NavIcon';
import classes from '../../styles/layout/MainLayoutLink.module.css';
import { preloadPage } from '../../utils/pagePreload';

// 메뉴에 마우스를 올리거나 포커스하면 그 화면 코드를 미리 받는다 → 누르면 바로 열림
const preloadProps = (link) => (link ? { onPointerEnter: () => preloadPage(link), onFocus: () => preloadPage(link) } : {});

function normalizePath(path) {
  return path === '/' ? path : String(path || '').replace(/\/+$/, '').toLowerCase();
}

function itemContainsPath(item, pathname) {
  if (item.link && normalizePath(item.link) === normalizePath(pathname)) return true;
  return (item.links || []).some((child) => itemContainsPath(child, pathname));
}

const ICON_STROKE = 1.75;   // 시안 아이콘 선 굵기
const includesText = (value, query) => String(value || '').toLowerCase().includes(query);
// 메뉴 누르기: 화면이면 그 화면으로, 동작(action)이면 그 동작 (AI 업무비서 → 오른쪽 대화창 열기)
const openItem = (item, navigate) => {
  if (item.action === 'ai-assistant') { window.dispatchEvent(new Event('open-ai-assistant')); return; }
  if (item.link) navigate(item.link);
};

// 메뉴 트리를 거른다: 대메뉴 > 섹션 > 화면. 검색어가 대메뉴나 섹션 이름과 맞으면 그 아래 화면은 모두 남긴다.
function filterTree(items, query) {
  return items.map((group) => {
    if (!group.links) return !query || includesText(group.label, query) ? group : null;
    const groupHit = query && includesText(group.label, query);
    const sections = (group.links || []).map((section) => {
      if (!Array.isArray(section.links)) {
        return !query || groupHit || includesText(section.label, query) ? section : null;
      }
      const sectionHit = groupHit || (query && includesText(section.label, query));
      const links = section.links.filter((link) => !query || sectionHit || includesText(link.label, query));
      return links.length ? { ...section, links } : null;
    }).filter(Boolean);
    return sections.length ? { ...group, links: sections } : null;
  }).filter(Boolean);
}

// 대메뉴 아래 화면만 펼친다 (섹션이 있어도 한 줄로). 하위 없이 바로 열리는 대메뉴는 자기 자신.
const groupScreens = (group) => (group.links ? group.links.flatMap((item) => (Array.isArray(item.links) ? item.links : [item])) : [group]);
const canOpen = (item) => !item.disabled && Boolean(item.link || item.action);

// 헤더 검색칸에서 Enter: 왼쪽 검색 결과의 맨 위 화면 (열 수 있는 것만)
export function firstMenuMatch(items, query) {
  const q = query.trim().toLowerCase();
  return q ? filterTree(items, q).flatMap(groupScreens).find(canOpen) : undefined;
}

// 시안의 꺾인 선 (소제목 아래 화면 앞)
const Elbow = () => <svg className={classes.elbow} width={14} height={14} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={ICON_STROKE}
  strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M7 4v9a2 2 0 0 0 2 2h10" /></svg>;

// 화면 한 줄. lead: 이름 앞 그림 (꺾인 선 · 즐겨찾기 별)
function MenuRow({ item, pathname, navigate, lead = null }) {
  const active = Boolean(item.link) && normalizePath(item.link) === normalizePath(pathname);
  return (
    <button type="button" className={`${classes.sm} ${lead ? classes.smLead : ''} ${active ? classes.on : ''}`}
      aria-current={active ? 'page' : undefined} disabled={item.disabled || undefined} title={item.label}
      {...(item.disabled ? {} : preloadProps(item.link))} onClick={() => openItem(item, navigate)}>
      {lead}<span className={classes.nm}>{item.label}{item.plan && ' (예정)'}</span>
    </button>
  );
}

// 고른 대메뉴의 화면: AI 업무비서 버튼 · 소제목(누르면 접기/펼치기) · 화면
function GroupMenu({ group, closed, onToggle, pathname, navigate }) {
  if (!group.links) return <MenuRow item={group} pathname={pathname} navigate={navigate} />;
  return group.links.map((section) => {
    if (!Array.isArray(section.links)) {
      if (!section.assistant) return <MenuRow key={section.label} item={section} pathname={pathname} navigate={navigate} />;
      const active = normalizePath(section.link) === normalizePath(pathname);
      return (
        <button key={section.label} type="button" className={`${classes.aib} ${active ? classes.aibOn : ''}`} aria-current={active ? 'page' : undefined}
          {...preloadProps(section.link)} onClick={() => openItem(section, navigate)}>
          <AIBotIcon size={16} />{section.label}<IconChevronDown className={classes.aibGo} size={14} stroke={ICON_STROKE} />
        </button>
      );
    }
    const key = `${group.label}/${section.label}`;
    const open = !closed.has(key);
    const Folder = open ? IconFolderOpen : IconFolder;
    return (
      <div key={section.label}>
        <button type="button" className={classes.sec} aria-expanded={open} onClick={() => onToggle(key)}>
          <Folder size={16} stroke={ICON_STROKE} /><span className={classes.nm}>{section.label}</span>
          <IconChevronDown className={`${classes.chv} ${open ? classes.chvOpen : ''}`} size={14} stroke={ICON_STROKE} />
        </button>
        {open && section.links.map((link) => <MenuRow key={link.label} item={link} pathname={pathname} navigate={navigate} lead={<Elbow />} />)}
      </div>
    );
  });
}

// 즐겨찾기 추가: 열 수 있는 화면 전체에서 별을 눌러 넣고 뺀다
function FavoriteAdd({ items, favorites, onToggleFavorite }) {
  return (<>
    <div className={classes.hint}>별을 눌러 추가하거나 빼요.</div>
    {items.map((group) => {
      const screens = groupScreens(group).filter((item) => item.MenuID && canOpen(item));
      return screens.length > 0 && (
        <div key={group.label}>
          <div className={classes.ghd}>{group.label}</div>
          {screens.map((item) => {
            const on = favorites.has(item.MenuID);
            return <button key={item.MenuID} type="button" className={`${classes.sm} ${classes.smLead} ${on ? '' : classes.starOff}`} aria-pressed={on} title={item.label}
              onClick={() => onToggleFavorite(item.MenuID)}>
              {on ? <IconStarFilled className={classes.star} size={16} /> : <IconStar className={classes.star} size={16} stroke={ICON_STROKE} />}
              <span className={classes.nm}>{item.label}</span>
            </button>;
          })}
        </div>
      );
    })}
  </>);
}

// 즐겨찾기 편집: 줄을 끌거나 손잡이에서 Alt+↑/↓ 로 순서를 바꾸고 × 로 뺀다.
// 끄는 동안 원래 자리는 같은 크기의 빈 칸, 끄는 모습은 화면 위에 따로 띄운다 (탭 끌기와 같음).
function FavoriteEdit({ favoriteItems, onToggleFavorite, onReorder }) {
  const listRef = useRef(null);
  const allIds = favoriteItems.map((item) => item.MenuID);
  const sort = usePointerSort({ ids: allIds, axis: 'y', containerRef: listRef, onCommit: (order) => onReorder?.(order) });
  const byId = new Map(favoriteItems.map((item) => [item.MenuID, item]));
  const draggingItem = sort.draggingId ? byId.get(sort.draggingId) : null;
  const moveByKey = (event, id) => {
    if (!event.altKey || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return;
    event.preventDefault();
    const list = [...allIds];
    const index = list.indexOf(id);
    const target = index + (event.key === 'ArrowUp' ? -1 : 1);
    if (target < 0 || target >= list.length) return;
    [list[index], list[target]] = [list[target], list[index]];
    onReorder?.(list);
  };

  if (!favoriteItems.length) return <div className={classes.empty}>즐겨찾기한 메뉴가 없어요.</div>;
  return (<>
    <div className={classes.hint}>끌어서 순서를 바꾸고 ×로 빼요.</div>
    <div ref={listRef} onClickCapture={sort.onClickCapture}>
      {sort.order.map((id) => byId.get(id)).filter(Boolean).map((item) => (sort.draggingId === item.MenuID
        ? <div key={item.MenuID} data-sort-id={item.MenuID} className={classes.favPlaceholder} aria-hidden="true" />
        : (
          <div key={item.MenuID} data-sort-id={item.MenuID} className={`${classes.sm} ${classes.smLead} ${classes.ed}`} {...sort.handleProps(item.MenuID)}>
            <span className={classes.grip} tabIndex={0} role="button" title="끌어서 순서 변경 (Alt + ↑/↓)" aria-label={`${item.label} 순서 변경: Alt와 위/아래 방향키`}
              onKeyDown={(event) => moveByKey(event, item.MenuID)}><IconGripVertical size={16} stroke={ICON_STROKE} /></span>
            <span className={classes.nm}>{item.label}</span>
            <button type="button" className={classes.del} title="즐겨찾기에서 빼기" aria-label={`${item.label} 즐겨찾기에서 빼기`}
              onPointerDown={(event) => event.stopPropagation()} onClick={() => onToggleFavorite(item.MenuID)}><IconX size={14} stroke={ICON_STROKE} /></button>
          </div>
        )))}
    </div>
    {draggingItem && createPortal(<div className={`${classes.sm} ${classes.smLead} ${classes.ed} ${classes.favFlying}`} style={sort.overlayStyle} aria-hidden="true">
      <span className={classes.grip}><IconGripVertical size={16} stroke={ICON_STROKE} /></span>
      <span className={classes.nm}>{draggingItem.label}</span>
      <span className={classes.del}><IconX size={14} stroke={ICON_STROKE} /></span>
    </div>, document.body)}
  </>);
}

// 사이드바를 닫았을 때 아이콘에 마우스를 올리면 오른쪽에 뜨는 메뉴 (body 로 띄워 네비 밖으로 잘리지 않는다). blocks: 선으로 나눌 묶음
// 아이콘 줄 전체를 HoverCard.Group 으로 묶는다: 하나가 열린 채 옆 아이콘으로 옮기면 앞 메뉴는 바로 닫히고 새 메뉴는 바로 열린다.
// 나타나고 사라지는 효과는 0 — 효과가 있으면 옮길 때마다 두 메뉴가 겹쳐 흐려졌다 나타나 끊겨 보인다 (12/09)
function Fly({ target, blocks, navigate, pathname, emptyText }) {
  return (
    <HoverCard position="right-start" offset={14} withinPortal shadow="none" transitionProps={{ duration: 0 }}
      classNames={{ dropdown: classes.fly }}>
      <HoverCard.Target>{target}</HoverCard.Target>
      <HoverCard.Dropdown>
        {blocks.length ? blocks.map((rows, index) => (
          <div key={rows[0].link || rows[0].label} className={index ? classes.flyBlock : undefined}>
            {rows.map((item) => (
              <button key={item.MenuID || item.link} type="button"
                className={`${classes.flyItem} ${normalizePath(item.link) === normalizePath(pathname) ? classes.on : ''}`}
                {...preloadProps(item.link)} onClick={() => openItem(item, navigate)}>
                <span className={classes.nm}>{item.label}</span>
              </button>
            ))}
          </div>
        )) : <div className={classes.empty}>{emptyText}</div>}
      </HoverCard.Dropdown>
    </HoverCard>
  );
}
const flyBlocks = (group) => (group.links || [group]).map((item) => (item.links || [item]).filter(canOpen)).filter((rows) => rows.length);

// 라이트 / 다크 버튼 (헤더): 테마 상태를 이 버튼 혼자 가진다 (이 브라우저에 기억).
// <html data-steel-theme · data-mantine-color-scheme> 속성만 바꿔 CSS 로 색이 바뀐다 → 전환할 때 React 는 이 버튼만 다시 그림.
// (Mantine setColorScheme 은 열린 탭의 Mantine 부품을 전부 다시 그려 느리므로 쓰지 않는다)
const THEME_KEY = 'steel119-nav-theme';
export function ThemeSwitch({ className }) {
  const [theme, setTheme] = useState(() => {
    try { return localStorage.getItem(THEME_KEY) === 'dark' ? 'dark' : 'light'; } catch { return 'light'; }
  });
  useLayoutEffect(() => {
    const root = document.documentElement;
    root.dataset.steelTheme = theme;
    root.dataset.mantineColorScheme = theme;
    return () => { delete root.dataset.steelTheme; root.dataset.mantineColorScheme = 'light'; };   // 로그아웃 → 로그인 화면은 라이트
  }, [theme]);
  const toggle = () => setTheme((current) => {
    const next = current === 'dark' ? 'light' : 'dark';
    try { localStorage.setItem(THEME_KEY, next); } catch { /* 기억 못 해도 지금 화면은 바뀐다 */ }
    return next;
  });
  const ThemeIcon = theme === 'dark' ? IconMoon : IconSun;
  return (
    <button type="button" className={className} role="switch" aria-checked={theme === 'dark'} aria-label="다크 모드"
      title={theme === 'dark' ? '라이트 모드' : '다크 모드'} onClick={toggle}>
      <ThemeIcon size={20} stroke={ICON_STROKE} />
    </button>
  );
}

// 왼쪽 네비게이션 (시안 '전체화면 목업 V3'): 아이콘 줄(대메뉴 · 즐겨찾기) + 옆 메뉴(사업장 · 고른 대메뉴의 화면).
//  - 대메뉴를 누르면 옆 메뉴만 바뀐다 (메인은 메인 화면도 연다). 화면을 옮기면 그 화면의 대메뉴로 따라간다.
//  - 사이드바를 닫으면 아이콘 줄만 남고, 마우스를 올리면 하위 메뉴가 뜬다. 누르면 다시 열린다.
//  - 메뉴 검색어(query)는 헤더 검색칸에서 받아 옆 메뉴에 결과를 보인다. navKey: 이동할 때마다 바뀌는 값 (같은 탭을 다시 눌러도).
export function SidebarNav({
  items, pathname, navKey, collapsed = false, onToggleSidebar, onExpand, favoriteIds = [], onToggleFavorite, onReorderFavorites,
  query = '', onClearQuery, loaded = true, company = null,
}) {
  const navigate = useNavigate();
  const [view, setView] = useState('menu');   // menu | fav
  const [favMode, setFavMode] = useState('');   // '' 목록 | add | edit
  const [selected, setSelected] = useState(() => items.find((item) => itemContainsPath(item, pathname))?.label);
  const [closed, setClosed] = useState(() => new Set());   // 접은 소제목 ('대메뉴/소제목')

  const favorites = useMemo(() => new Set(favoriteIds), [favoriteIds]);
  // 즐겨찾기: 저장된 순서대로, 지금 볼 수 있는 화면만
  const favoriteItems = useMemo(() => {
    const byId = new Map(items.flatMap(groupScreens).filter((item) => item.MenuID && !item.disabled).map((item) => [item.MenuID, item]));
    return favoriteIds.map((id) => byId.get(id)).filter(Boolean);
  }, [items, favoriteIds]);

  // 화면을 옮기면(탭을 다시 눌러도) 그 화면의 대메뉴를 보인다. 즐겨찾기를 보던 중이면 즐겨찾기에 없는 화면일 때만 대메뉴로 돌아간다.
  const [lastNavKey, setLastNavKey] = useState(navKey);
  if (lastNavKey !== navKey) {
    setLastNavKey(navKey);
    const owner = items.find((item) => itemContainsPath(item, pathname));
    if (owner) setSelected(owner.label);
    if (view === 'fav' && !favoriteItems.some((item) => normalizePath(item.link) === normalizePath(pathname))) { setView('menu'); setFavMode(''); }
  }

  const q = query.trim().toLowerCase();
  // 검색을 시작하면 즐겨찾기에서 나온다
  const [lastQuery, setLastQuery] = useState(q);
  if (lastQuery !== q) {
    setLastQuery(q);
    if (q && view !== 'menu') { setView('menu'); setFavMode(''); }
  }
  const results = useMemo(() => (q ? filterTree(items, q) : []), [items, q]);

  // 권한을 늦게 받았거나 고른 대메뉴가 빠졌으면 지금 화면의 대메뉴 → 맨 위 대메뉴
  const group = items.find((item) => item.label === selected) || items.find((item) => itemContainsPath(item, pathname)) || items[0];
  const fav = view === 'fav';

  const pickGroup = (item) => {
    onClearQuery?.();
    setView('menu');
    setFavMode('');
    setSelected(item.label);
    if (collapsed) onExpand?.();
    if (item.link) navigate(item.link);   // 대메뉴 자체가 화면이면(메인) 그 화면도 연다
  };
  const pickFavorites = () => {
    onClearQuery?.();
    setFavMode('');
    setView(fav && !collapsed ? 'menu' : 'fav');
    if (collapsed) onExpand?.();
  };
  const toggleSection = (key) => setClosed((current) => {
    const next = new Set(current);
    if (next.has(key)) next.delete(key); else next.add(key);
    return next;
  });

  const favButton = (
    <button type="button" className={`${classes.ib} ${classes.ibStar} ${fav && !collapsed ? classes.ibOn : ''}`} title={collapsed ? undefined : '즐겨찾기'} aria-label="즐겨찾기"
      aria-pressed={fav && !collapsed} onClick={pickFavorites}><IconStarFilled size={20} /></button>
  );
  const title = q ? '검색 결과' : !fav ? group?.label : favMode === 'add' ? '즐겨찾기 추가' : favMode === 'edit' ? '즐겨찾기 편집' : '즐겨찾기';

  return (
    <div className={classes.sidebar}>
      <HoverCard.Group openDelay={40} closeDelay={150}>
      <nav className={classes.rail} aria-label="업무 메뉴">
        <div className={classes.railTop}>
          <button type="button" className={classes.ib} onClick={onToggleSidebar}
            aria-label={collapsed ? '메뉴 사이드바 열기' : '메뉴 사이드바 닫기'} title={collapsed ? '사이드바 열기' : '사이드바 닫기'}>
            <IconLayoutSidebar size={20} stroke={ICON_STROKE} />
          </button>
          <span className={classes.rline} aria-hidden="true" />
          {items.map((item) => {
            const on = !fav && !q && item === group;
            const button = (
              <button key={item.label} type="button" className={`${classes.ri} ${on ? classes.riOn : ''}`} aria-current={on ? 'true' : undefined}
                {...preloadProps(item.link)} onClick={() => pickGroup(item)}>
                <NavIcon name={item.icon} filled={on} />{item.label}
              </button>
            );
            return collapsed ? <Fly key={item.label} target={button} navigate={navigate} pathname={pathname} blocks={flyBlocks(item)} /> : button;
          })}
        </div>
        <div className={classes.railBottom}>
          <span className={classes.rline} aria-hidden="true" />
          {collapsed ? <Fly target={favButton} navigate={navigate} pathname={pathname} blocks={favoriteItems.length ? [favoriteItems] : []} emptyText="즐겨찾기한 메뉴가 없어요." /> : favButton}
        </div>
      </nav>
      </HoverCard.Group>

      {!collapsed && (
        <nav className={classes.panel} aria-label="메뉴">
          {company}
          <div className={classes.prow}>
            <div className={classes.ptitle}>{title}</div>
            {fav && !q && (favMode
              ? <button type="button" className={classes.fa} title="완료" aria-label="완료" onClick={() => setFavMode('')}><IconCheck size={16} stroke={ICON_STROKE} /></button>
              : <>
                <button type="button" className={classes.fa} title="추가" aria-label="즐겨찾기 추가" onClick={() => setFavMode('add')}><IconPlus size={16} stroke={ICON_STROKE} /></button>
                <button type="button" className={classes.fa} title="편집" aria-label="즐겨찾기 편집" onClick={() => setFavMode('edit')}><IconPencil size={16} stroke={ICON_STROKE} /></button>
              </>)}
          </div>
          <div className={fav || q ? classes.flat : undefined}>
            {q ? (results.length
              ? results.map((item) => <div key={item.label}>
                <div className={classes.ghd}>{item.label}</div>
                {groupScreens(item).map((link) => <MenuRow key={link.label} item={link} pathname={pathname} navigate={navigate} />)}
              </div>)
              : <div className={classes.empty}>&quot;{query.trim()}&quot;와 맞는 메뉴가 없어요.</div>)
              : fav ? (
                favMode === 'add' ? <FavoriteAdd items={items} favorites={favorites} onToggleFavorite={onToggleFavorite} />
                  : favMode === 'edit' ? <FavoriteEdit favoriteItems={favoriteItems} onToggleFavorite={onToggleFavorite} onReorder={onReorderFavorites} />
                    : favoriteItems.length ? favoriteItems.map((item) => <MenuRow key={item.MenuID} item={item} pathname={pathname} navigate={navigate}
                      lead={<IconStarFilled className={classes.star} size={16} />} />)
                      : <div className={classes.empty}>+ 버튼으로 자주 쓰는 메뉴를 추가하세요.</div>
              ) : group ? <GroupMenu group={group} closed={closed} onToggle={toggleSection} pathname={pathname} navigate={navigate} />
                // 메뉴 권한을 아직 불러오는 중이면 '없습니다'를 띄우지 않는다 (로그인 직후 잠깐 보였다 사라지는 안내)
                : loaded && <div className={classes.empty}>열 수 있는 메뉴가 없습니다.</div>}
          </div>
        </nav>
      )}
    </div>
  );
}
