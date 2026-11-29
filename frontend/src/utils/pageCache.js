// 현황 화면 쪽(페이지) 캐시 — 쪽 번호를 누르자마자 표가 바뀌게.
//  - 받은 쪽은 잠깐(기본 60초) 기억한다 → 같은 조건 · 같은 쪽은 서버를 다시 기다리지 않는다
//  - 지금 쪽을 보여 준 뒤 앞뒤 쪽을 뒤에서 미리 받아 둔다 → 다음 쪽을 눌러도 바로 뜬다
//  - [조회] · 탭 복귀 · 저장처럼 데이터가 바뀌었을 수 있으면 clear() 로 모두 버린다 (예전처럼 서버에서 새로 받는다)
// 같은 쪽을 두 번 요청하지 않도록 받는 중인 요청도 함께 기억한다 (미리 받기와 누르기가 겹쳐도 요청은 1번).

export const pageKey = (params) => JSON.stringify(Object.entries(params)
  .filter(([, value]) => value !== '' && value !== null && value !== undefined)
  .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)));

export function createPageCache({ ttl = 60_000, max = 40 } = {}) {
  const done = new Map();       // key → { at, data }
  const pending = new Map();    // key → Promise<data>
  let generation = 0;           // clear() 뒤에 끝난 옛 요청은 저장하지 않는다

  const get = (key) => {
    const hit = done.get(key);
    if (!hit) return null;
    if (Date.now() - hit.at > ttl) { done.delete(key); return null; }
    return hit.data;
  };
  const fetch = (key, fetcher) => {
    const hit = get(key);
    if (hit) return Promise.resolve(hit);
    if (pending.has(key)) return pending.get(key);
    const myGeneration = generation;
    const request = Promise.resolve().then(fetcher).then((data) => {
      if (myGeneration === generation) {
        done.set(key, { at: Date.now(), data });
        if (done.size > max) done.delete(done.keys().next().value);
      }
      return data;
    }).finally(() => { if (pending.get(key) === request) pending.delete(key); });
    pending.set(key, request);
    return request;
  };
  // 실패해도 조용히 (미리 받기는 화면에 영향이 없어야 한다)
  const prefetch = (key, fetcher) => { if (!get(key) && !pending.has(key)) fetch(key, fetcher).catch(() => {}); };
  const clear = () => { generation += 1; done.clear(); pending.clear(); };
  return { get, fetch, prefetch, clear };
}
