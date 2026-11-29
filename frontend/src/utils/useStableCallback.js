import { useCallback, useLayoutEffect, useRef } from 'react';

// 항상 같은 함수를 돌려준다 (부르면 그때의 최신 fn 을 실행).
// memo 된 표 줄에 넘기는 함수에 쓴다: 함수가 데이터에 따라 새로 만들어지면 한 글자 칠 때마다 모든 줄이 다시 그려져 입력 · 스크롤이 버벅인다.
// 그리는 중(render)에는 부르지 말 것 — 이벤트 처리용.
export default function useStableCallback(fn) {
  const ref = useRef(fn);
  useLayoutEffect(() => { ref.current = fn; });
  return useCallback((...args) => ref.current(...args), []);
}
