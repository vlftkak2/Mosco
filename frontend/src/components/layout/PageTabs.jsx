// 열린 화면 탭 줄 (시안 '전체화면 목업 V3'): 메인 · 열린 탭 · … 메뉴.
//  - 화면 폭에 들어가는 만큼 보이고 나머지는 … 메뉴의 '숨은 탭' 으로 간다 (메인 · 지금 탭은 늘 보임).
//  - 글자 폭은 canvas 로 잰다: 화면 요소를 재면 브라우저가 열린 화면(큰 표)까지 배치를 다시 계산한다.
//  - 폭 변화 · 탭 끌기 상태를 이 줄이 혼자 가져, 창 크기를 바꾸거나 탭을 끄는 동안 레이아웃 전체를 다시 그리지 않는다.
import { memo, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Menu } from '@mantine/core';
import { IconDots, IconHome, IconX } from '@tabler/icons-react';
import usePointerSort from './usePointerSort';
import classes from '../../styles/layout/MainLayout.module.css';

const ICON_STROKE = 1.75;
const TAB_GAP = 4;
const TAB_EXTRA = 58;   // 탭에서 이름 말고 차지하는 폭: 안쪽 여백 16+8 · 간격 10 · 닫기 22 · 테두리 2 (MainLayout.module.css 의 .pageTab)
const FONT = "14px 'Noto Sans KR', 'Malgun Gothic', '맑은 고딕', system-ui, sans-serif";   // shellTheme.css 의 --sh-font 와 같게
const widthCache = new Map();
let canvasContext = null;
function textWidth(text, bold) {
  const key = `${bold ? 'b' : 'n'}${text}`;
  if (!widthCache.has(key)) {
    canvasContext ||= document.createElement('canvas').getContext('2d');
    canvasContext.font = `${bold ? 700 : 500} ${FONT}`;
    widthCache.set(key, Math.ceil(canvasContext.measureText(text).width) + 1);
  }
  return widthCache.get(key);
}

// 메인과 지금 탭을 먼저 넣고, 나머지는 앞에서부터 들어가는 데까지
function fitTabs(tabs, pathname, homeActive, rowWidth) {
  const widthOf = (tab) => textWidth(tab.label, tab.path === pathname) + TAB_EXTRA + TAB_GAP;
  const active = tabs.find((tab) => tab.path === pathname);
  let left = rowWidth - (textWidth('메인', homeActive) + 50) - (active ? widthOf(active) : 0);   // 메인 탭: 여백 12+14 · 아이콘 16 · 간격 6 · 테두리 2
  let full = false;
  return tabs.filter((tab) => {
    if (tab === active) return true;
    if (!full) { left -= widthOf(tab); full = left < 0; }
    return !full;
  });
}

// tabs: [{ path, label }] (메인 제외)
const PageTabs = memo(function PageTabs({ tabs, pathname, homeActive, onOpen, onClose, onCloseOthers, onCloseAll, onReorder }) {
  const rowRef = useRef(null);
  const [rowWidth, setRowWidth] = useState(Infinity);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => setRowWidth(Math.floor(entry.contentRect.width)));
    observer.observe(rowRef.current);
    return () => observer.disconnect();
  }, []);
  const visible = useMemo(() => fitTabs(tabs, pathname, homeActive, rowWidth), [tabs, pathname, homeActive, rowWidth]);
  const hidden = useMemo(() => tabs.filter((tab) => !visible.includes(tab)), [tabs, visible]);

  // 탭 끌어서 순서 바꾸기 (메인은 끌 수 없고 메인 앞으로 옮길 수 없음): 원래 자리는 빈 칸, 끄는 모습은 화면 위에 따로
  const visiblePaths = useMemo(() => visible.map((tab) => tab.path), [visible]);
  const sort = usePointerSort({ ids: visiblePaths, axis: 'x', containerRef: rowRef, onCommit: onReorder });
  const sorted = sort.order.map((path) => visible.find((tab) => tab.path === path)).filter(Boolean);
  const dragging = sort.draggingId ? visible.find((tab) => tab.path === sort.draggingId) : null;

  return (
    <div className={classes.pageTabs} data-shell-chrome="">
      <div ref={rowRef} className={classes.tabsRow} role="tablist" aria-label="열린 화면" onClickCapture={sort.onClickCapture}>
        <button type="button" className={`${classes.pageTab} ${classes.homeTab} ${homeActive ? classes.pageTabActive : ''}`}
          title="메인" aria-current={homeActive ? 'page' : undefined} onClick={() => onOpen('/HomePage')}>
          <IconHome size={16} stroke={ICON_STROKE} />메인
        </button>
        {sorted.map((tab) => {
          const active = pathname === tab.path;
          if (tab === dragging) return <div key={tab.path} data-sort-id={tab.path} className={classes.tabPlaceholder} style={sort.placeholderSize} aria-hidden="true" />;
          return (
            <div key={tab.path} data-sort-id={tab.path} role="tab" aria-selected={active} tabIndex={0}
              className={`${classes.pageTab} ${active ? classes.pageTabActive : ''}`} {...sort.handleProps(tab.path)}
              onClick={() => onOpen(tab.path)}
              onMouseDown={(event) => { if (event.button === 1) event.preventDefault(); }}
              onAuxClick={(event) => { if (event.button === 1) onClose(event, tab.path); }}
              onKeyDown={(event) => { if (event.target === event.currentTarget && (event.key === 'Enter' || event.key === ' ')) onOpen(tab.path); }}>
              {tab.label}
              <button type="button" className={classes.pageTabClose} aria-label={`${tab.label} 닫기`}
                onPointerDown={(event) => event.stopPropagation()} onClick={(event) => onClose(event, tab.path)}><IconX size={13} stroke={2} /></button>
            </div>
          );
        })}
      </div>
      {dragging && createPortal(<div className={`${classes.pageTab} ${dragging.path === pathname ? classes.pageTabActive : ''} ${classes.tabFlying}`} style={sort.overlayStyle} aria-hidden="true">
        {dragging.label}<span className={classes.pageTabClose}><IconX size={13} stroke={2} /></span>
      </div>, document.body)}
      <Menu position="bottom-end" offset={6} withinPortal shadow="none" classNames={{ dropdown: classes.shellMenu, item: classes.shellMenuItem, divider: classes.shellMenuDivider }}>
        <Menu.Target>
          <button type="button" className={classes.tabTool} title="탭 메뉴" aria-label={hidden.length ? `탭 메뉴, 숨은 탭 ${hidden.length}개` : '탭 메뉴'}>
            <IconDots size={20} stroke={ICON_STROKE} />{hidden.length > 0 && <span className={classes.moreCount}>{hidden.length}</span>}
          </button>
        </Menu.Target>
        <Menu.Dropdown>
          {hidden.length > 0 && <>
            <div className={classes.shellMenuLabel}>숨은 탭 {hidden.length}</div>
            <div className={classes.moreTabs}>
              {hidden.map((tab) => <div className={classes.moreTabRow} key={tab.path}>
                <Menu.Item onClick={() => onOpen(tab.path)}>{tab.label}</Menu.Item>
                <button type="button" className={classes.moreTabClose} aria-label={`${tab.label} 닫기`} onClick={(event) => onClose(event, tab.path)}><IconX size={14} stroke={ICON_STROKE} /></button>
              </div>)}
            </div>
            <Menu.Divider />
          </>}
          <Menu.Item leftSection={<IconX size={16} stroke={ICON_STROKE} />} onClick={() => onCloseOthers()} disabled={!tabs.some((tab) => tab.path !== pathname)}>다른 탭 모두 닫기</Menu.Item>
          <Menu.Item leftSection={<IconX size={16} stroke={ICON_STROKE} />} onClick={() => onCloseAll()} disabled={!tabs.length}>모든 탭 닫기</Menu.Item>
        </Menu.Dropdown>
      </Menu>
    </div>
  );
});

export default PageTabs;
