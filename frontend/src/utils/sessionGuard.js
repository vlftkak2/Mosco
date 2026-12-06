import axios from 'axios';
import { clearAllDirty } from './dirtyRegistry';

// 서버(backend/security.py)와 같은 문구여야 한다.
export const SESSION_REPLACED_MESSAGE = '다른 곳에서 같은 계정으로 로그인하여 접속이 종료되었습니다.';
export const SESSION_ENDED_MESSAGE = '접속이 종료되었습니다. 다시 로그인해 주세요.';
export const SESSION_EXPIRED_MESSAGE = '로그인이 만료되었습니다. 다시 로그인해 주세요.';
export const SESSION_RETIRED_PREFIX = '퇴직 처리된 계정입니다';   // 서버 security.RETIRED_PREFIX
export const SITE_DENIED_MESSAGE = '이 사업장에 들어갈 수 없게 되었으니 다시 로그인해 주세요.';   // 서버 security.SITE_DENIED_MESSAGE (사업장 체크 해제 · 그룹 해제)
export const LOGIN_NOTICE_KEY = 'login_notice';

export const AUTH_KEYS = ['access_token', 'user_name', 'user_email', 'user_company', 'user_companyname', 'user_authority'];
let redirecting = false;
let installed = false;

export function clearAuthStorage() {
  AUTH_KEYS.forEach((key) => { try { localStorage.removeItem(key); } catch { /* 무시 */ } });
}

// 401 이어도 로그아웃시키지 않는 요청: 로그인 시도 · 비밀번호 변경(현재 비밀번호 틀림 등은 화면이 직접 안내)
function isExcludedUrl(url) {
  const path = String(url || '').replace(/^https?:\/\/[^/]+/i, '').split('?')[0].toLowerCase();
  return path === '/api/login' || path.startsWith('/passwordapi/') || path === '/api/logout';
}

function isApiUrl(url) {
  const path = String(url || '').replace(/^https?:\/\/[^/]+/i, '').toLowerCase();
  return path.startsWith('/api/') || path.startsWith('/passwordapi/');
}

function noticeFor(detail) {
  if (detail === SESSION_REPLACED_MESSAGE || detail === SESSION_ENDED_MESSAGE || detail === SITE_DENIED_MESSAGE) return detail;
  if (detail.startsWith(SESSION_RETIRED_PREFIX)) return detail;   // 퇴직 처리로 접속 종료
  return SESSION_EXPIRED_MESSAGE;
}

// 토큰이 거절되면(401: 만료 · 다른 곳 로그인 · 로그아웃 · 비밀번호 변경 · 계정 중지)
// 어느 화면에서 요청했든 한 번만 로그아웃시키고 로그인 화면에 사유를 보여 준다.
export function installSessionGuard() {
  if (installed) return;
  installed = true;
  installAccountSwitchGuard();
  axios.interceptors.response.use(undefined, (error) => {
    const response = error?.response;
    const url = error?.config?.url;
    if (response?.status === 401 && isApiUrl(url) && !isExcludedUrl(url) && !redirecting) {
      redirecting = true;
      clearAuthStorage();
      const detail = typeof response.data?.detail === 'string' ? response.data.detail : '';
      try { sessionStorage.setItem(LOGIN_NOTICE_KEY, noticeFor(detail)); } catch { /* 저장 불가여도 이동은 한다 */ }
      clearAllDirty();   // 세션이 끝나 저장할 수 없으므로 '나가시겠습니까' 경고 없이 이동
      window.location.assign('/login');
    }
    return Promise.reject(error);
  });
}

// 다른 탭에서 다른 법인(또는 다른 계정)으로 로그인하면 이 탭도 그 토큰으로 요청하게 된다
// → 화면은 예전 법인인데 저장은 새 법인으로 들어가는 일을 막으려고, 이 탭을 새 법인 화면으로 다시 연다.
export const ACCOUNT_SWITCH_NOTICE_KEY = 'account_switch_notice';
const accountOf = () => {
  try { return `${localStorage.getItem('user_company') || ''}|${(localStorage.getItem('user_email') || '').toLowerCase()}`; } catch { return '|'; }
};
export function installAccountSwitchGuard() {
  const opened = accountOf();
  if (opened === '|') return;   // 로그인 전 화면 (로그인 화면은 그대로 둔다)
  window.addEventListener('storage', (event) => {
    if (!['access_token', 'user_company', 'user_email'].includes(event.key) || redirecting) return;
    const now = accountOf();
    let token = '';
    try { token = localStorage.getItem('access_token') || ''; } catch { /* 무시 */ }
    if (!token || now === '|' || now === opened) return;   // 로그아웃은 다음 요청의 401 이 처리한다
    redirecting = true;
    let name = '';
    try { name = localStorage.getItem('user_companyname') || ''; } catch { /* 무시 */ }
    try { sessionStorage.setItem(ACCOUNT_SWITCH_NOTICE_KEY, name); } catch { /* 저장 불가여도 이동은 한다 */ }
    clearAllDirty();   // 예전 법인 화면의 입력은 저장하지 않는다 (새 법인으로 잘못 들어가지 않게)
    window.location.assign('/HomePage');
  });
}

// 로그아웃: 서버 세션도 끊는다 (응답은 기다리지 않음 · 실패해도 무시)
export function logoutOnServer() {
  const token = localStorage.getItem('access_token');
  if (!token) return;
  axios.post('/api/logout', null, { headers: { Authorization: `Bearer ${token}` } }).catch(() => { /* 무시 */ });
}
