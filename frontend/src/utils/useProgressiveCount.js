import { useEffect, useState } from 'react';

// 행이 많은 표를 처음부터 다 그리면 화면이 늦게 뜬다 → 앞부분(first 행)을 바로 그리고,
// 나머지는 다음 화면 갱신마다 step 행씩 붙인다 (보통 0.1초 안에 전부 그려짐).
// 데이터 · 합계 · 정렬은 그대로이고 "몇 행까지 그렸는지"만 늘어난다. 목록이 바뀌면 다시 앞부분부터.
export default function useProgressiveCount(items, first = 200, step = 400) {
  const total = items?.length || 0;
  const [state, setState] = useState({ items, count: Math.min(total, first) });
  let count = state.count;
  if (state.items !== items) {
    count = Math.min(total, first);
    setState({ items, count });
  }
  useEffect(() => {
    if (count >= total) return undefined;
    const id = window.requestAnimationFrame(() => {
      setState((current) => (current.items === items ? { items, count: Math.min(total, current.count + step) } : current));
    });
    return () => window.cancelAnimationFrame(id);
  }, [count, total, items, step]);
  return Math.min(count, total);
}
