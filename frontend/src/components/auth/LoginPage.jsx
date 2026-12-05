import { useForm } from '@mantine/form';
import { useState } from 'react';
import axios from 'axios';
import classes from '../../styles/auth/LoginPage.module.css';
import { apiErrorMessage } from '../../utils/apiError';
import { LOGIN_NOTICE_KEY } from '../../utils/sessionGuard';
import LoginBrandPanel from './LoginBrandPanel';

const REMEMBER_KEY = 'remembered_email';
const LOGIN_FAILED_FALLBACK = '이메일 또는 비밀번호가 틀렸습니다.';
const LOGIN_RATE_LIMITED = '로그인 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요.';
const SERVER_ERROR = '서버에 일시적인 문제가 있습니다. 잠시 후 다시 시도해 주세요.';
const NETWORK_ERROR = '서버에 연결하지 못했습니다. 네트워크 상태를 확인해 주세요.';

// 다른 곳에서 로그인되어 로그아웃된 경우 등, 로그인 화면에 보여 줄 안내 문구 (다음 로그인 시도 때 지운다)
function readLoginNotice() {
  try { return sessionStorage.getItem(LOGIN_NOTICE_KEY) || ''; } catch { return ''; }
}
function clearLoginNotice() {
  try { sessionStorage.removeItem(LOGIN_NOTICE_KEY); } catch { /* 무시 */ }
}
function readRememberedEmail() {
  try { return localStorage.getItem(REMEMBER_KEY) || ''; } catch { return ''; }
}
// 들어갈 사업장이 여러 곳일 때: 마지막으로 들어간 사업장을 기억해 다음에 먼저 골라 둔다 (이메일마다)
const lastCompanyKey = (email) => `last_login_company:${String(email || '').trim().toLowerCase()}`;
function readLastCompany(email) {
  try { return localStorage.getItem(lastCompanyKey(email)) || ''; } catch { return ''; }
}

// 서버 응답 → 화면 문구. 429(nginx 속도 제한은 HTML 로 응답) · 5xx 를 '비밀번호 틀림'으로 보이지 않게 구분한다
function loginErrorMessage(error) {
  const status = error?.response?.status;
  if (!status) return NETWORK_ERROR;
  const detail = error.response.data?.detail;
  if (status === 429) return typeof detail === 'string' && detail.trim() ? detail : LOGIN_RATE_LIMITED;
  if (status >= 500) return SERVER_ERROR;
  if (status === 401) return typeof detail === 'string' && detail.trim() ? detail : LOGIN_FAILED_FALLBACK;
  return apiErrorMessage(error, LOGIN_FAILED_FALLBACK);
}

const EyeIcon = ({ shown }) => (
  <svg viewBox="0 0 24 24" aria-hidden="true">
    <path d="M21 12c-2.4 4-5.4 6-9 6s-6.6-2-9-6c2.4-4 5.4-6 9-6s6.6 2 9 6" />
    {shown ? <path d="M3.5 20.5 20.5 3.5" /> : <circle className={classes.pupil} cx="12" cy="12" r="2.6" />}
  </svg>
);

function LoginPage() {
  const [notice, setNotice] = useState(readLoginNotice);
  const [submitting, setSubmitting] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  const [showHelp, setShowHelp] = useState(false);
  // 사업장 고르기: 이 계정이 들어갈 수 있는 사업장이 여러 곳일 때 서버가 준 목록 { companies, chosen }
  const [companyChoice, setCompanyChoice] = useState(null);

  const form = useForm({
    initialValues: (() => {
      const email = readRememberedEmail();
      return { email, password: '', rememberMe: Boolean(email) };
    })(),
    validate: {
      email: (value) => (/^\S+@\S+$/.test(value.trim()) ? null : '이메일 형식이 올바르지 않습니다.'),
      password: (value) => (!value ? '비밀번호를 입력해 주세요.' : value.length < 4 ? '비밀번호가 너무 짧습니다.' : null),
    },
  });

  // companyid: 사업장 고르기에서 고른 사업장 (처음 로그인은 비워 보낸다 — 사업장이 한 곳이면 서버가 바로 들어가게 한다)
  const requestLogin = async (values, companyid = '') => {
    if (submitting) return;
    clearLoginNotice();
    setNotice('');
    setShowPassword(false);   // 제출할 때는 비밀번호를 다시 가린다 (어깨 너머 노출 방지)
    const email = values.email.trim();
    try {
      if (values.rememberMe) localStorage.setItem(REMEMBER_KEY, email);
      else localStorage.removeItem(REMEMBER_KEY);
    } catch { /* 저장 불가여도 로그인은 진행 */ }

    setSubmitting(true);
    let moving = false;
    try {
      const { data } = await axios.post('/api/login', { companyid, email, password: values.password });
      if (data?.success && data.access_token) {
        localStorage.setItem('user_name', data.user_name);
        localStorage.setItem('user_email', data.user_email);
        localStorage.setItem('user_company', data.user_company);
        localStorage.setItem('user_companyname', data.user_companyname);
        localStorage.setItem('user_authority', data.user_authority || 'USER');
        localStorage.setItem('access_token', data.access_token);
        try { localStorage.setItem(lastCompanyKey(email), data.user_company); } catch { /* 기억 못 해도 로그인은 진행 */ }
        moving = true;
        window.location.assign('/HomePage');
      } else if (data?.need_company && Array.isArray(data.companies) && data.companies.length) {
        // 들어갈 수 있는 사업장이 여러 곳 → 고르게 한다 (마지막으로 들어간 사업장을 먼저 골라 둔다)
        const last = readLastCompany(email);
        const chosen = data.companies.some((c) => c.companyid === last) ? last : data.companies[0].companyid;
        setCompanyChoice({ companies: data.companies, chosen });
      } else {
        setNotice(LOGIN_FAILED_FALLBACK);
      }
    } catch (error) {
      setNotice(loginErrorMessage(error));
      setCompanyChoice(null);
      form.setFieldValue('password', '');   // 실패하면 비밀번호 칸을 비워 다시 입력하게 한다
    } finally {
      // 화면을 옮기는 중에는 버튼을 계속 막아 두 번 눌리지 않게 한다
      if (!moving) setSubmitting(false);
    }
  };
  const handleLogin = (values) => requestLogin(values, '');
  const loginWithCompany = () => { if (companyChoice?.chosen) void requestLogin(form.values, companyChoice.chosen); };
  const backToLogin = () => { setCompanyChoice(null); setNotice(''); form.setFieldValue('password', ''); };

  const trackCapsLock = (event) => {
    if (typeof event.getModifierState === 'function') setCapsLock(event.getModifierState('CapsLock'));
  };

  // Mantine 입력 props 에서 error 는 빼고 실제 input 에 넘긴다 (오류 문구는 아래에서 직접 그림)
  const nativeProps = (path, options) => {
    const { error: _error, ...rest } = form.getInputProps(path, options);
    return rest;
  };
  const passwordProps = nativeProps('password');
  const emailError = form.errors.email;
  const passwordError = form.errors.password;

  return (
    <div className={classes.page}>
      <div className={classes.card}>
        <LoginBrandPanel />

        {companyChoice ? (
          // 사업장 고르기 (이 계정이 들어갈 수 있는 사업장이 여러 곳일 때)
          <form className={classes.panel} onSubmit={(event) => { event.preventDefault(); loginWithCompany(); }} noValidate>
            <div className={classes.en}>SELECT SITE</div>
            <h2 className={classes.title}>사업장 선택</h2>
            <p className={classes.desc}><b className={classes.choiceEmail}>{form.values.email.trim()}</b> 계정으로 들어갈 사업장을 선택해 주세요.</p>

            {notice && <div className={classes.alert} role="alert">{notice}</div>}

            <div className={classes.companyList} role="radiogroup" aria-label="로그인할 사업장">
              {companyChoice.companies.map((company) => {
                const on = company.companyid === companyChoice.chosen;
                return <button key={company.companyid} type="button" role="radio" aria-checked={on}
                  className={`${classes.companyItem} ${on ? classes.companyOn : ''}`}
                  onClick={() => setCompanyChoice((current) => ({ ...current, chosen: company.companyid }))}
                  onKeyDown={(event) => {
                    // Enter: 이 사업장으로 로그인 · ↑↓: 사업장 옮기기 (라디오 목록처럼)
                    if (event.key === 'Enter') { event.preventDefault(); void requestLogin(form.values, company.companyid); return; }
                    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
                    event.preventDefault();
                    const list = companyChoice.companies;
                    const index = list.findIndex((c) => c.companyid === company.companyid);
                    const next = list[(index + (event.key === 'ArrowDown' ? 1 : -1) + list.length) % list.length];
                    setCompanyChoice((current) => ({ ...current, chosen: next.companyid }));
                    event.currentTarget.parentElement?.querySelectorAll('[role="radio"]')[list.indexOf(next)]?.focus();
                  }}
                  onDoubleClick={() => { setCompanyChoice((current) => ({ ...current, chosen: company.companyid })); void requestLogin(form.values, company.companyid); }}>
                  <span className={classes.companyRadio} aria-hidden="true" />
                  <span className={classes.companyName}>{company.companyname || company.companyid}</span>
                </button>;
              })}
            </div>

            <button type="submit" className={classes.submit} disabled={submitting || !companyChoice.chosen} aria-busy={submitting}>
              {submitting ? <><span className={classes.spinner} aria-hidden="true" />로그인 중…</> : '로그인'}
            </button>
            <button type="button" className={classes.backLink} onClick={backToLogin} disabled={submitting}>‹ 다른 계정으로 로그인</button>

            <div className={classes.foot}>©2026. MOSCO. All Rights Reserved.</div>
          </form>
        ) : (
        <form className={classes.panel} onSubmit={form.onSubmit(handleLogin)} noValidate>
          <div className={classes.en}>SIGN IN</div>
          <h2 className={classes.title}>로그인</h2>
          <p className={classes.desc}>등록된 비즈니스 계정으로 로그인해 주세요.</p>

          {notice && <div className={classes.alert} role="alert">{notice}</div>}

          <label className={classes.label} htmlFor="login-email">이메일</label>
          <div className={classes.field}>
            <input
              id="login-email"
              className={`${classes.input} ${emailError ? classes.invalid : ''}`}
              type="text"
              inputMode="email"
              name="email"
              placeholder="이메일 입력"
              autoComplete="username"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              maxLength={254}
              autoFocus={!form.values.email}
              aria-invalid={Boolean(emailError)}
              aria-describedby={emailError ? 'login-email-error' : undefined}
              {...nativeProps('email')}
            />
            {emailError && <div id="login-email-error" className={classes.error}>{emailError}</div>}
          </div>

          <label className={classes.label} htmlFor="login-password">비밀번호</label>
          <div className={classes.field}>
            <input
              id="login-password"
              className={`${classes.input} ${classes.withEye} ${passwordError ? classes.invalid : ''}`}
              type={showPassword ? 'text' : 'password'}
              name="password"
              placeholder="비밀번호 입력"
              autoComplete="current-password"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              maxLength={128}
              autoFocus={Boolean(form.values.email)}
              aria-invalid={Boolean(passwordError)}
              aria-describedby={[passwordError && 'login-password-error', capsLock && 'login-caps'].filter(Boolean).join(' ') || undefined}
              onKeyDown={trackCapsLock}
              onKeyUp={trackCapsLock}
              {...passwordProps}
              onBlur={(event) => { setCapsLock(false); passwordProps.onBlur?.(event); }}
            />
            <button
              type="button"
              className={classes.eye}
              onClick={() => setShowPassword((shown) => !shown)}
              aria-label={showPassword ? '비밀번호 숨기기' : '비밀번호 표시'}
              aria-pressed={showPassword}
              aria-controls="login-password"
            >
              <EyeIcon shown={showPassword} />
            </button>
            {passwordError && <div id="login-password-error" className={classes.error}>{passwordError}</div>}
            {capsLock && <div id="login-caps" className={classes.caps}>Caps Lock이 켜져 있습니다.</div>}
          </div>

          <div className={classes.row}>
            <label className={classes.check}>
              <input type="checkbox" {...nativeProps('rememberMe', { type: 'checkbox' })} />
              <span className={classes.box} aria-hidden="true">
                <svg viewBox="0 0 24 24"><path d="M5 12l5 5L20 7" /></svg>
              </span>
              아이디 저장
            </label>
            <button
              type="button"
              className={classes.link}
              onClick={() => setShowHelp((shown) => !shown)}
              aria-expanded={showHelp}
              aria-controls="login-help"
            >
              비밀번호 찾기
            </button>
          </div>
          {showHelp && (
            <p id="login-help" className={classes.help}>
              비밀번호를 잊으셨다면 회사 관리자에게 초기화를 요청해 주세요.<br />
              관리자는 [사용자관리] 화면에서 새 비밀번호를 발급할 수 있습니다.
            </p>
          )}

          <button type="submit" className={classes.submit} disabled={submitting} aria-busy={submitting}>
            {submitting ? <><span className={classes.spinner} aria-hidden="true" />로그인 중…</> : '로그인'}
          </button>

          <div className={classes.foot}>©2026. MOSCO. All Rights Reserved.</div>
        </form>
        )}
      </div>
    </div>
  );
}

export default LoginPage;
