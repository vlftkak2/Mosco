// MOCK 미리보기: 새 기능 아이디어 3가지 (트럭 적재 3D · 로트 족보 · 자투리 매칭).
// 예시 데이터만 쓰고 서버 · DB 와 연결하지 않는다.
// 지울 때: pages/mock 폴더째 삭제 + App.jsx · MainLayout.jsx 의 'MOCK' 표시 줄 삭제.
import { useState } from 'react';
import MockTruck from './MockTruck';
import MockLotTree from './MockLotTree';
import MockRemnant from './MockRemnant';
import classes from './MockIdeas.module.css';

const TABS = [['truck', '트럭 적재 3D'], ['lot', '로트 족보'], ['remnant', '자투리 매칭']];
const INTRO = {
  truck: '출고할 코일 · 시트를 차종별 짐칸에 자동으로 나눠 싣습니다. 필요한 차량 대수 · 중량 한도 · 앞뒤 균형 · 운반비를 한 번에 봅니다.',
  lot: '코일 한 개가 들어와서 가공 · 이동 · 판매 · 반품으로 어디까지 갔는지, 중량과 원가가 어떻게 따라갔는지 한 그림으로 봅니다.',
  remnant: '주문이 들어오면 새 코일 · 원판을 자르기 전에, 창고에 남아 있는 자투리로 채울 수 있는지 먼저 찾아 줍니다.',
};

export default function MockIdeas() {
  const [tab, setTab] = useState('truck');
  return <div className={classes.page}>
    <div className={classes.head}>
      <div>
        <h2 className={classes.title}>새 기능 미리보기<span className={classes.mockBadge}>MOCK</span></h2>
        <p className={classes.sub}>{INTRO[tab]} · 예시 데이터이며 실제 전표 · 재고와 연결되지 않습니다.</p>
      </div>
      <div className={classes.tabs} role="tablist" aria-label="아이디어">
        {TABS.map(([key, label]) => <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => setTab(key)}>{label}</button>)}
      </div>
    </div>
    {tab === 'truck' && <MockTruck />}
    {tab === 'lot' && <MockLotTree />}
    {tab === 'remnant' && <MockRemnant />}
  </div>;
}
