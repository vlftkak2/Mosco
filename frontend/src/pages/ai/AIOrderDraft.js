// AI 주문서인식 → 주문서 관리로 넘기는 "저장 전" 주문 (브라우저 세션에만 보관, DB 저장 X)
// 주문서 관리에서 [저장]하면 /api/ai-order/confirmed 로 저장되고 이 값은 지워진다.
// 만든 사업장 · 계정을 함께 적어 두고, 지금 로그인한 사업장 · 계정과 다르면 버린다
// (사업장 전환 · 로그인 만료 뒤 다른 계정 로그인 · 다른 탭 계정 전환 뒤 예전 사업장 초안이 보이거나 새 사업장으로 저장되지 않게).
const KEY = 'steel119-ai-order-draft';

function currentOwner() {
  try {
    const company = localStorage.getItem('user_company') || '';
    const email = (localStorage.getItem('user_email') || '').trim().toLowerCase();
    return company && email ? `${company}|${email}` : '';
  } catch {
    return '';
  }
}

export function writeAIOrderDraft(draft) {
  const owner = currentOwner();
  if (!owner) return;   // 로그인 정보가 없으면 넘기지 않는다 (주인 없는 초안을 남기지 않게)
  // 고치던 초안이 다른 사업장 · 계정 것이면(다른 탭에서 계정이 바뀐 직후 등) 새 주인으로 바꿔 적지 않고 버린다
  if (draft?.owner && draft.owner !== owner) { clearAIOrderDraft(); return; }
  sessionStorage.setItem(KEY, JSON.stringify({ ...draft, owner, created_at: new Date().toISOString() }));
}

export function readAIOrderDraft() {
  try {
    const value = JSON.parse(sessionStorage.getItem(KEY) || 'null');
    if (!value) return null;
    const owner = currentOwner();
    if (!owner || value.owner !== owner) {   // 다른 사업장 · 계정의 초안 (주인 표시가 없는 예전 초안 포함)
      clearAIOrderDraft();
      return null;
    }
    // AI 주문서인식 초안(analysis_request_id) 또는 가공주문관리 [추가]로 시작한 수기 주문(manual)
    return Array.isArray(value.items) && (value.analysis_request_id || value.manual) ? value : null;
  } catch {
    return null;
  }
}

export function clearAIOrderDraft() {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // 저장공간을 쓸 수 없으면 지울 것도 없다
  }
}
