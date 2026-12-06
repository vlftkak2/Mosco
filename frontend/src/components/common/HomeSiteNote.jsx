// 소속 사업장 안내 (12/06 사람 기준 인사 데이터)
//  한 사람의 연차 · 휴가 · 급여는 소속 사업장(로그인 계정이 있는 고객사) 한 곳에만 있다.
//  다른 사업장에 들어가 있을 때 나의 휴가 · 나의 급여 위에 한 줄로 알려 주고,
//  휴가신청서는 작성 대신 소속 사업장으로 전환하는 안내를 보여 준다.
//  전환은 MainLayout 이 'erp:switch-site' 이벤트를 받아 처리한다 (헤더의 사업장 전환과 같은 동작).
import classes from './HomeSiteNote.module.css';

export const switchToSite = (companyid, next) => {
  window.dispatchEvent(new CustomEvent('erp:switch-site', { detail: { companyid, next } }));
};

// 나의 휴가: "소속 사업장인 ○○의 휴가 현황입니다." / 나의 급여: "소속 사업장인 ○○에서 받은 급여명세서입니다."
export function HomeSiteNote({ home, kind }) {
  if (!home?.at_site) return null;
  const name = <b>{home.companyname}</b>;
  return <span className={classes.note}>
    {kind === 'pay' ? <>소속 사업장인 {name}에서 받은 급여명세서입니다.</> : <>소속 사업장인 {name}의 휴가 현황입니다.</>}
  </span>;
}

// 휴가신청서: 다른 사업장에서는 쓰지 않고 소속 사업장으로 전환
export function LeaveHomeOnly({ home }) {
  return <div className={classes.box}>
    <h3>소속 사업장에서만 작성할 수 있는 양식</h3>
    <p>연차와 휴가는 소속 사업장인 <b>{home.companyname}</b>에서 관리하므로 아래 버튼으로 전환한 뒤 작성해 주세요.</p>
    <button type="button" className={classes.btn} onClick={() => switchToSite(home.companyid, '/EApproval')}>소속 사업장으로 전환</button>
  </div>;
}
