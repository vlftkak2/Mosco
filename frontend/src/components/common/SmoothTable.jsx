import { forwardRef, memo, startTransition, useEffect, useImperativeHandle, useRef, useState } from 'react';
import { TableVirtuoso } from 'react-virtuoso';

// TableVirtuoso 와 같은 사용법(data · components · context · fixedHeaderContent · itemContent · computeItemKey · ref.scrollToIndex)으로
// 행을 모두 그리는 표. 보이는 행만 그리는 방식(가상 스크롤)은 빠르게 내릴 때 행이 한 박자 늦게 채워져 끊겨 보인다 →
// 행 수가 적당하면(FULL_LIMIT 이하) 모두 그려 두어 스크롤이 브라우저 기본처럼 부드럽다. 아주 많으면 예전처럼 가상 스크롤.
//  - 행은 memo: 입력 중 다른 행은 다시 그리지 않는다 (행 내용 부품도 memo 여야 함)
//  - 스크롤 칸에 data-virtuoso-scroller 를 붙여 기존 스크롤바 CSS 가 그대로 적용된다
const FULL_LIMIT = 1500;
// 다른 목록으로 바뀔 때(예: 코드 그룹 전환 · 검색) 위쪽 FIRST_ROWS 행을 먼저 보이고 나머지는 바로 다음에 그린다 → 바뀜이 바로 보인다.
// 같은 목록 안의 편집(입력 · 행 추가 · 붙여넣기)은 첫 행이 같으므로 해당 없음 — 늘 모든 행을 그대로 그린다.
const FIRST_ROWS = 60;

// 한 행: 같은 행 데이터 · 순번 · 그리기 함수면 다시 그리지 않는다 (context 는 매번 새 객체로 오므로 비교에서 뺀다)
const FullRow = memo(function FullRow({ RowComponent, item, index, context, itemContent }) {
  const extra = typeof RowComponent === 'string' ? {} : { item, context };
  return <RowComponent {...extra} data-index={index} data-item-index={index}>{itemContent(index, item, context)}</RowComponent>;
}, (prev, next) => prev.item === next.item && prev.index === next.index && prev.itemContent === next.itemContent && prev.RowComponent === next.RowComponent);

const FullTable = forwardRef(function FullTable({ data, components = {}, context, fixedHeaderContent, itemContent, computeItemKey, style }, ref) {
  const scrollerRef = useRef(null);
  const firstKey = data.length ? String(computeItemKey ? computeItemKey(0, data[0], context) : 0) : '';
  const firstLimit = data.length > FIRST_ROWS * 1.5 ? FIRST_ROWS : Infinity;
  // 처음 그릴 때(그룹 전환으로 표가 새로 만들어질 때 포함)와 첫 행이 바뀔 때만 위쪽부터
  const [shown, setShown] = useState(() => ({ key: firstKey, limit: firstLimit }));
  if (shown.key !== firstKey) setShown({ key: firstKey, limit: firstLimit });
  useEffect(() => {
    if (shown.limit === Infinity) return undefined;
    const frame = requestAnimationFrame(() => startTransition(() => setShown((current) => ({ ...current, limit: Infinity }))));
    return () => cancelAnimationFrame(frame);
  }, [shown]);
  const rows = shown.limit === Infinity ? data : data.slice(0, shown.limit);
  const {
    Table: TableComponent = 'table', TableHead = 'thead', TableBody = 'tbody', TableRow = 'tr', EmptyPlaceholder,
  } = components;
  const withContext = (Component) => (typeof Component === 'string' ? {} : { context });
  // ref: TableVirtuoso 와 같은 scrollToIndex({ index, align }) · scrollTo(...)
  useImperativeHandle(ref, () => ({
    scrollToIndex({ index, align = 'start' } = {}) {
      const scroller = scrollerRef.current;
      if (!scroller || !data.length) return;
      const target = Math.max(0, Math.min(Number(index) || 0, data.length - 1));
      const row = scroller.querySelector(`tbody > tr[data-index="${target}"]`);
      if (!row) return;
      const headHeight = scroller.querySelector('thead')?.offsetHeight || 0;
      const top = row.offsetTop;
      const view = scroller.clientHeight;
      const next = align === 'center' ? top - (view - row.offsetHeight) / 2
        : align === 'end' ? top + row.offsetHeight - view
          : top - headHeight;
      scroller.scrollTop = Math.max(0, next);
    },
    scrollTo(options) { scrollerRef.current?.scrollTo(options); },
    scrollBy(options) { scrollerRef.current?.scrollBy(options); },
  }), [data.length]);

  return <div ref={scrollerRef} data-virtuoso-scroller="true" tabIndex={-1} style={{ height: '100%', overflow: 'auto', position: 'relative', outline: 'none', ...style }}>
    <TableComponent style={{ borderSpacing: 0 }} {...withContext(TableComponent)}>
      {fixedHeaderContent && <TableHead style={{ position: 'sticky', top: 0, zIndex: 2 }} {...withContext(TableHead)}>{fixedHeaderContent()}</TableHead>}
      {data.length
        ? <TableBody {...withContext(TableBody)}>{rows.map((item, index) => <FullRow key={computeItemKey ? computeItemKey(index, item, context) : index}
          RowComponent={TableRow} item={item} index={index} context={context} itemContent={itemContent} />)}</TableBody>
        : EmptyPlaceholder ? <EmptyPlaceholder context={context} /> : null}
    </TableComponent>
  </div>;
});

const SmoothTable = forwardRef(function SmoothTable(props, ref) {
  const { data = [], fullLimit = FULL_LIMIT, ...rest } = props;
  if (data.length > fullLimit) return <TableVirtuoso ref={ref} data={data} {...rest} />;
  return <FullTable ref={ref} data={data} {...rest} />;
});

export default SmoothTable;
