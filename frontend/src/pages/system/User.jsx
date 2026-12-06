import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { apiErrorMessage } from '../../utils/apiError';
import { loadMaster, peekMaster } from '../../utils/masterCache';

// 고객사 목록(최대 200): 지난번 목록으로 바로 그리고 첫 고객사 계정을 곧바로 부른다 → 목록 응답을 기다리지 않음. 서버 값으로 곧 바뀐다.
const ACCOUNT_COMPANIES_KEY = 'company-users:companies-200';
import usePageReactivated from '../../components/common/usePageReactivated';
import {
  Badge,
  Box,
  Button,
  Group,
  Pagination,
  Paper,
  PasswordInput,
  ScrollArea,
  Select,
  Table,
  Text,
  TextInput,
} from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconRefresh,
  IconBuilding,
  IconInbox,
  IconKey,
  IconLock,
  IconSearch,
  IconUserCircle,
  IconUserOff,
  IconUsersGroup,
} from '@tabler/icons-react';
import { useLocation, useNavigate } from 'react-router-dom';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import ConfirmDeleteModal from '../../components/common/ConfirmDeleteModal';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import { ColumnResizeHandle, pickerClasses, useResizableColumns } from '../../components/common/PickerModal';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/User.module.css';

const authConfig = () => ({
  headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` },
});

const emptyUser = () => ({ companyid: '', usercode: '', username: '', email: '', authority: 'USER', password: '', useyn: 'Y' });
const COMPANY_STATUS_LABELS = {
  PENDING: '승인대기',
  ACTIVE: '이용중',
  SUSPENDED: '이용정지',
  CLOSED: '종료',
};
const errorMessage = (error, fallback) => apiErrorMessage(error, fallback);

const AUTHORITY_LABELS = {
  MASTER: '플랫폼 관리자',
  SUBMASTER: '고객사 관리자',
  USER: '일반 사용자',
};
const AUTHORITY_COLORS = { MASTER: 'red', SUBMASTER: 'indigo', USER: 'gray' };
const PAGE_SIZE_OPTIONS = [15, 20, 50, 100].map((value) => ({ value: String(value), label: `${value}개씩` }));
const DEFAULT_PAGE_SIZE = 15;

const USER_COLUMNS = [
  { key: 'usercode', label: '사용자 코드', width: 90 },
  { key: 'username', label: '사용자명', width: 120 },
  { key: 'email', label: '이메일', width: 220 },
  { key: 'home_companyname', label: '로그인 고객사', width: 130 },
  { key: 'authority', label: '권한', width: 110 },
  { key: 'useyn', label: '사용여부', width: 90 },
  { key: 'createdat', label: '등록일자', width: 140 },
  { key: 'created_by', label: '등록자', width: 90 },
  { key: 'updatedat', label: '수정일자', width: 140 },
  { key: 'updated_by', label: '수정자', width: 90 },
];
// 목록 날짜: YYYY-MM-DD HH:mm (등록일자 · 수정일자는 시간까지)
const pad2 = (value) => String(value).padStart(2, '0');
const listDate = (value) => {
  const date = value ? new Date(value) : null;
  return date && !Number.isNaN(date.getTime()) ? `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}` : '';
};
const listDateTime = (value) => {
  const date = value ? new Date(value) : null;
  return date && !Number.isNaN(date.getTime()) ? `${listDate(value)} ${pad2(date.getHours())}:${pad2(date.getMinutes())}` : '';
};

export default function User() {
  const userCols = useResizableColumns(USER_COLUMNS); // 목록 열: 머리글 오른쪽 끝을 끌어 너비 조절
  const location = useLocation();
  const navigate = useNavigate();
  const currentAuthority = String(localStorage.getItem('user_authority') || 'USER').toUpperCase();
  const myCompany = localStorage.getItem('user_company') || '';
  // 이 화면은 메뉴권한 '계정관리'로 들어온다. 모스코 MASTER 만 제한 없음, 그 밖은 제한된 관리자
  //  (일반 · 고객사 관리자 권한만 주고 최종관리자는 못 건드림). 모스코 직원이면 전체 고객사를 고를 수 있다 (서버 규칙과 같게)
  const isPlatformMaster = myCompany === '001' && currentAuthority === 'MASTER';
  const isSubmaster = !isPlatformMaster;
  const canPickCompany = myCompany === '001';
  const currentEmail = String(localStorage.getItem('user_email') || '').toLowerCase();
  const [companies, setCompanies] = useState(() => (canPickCompany ? peekMaster(ACCOUNT_COMPANIES_KEY) || [] : []));
  const [companyid, setCompanyid] = useState(() => (
    canPickCompany ? location.state?.companyid || peekMaster(ACCOUNT_COMPANIES_KEY)?.[0]?.companyid || '' : myCompany
  ));
  const [companyInfo, setCompanyInfo] = useState(null);
  const [companyname, setCompanyname] = useState('');
  const [users, setUsers] = useState([]);
  const [selectedEmail, setSelectedEmail] = useState('');
  const [draft, setDraft] = useState(emptyUser());
  const [isNew, setIsNew] = useState(false);
  const [loadingCompanies, setLoadingCompanies] = useState(false);
  const [companyDropdownOpen, setCompanyDropdownOpen] = useState(false);
  const [loadingUsers, setLoadingUsers] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState(null); // 삭제 확인 창에 띄운 계정
  const selectedEmailRef = useRef(selectedEmail);
  const isNewRef = useRef(isNew);
  const companyDropdownWasOpen = useRef(false);
  const saveInProgressRef = useRef(false);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const pageSizeRef = useRef(DEFAULT_PAGE_SIZE);

  useEffect(() => { selectedEmailRef.current = selectedEmail; }, [selectedEmail]);
  useEffect(() => { isNewRef.current = isNew; }, [isNew]);

  const selectedCompany = useMemo(
    () => companies.find((company) => company.companyid === companyid) || null,
    [companies, companyid],
  );
  const accountCompany = selectedCompany || companyInfo;
  const canCreateUser = accountCompany?.company_status === 'ACTIVE'
    && Number(accountCompany.active_users || 0) < Number(accountCompany.licensed_seats || 0);
  const isSelectedSelf = Boolean(selectedEmail) && selectedEmail.toLowerCase() === currentEmail;
  const canSubmasterEditSelected = isSubmaster
    && Boolean(selectedEmail)
    && ['USER', 'SUBMASTER'].includes(String(draft.authority || '').toUpperCase());
  // 조회 전용: 고객사 관리자가 고칠 수 없는 계정(플랫폼 관리자 등)을 골랐을 때만. 아무것도 안 골랐으면 빈 칸 입력 → 신규 등록
  const readOnlyExisting = isSubmaster && !isNew && Boolean(selectedEmail) && !canSubmasterEditSelected;
  const selectedAccount = users.find((item) => item.email === selectedEmail) || null;
  const canSubmasterDeleteSelected = isSubmaster
    && ['USER', 'SUBMASTER'].includes(selectedAccount?.authority)
    && !isSelectedSelf;

  const loadCompanies = useCallback(async () => {
    if (!canPickCompany) {
      setCompanies([]);
      setCompanyid(localStorage.getItem('user_company') || '');
      return;
    }
    setLoadingCompanies(true);
    try {
      const rows = await loadMaster(ACCOUNT_COMPANIES_KEY, async () => {
        const { data } = await axios.get('/api/companies', {
          ...authConfig(),
          params: { page: 1, page_size: 200 },
        });
        return data.items || [];
      });
      setCompanies(rows);
      setCompanyid((current) => (rows.some((row) => row.companyid === current) ? current : rows[0]?.companyid || ''));
    } catch (error) {
      if (![401, 403].includes(error.response?.status)) {
        notifications.show({ title: '고객사 조회 실패', message: errorMessage(error, '고객사 목록을 불러오지 못했습니다.'), color: 'red' });
      }
      setCompanies([]);
      setCompanyid('');
    } finally {
      setLoadingCompanies(false);
    }
  }, [canPickCompany]);

  const loadUsers = useCallback(async (targetCompanyId = companyid, preferredEmail = selectedEmailRef.current, preserveDraft = false) => {
    if (!targetCompanyId) {
      setCompanyInfo(null);
      setCompanyname('');
      setUsers([]);
      setPage(1);
      setSelectedEmail('');
      setDraft(emptyUser());
      return;
    }
    setLoadingUsers(true);
    try {
      const { data } = await axios.get('/api/company-users', {
        ...authConfig(),
        params: { companyid: targetCompanyId },
      });
      setCompanyInfo({
        ...data.company,
        active_users: Number(data.active_users || 0),
      });
      setCompanyname(data.company.companyname || '');
      setUsers(data.items || []);
      // 선택된 계정이 있는 페이지를 보여준다 (없으면 첫 페이지)
      const preferredIndex = (data.items || []).findIndex((item) => item.email === preferredEmail);
      setPage(preferredIndex >= 0 ? Math.floor(preferredIndex / pageSizeRef.current) + 1 : 1);
      if (!preserveDraft && !isNewRef.current) {
        const selected = (data.items || []).find((item) => item.email === preferredEmail) || null;
        setSelectedEmail(selected?.email || '');
        setDraft(selected ? { ...selected, password: '' } : { ...emptyUser(), companyid: targetCompanyId });
      }
    } catch (error) {
      notifications.show({ title: '계정 조회 실패', message: errorMessage(error, '고객사 계정을 불러오지 못했습니다.'), color: 'red' });
      setCompanyInfo(null);
      setCompanyname('');
      setUsers([]);
      setPage(1);
    } finally {
      setLoadingUsers(false);
    }
  }, [companyid]);

  // 탭에 돌아오면 지금 조건 그대로 다시 불러온다 (다른 탭에서 데이터가 바뀌었을 수 있음)
  usePageReactivated(() => { void loadCompanies(); });
  useEffect(() => { void loadCompanies(); }, [loadCompanies]);
  useEffect(() => {
    isNewRef.current = false;
    setIsNew(false);
    selectedEmailRef.current = '';
    setSelectedEmail('');
    setDraft({ ...emptyUser(), companyid });
    void loadUsers(companyid);
  }, [companyid, loadUsers]);

  const createBlockedMessage = accountCompany?.company_status !== 'ACTIVE'
    ? '이용 중인 고객사에만 계정을 등록할 수 있습니다.'
    : '허용된 계정 수를 모두 사용 중입니다.';
  const explainCannotCreate = useCallback(() => {
    notifications.show({ title: '계정 등록 불가', message: createBlockedMessage, color: 'orange' });
  }, [createBlockedMessage]);

  const handleAdd = useCallback(() => {
    if (!companyid) {
      notifications.show({ title: '고객사를 선택해 주세요', message: '계정을 등록할 고객사를 먼저 선택해 주세요.', color: 'orange' });
      return;
    }
    if (!canCreateUser) {
      explainCannotCreate();
      return;
    }
    selectedEmailRef.current = '';
    isNewRef.current = true;
    setSelectedEmail('');
    setDraft({ ...emptyUser(), companyid });
    setIsNew(true);
  }, [canCreateUser, companyid, explainCannotCreate]);

  const handleSelectUser = useCallback((user) => {
    if (isSubmaster && user.authority === 'MASTER') return;
    selectedEmailRef.current = user.email;
    isNewRef.current = false;
    setSelectedEmail(user.email);
    setDraft({ ...user, password: '' });
    setIsNew(false);
  }, [isSubmaster]);

  // 아무 계정도 고르지 않은 빈 칸에 바로 입력하면 신규 등록으로 본다 (리본 [추가]를 누르지 않아도 저장할 수 있게)
  const updateDraft = useCallback((field, value) => {
    if (!isNewRef.current && !selectedEmailRef.current && companyid && canCreateUser) {
      isNewRef.current = true;
      setIsNew(true);
    }
    setDraft((current) => ({ ...current, [field]: value }));
  }, [canCreateUser, companyid]);

  // 새 계정: 이메일을 넣으면 어떻게 등록될지 서버에 미리 확인 (new · site · exists · taken)
  //  site = 같은 법인 그룹 다른 고객사의 로그인 계정 → 사업장 계정(비밀번호 없음, 이름 · 권한은 원래 계정 것으로 채움)
  const [emailCheck, setEmailCheck] = useState(null);
  const checkEmail = useCallback(async (targetEmail) => {
    const { data } = await axios.get('/api/company-users/email-check', { ...authConfig(), params: { companyid, email: targetEmail } });
    const result = { ...data, email: targetEmail.toLowerCase() };
    setEmailCheck(result);
    if (result.status === 'site') {
      setDraft((current) => ({ ...current, username: current.username || result.username, authority: result.authority, password: '' }));
    }
    return result;
  }, [companyid]);
  const draftEmail = String(draft.email ?? '').trim();
  useEffect(() => {
    setEmailCheck(null);
    if (!isNew || !companyid || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(draftEmail)) return undefined;
    const timer = window.setTimeout(() => { checkEmail(draftEmail).catch(() => setEmailCheck(null)); }, 400);
    return () => window.clearTimeout(timer);
  }, [checkEmail, companyid, draftEmail, isNew]);
  const checked = emailCheck && emailCheck.email === draftEmail.toLowerCase() ? emailCheck : null;
  const addingSite = isNew && checked?.status === 'site';
  const emailError = isNew && checked?.status === 'exists' ? '이 고객사에 이미 있는 계정입니다.'
    : isNew && checked?.status === 'taken' ? '이미 등록된 이메일입니다.' : null;

  const generateTemporaryPassword = useCallback(() => {
    const bytes = new Uint8Array(12);
    window.crypto.getRandomValues(bytes);
    const randomPart = window.btoa(String.fromCharCode(...bytes)).replace(/[+/=]/g, '').slice(0, 12);
    updateDraft('password', `S119!${randomPart}`);
    notifications.show({
      title: '임시 비밀번호 생성',
      message: '저장한 뒤 새 비밀번호를 사용자에게 안전하게 전달해 주세요.',
      color: 'blue',
    });
  }, [updateDraft]);

  // 결재자 사용중지 경고 (서버 409 APPROVER_DEACTIVATE): 확인하면 confirm_approver_deactivate 로 다시 저장
  const [deactivateWarning, setDeactivateWarning] = useState(null);
  const handleSave = useCallback(async (options) => {
    const confirmDeactivate = options?.confirmDeactivate === true;   // 리본 [저장]은 이벤트를 넘기므로 true 일 때만
    if (isSubmaster && !isNew && readOnlyExisting) {
      notifications.show({ title: '수정할 수 없습니다', message: '고객사 관리자는 고객사 관리자 또는 일반 사용자 계정만 수정할 수 있습니다.', color: 'orange' });
      return;
    }
    const username = String(draft.username ?? '').trim();
    const email = String(draft.email ?? '').trim();
    const password = String(draft.password ?? '');
    // 새 계정은 저장 전에 이메일을 한 번 더 확인한다 (입력 직후 바로 저장해 확인 전인 경우 · 비밀번호를 넣었는데 사업장 계정인 경우)
    let site = addingSite;
    if (isNew && email) {
      let result = checked;
      if (!result) {
        try { result = await checkEmail(email); } catch { result = null; }
      }
      if (result?.status === 'exists' || result?.status === 'taken') {
        notifications.show({ title: '이메일 확인', message: result.status === 'exists' ? '이 고객사에 이미 있는 계정입니다.' : '이미 등록된 이메일입니다.', color: 'orange' });
        return;
      }
      if (result?.status === 'site' && !addingSite) {
        notifications.show({ title: '사업장 계정', message: `${result.home_companyname} 계정이라 사업장 계정으로 채웠으니, 내용을 확인하고 다시 저장해 주세요.`, color: 'blue' });
        return;
      }
      site = result?.status === 'site';
    }
    if (!companyid || !username || !email || (isNew && !password && !site)) {
      notifications.show({ title: '필수값 확인', message: '고객사, 사용자명, 이메일과 신규 계정 비밀번호를 입력해 주세요.', color: 'red' });
      return;
    }
    if (isNew && !canCreateUser) {
      notifications.show({ title: '계정 등록 불가', message: '고객사 이용 상태와 라이선스 개수를 확인해 주세요.', color: 'orange' });
      return;
    }
    if (saveInProgressRef.current) return;
    saveInProgressRef.current = true;
    setSaving(true);
    try {
      const payload = {
        companyid,
        companyname: '',
        username,
        email,
        authority: draft.authority || 'USER',
        useyn: isSubmaster && isNew ? 'Y' : draft.useyn || 'Y',
        password: site ? '' : password,
        ...(confirmDeactivate ? { confirm_approver_deactivate: true } : {}),
      };
      const { data } = isNew
        ? await axios.post('/api/company-users', payload, authConfig())
        : await axios.put('/api/company-users', { ...payload, original_email: selectedEmail }, authConfig());
      const updatingSelf = isSubmaster && selectedEmail.toLowerCase() === currentEmail;
      if (updatingSelf && (
        data.item.email.toLowerCase() !== currentEmail
        || data.item.authority !== 'SUBMASTER'
        || data.item.useyn !== 'Y'
      )) {
        const changedToUser = data.item.authority === 'USER';
        notifications.show({
          title: changedToUser ? '권한 변경 완료' : '계정 정보 변경 완료',
          message: changedToUser
            ? '일반 사용자로 권한이 변경되었습니다. 다시 로그인해 주세요.'
            : '로그인 정보가 변경되었습니다. 다시 로그인해 주세요.',
          color: 'teal',
        });
        ['access_token', 'user_name', 'user_email', 'user_company', 'user_companyname', 'user_authority'].forEach((key) => localStorage.removeItem(key));
        navigate('/login');
        return;
      }
      if (updatingSelf) localStorage.setItem('user_name', data.item.username);
      isNewRef.current = false;
      selectedEmailRef.current = data.item.email;
      setIsNew(false);
      setSelectedEmail(data.item.email);
      setDraft({ ...data.item, password: '' });
      notifications.show({
        title: isNew ? '계정 등록 완료' : '계정 수정 완료',
        // 새 계정은 메뉴 권한 없이 시작한다 (플랫폼 관리자 제외)
        message: isNew && data.item.authority !== 'MASTER'
          ? `${data.item.username} 계정을 저장했습니다. 메뉴권한관리에서 사용할 메뉴를 부여해 주세요.`
          : `${data.item.username} 계정을 저장했습니다.`,
        color: 'teal',
        autoClose: isNew ? 7000 : undefined,
      });
      window.dispatchEvent(new Event('menu-permissions-changed'));   // 사업장 계정을 추가 · 사용중지하면 상단 사업장 전환 목록이 바뀐다
      await Promise.all([loadUsers(companyid, data.item.email, true), loadCompanies()]);
    } catch (error) {
      const detail = error?.response?.data?.detail;
      if (error?.response?.status === 409 && detail?.code === 'APPROVER_DEACTIVATE') {
        setDeactivateWarning(detail);   // 결재자 사용중지 → 확인 창
      } else {
        notifications.show({ title: '저장 실패', message: errorMessage(error, '고객사 계정을 저장하지 못했습니다.'), color: 'red' });
      }
    } finally {
      saveInProgressRef.current = false;
      setSaving(false);
    }
  }, [addingSite, canCreateUser, checkEmail, checked, companyid, currentEmail, draft, isNew, isSubmaster, loadCompanies, loadUsers, navigate, readOnlyExisting, selectedEmail]);

  const handleDelete = useCallback(() => {
    if (!companyid || !selectedEmail || isNew) return;
    const target = users.find((item) => item.email === selectedEmail);
    if (!target) return;
    if (isSubmaster && (!['USER', 'SUBMASTER'].includes(target.authority) || selectedEmail.toLowerCase() === currentEmail)) {
      notifications.show({ title: '삭제할 수 없습니다', message: '본인 계정은 삭제할 수 없습니다.', color: 'red' });
      return;
    }

    setDeleteTarget(target);
  }, [companyid, currentEmail, isNew, isSubmaster, selectedEmail, users]);

  // 삭제 확인 창(매입등록과 같은 공통 디자인)에서 '삭제'를 눌렀을 때
  const confirmDelete = useCallback(async () => {
    const target = deleteTarget;
    if (!target || !companyid) return;
    setDeleting(true);
    try {
      await axios.delete('/api/company-users', {
        ...authConfig(),
        params: { companyid, email: target.email },
      });
      selectedEmailRef.current = '';
      isNewRef.current = false;
      setSelectedEmail('');
      setIsNew(false);
      setDraft({ ...emptyUser(), companyid });
      setDeleteTarget(null);
      notifications.show({ title: '계정 삭제 완료', message: `${target.username} 계정을 삭제했습니다.`, color: 'teal' });
      window.dispatchEvent(new Event('menu-permissions-changed'));   // 상단 사업장 전환 목록 · 내 메뉴를 바로 다시 읽는다
      await Promise.all([loadUsers(companyid, ''), loadCompanies()]);
    } catch (error) {
      setDeleteTarget(null);
      notifications.show({ title: '삭제 실패', message: errorMessage(error, '고객사 계정을 삭제하지 못했습니다.'), color: 'red' });
    } finally {
      setDeleting(false);
    }
  }, [companyid, deleteTarget, loadCompanies, loadUsers]);

  useErpPageRibbon({
    onSearch: () => loadUsers(companyid),
    onAdd: handleAdd,
    // 아무 계정도 고르지 않았는데 입력한 내용이 있으면(등록할 수 없는 고객사) 저장을 누를 때 이유를 알려 준다
    onSave: saving || (isSubmaster && !isNew && readOnlyExisting) ? undefined
      : !isNew && !selectedEmail ? (draft.email || draft.username ? explainCannotCreate : undefined)
        : handleSave,
    onDelete: !isNew && selectedEmail && !deleting && (isPlatformMaster || canSubmasterDeleteSelected) ? handleDelete : undefined,
    showExcel: false,
    useSaveColor: false,
  });

  const pageCount = Math.max(1, Math.ceil(users.length / pageSize));
  const currentPage = Math.min(page, pageCount);
  const pagedUsers = useMemo(
    () => users.slice((currentPage - 1) * pageSize, currentPage * pageSize),
    [currentPage, pageSize, users],
  );
  const remainingSeats = companyInfo
    ? Math.max(0, Number(companyInfo.licensed_seats || 0) - Number(companyInfo.active_users || 0))
    : 0;

  return (
    <Box className={`${simpleTheme.simple} ${simpleTheme.noIcons} ${sharedClasses.pageShell} ${classes.page}`}>
      <Box component="nav" className={classes.breadcrumb}>
        <Text component="span" className={classes.breadcrumbParent}>관리</Text>
        <Text component="span" className={classes.breadcrumbChevron}>›</Text>
        <Text component="span" className={classes.breadcrumbCurrent}>계정관리</Text>
      </Box>

      <div className={classes.workspace}>
        <Paper className={classes.listPanel} withBorder>
          <Group className={classes.panelHeader} justify="space-between" wrap="wrap">
            <Group gap={8} wrap="nowrap">
              <span className={classes.titleIcon}><IconUsersGroup size={15} /></span>
              <Text className={classes.sectionTitle} fw={700}>고객사 계정 목록</Text>
              <Badge className={classes.countBadge} variant="light" color="gray" radius="sm">{users.length.toLocaleString('ko-KR')}건</Badge>
            </Group>
            {companyInfo && (
              <span className={classes.seatText}>
                <span className={companyInfo.company_status === 'ACTIVE' ? classes.seatStatusOn : classes.seatStatusOff}>
                  {COMPANY_STATUS_LABELS[companyInfo.company_status] || companyInfo.company_status}
                </span>
                <i className={classes.seatDivider} aria-hidden="true" />
                활성 계정 <b>{Number(companyInfo.active_users || 0).toLocaleString('ko-KR')}</b>명
                <i className={classes.seatDivider} aria-hidden="true" />
                라이선스 <b>{Number(companyInfo.licensed_seats || 0).toLocaleString('ko-KR')}</b>개
              </span>
            )}
          </Group>
          <Group className={classes.searchBar} gap={8} align="flex-end" wrap="nowrap">
            {canPickCompany ? (
            <Select
              className={classes.companySelect}
              label="고객사"
              placeholder="고객사 선택"
              leftSection={<IconBuilding size={15} />}
              data={companies.map((company) => ({ value: company.companyid, label: `${company.companyid} - ${company.companyname}` }))}
              renderOption={({ option }) => {
                const company = companies.find((item) => item.companyid === option.value);
                return company ? (
                  <Group gap="sm" wrap="nowrap">
                    <Text size="xs" fw={600}>{company.companyid}</Text>
                    <Text size="xs" truncate>{company.companyname}</Text>
                  </Group>
                ) : option.label;
              }}
              value={companyid || null}
              onChange={(value) => {
                const selected = companies.find((company) => company.companyid === value);
                setCompanyname(selected?.companyname || '');
                setCompanyid(value || '');
              }}
              dropdownOpened={companyDropdownOpen}
              onDropdownOpen={() => setCompanyDropdownOpen(true)}
              onDropdownClose={() => setCompanyDropdownOpen(false)}
              onMouseDown={() => { companyDropdownWasOpen.current = companyDropdownOpen; }}
              onClick={() => setCompanyDropdownOpen(!companyDropdownWasOpen.current)}
              searchable
              allowDeselect={false}
              disabled={loadingCompanies}
            />
            ) : (
              <TextInput
                className={classes.companySelect}
                label="고객사"
                leftSection={<IconBuilding size={15} />}
                value={`${companyid} - ${companyInfo?.companyname || ''}`}
                readOnly
                disabled
              />
            )}
          </Group>
          <ScrollArea className={classes.tableWrap} type="always" scrollbars="xy" scrollbarSize={12}>
            <Table className={`${sharedClasses.table} ${classes.table}`} highlightOnHover style={{ width: `max(100%, ${userCols.tableWidth}px)` }}>
              <colgroup>
                {USER_COLUMNS.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: userCols.widthOf(column) }} />)}
              </colgroup>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th className={pickerClasses.resizableHead}>사용자 코드<ColumnResizeHandle column={USER_COLUMNS[0]} columns={userCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>사용자명<ColumnResizeHandle column={USER_COLUMNS[1]} columns={userCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>이메일<ColumnResizeHandle column={USER_COLUMNS[2]} columns={userCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>로그인 고객사<ColumnResizeHandle column={USER_COLUMNS[3]} columns={userCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>권한<ColumnResizeHandle column={USER_COLUMNS[4]} columns={userCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>사용여부<ColumnResizeHandle column={USER_COLUMNS[5]} columns={userCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>등록일자<ColumnResizeHandle column={USER_COLUMNS[6]} columns={userCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>등록자<ColumnResizeHandle column={USER_COLUMNS[7]} columns={userCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>수정일자<ColumnResizeHandle column={USER_COLUMNS[8]} columns={userCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>수정자<ColumnResizeHandle column={USER_COLUMNS[9]} columns={userCols} /></Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {pagedUsers.length ? pagedUsers.map((user) => (
                  <Table.Tr
                    key={`${user.companyid}:${user.email}`}
                    className={selectedEmail === user.email ? classes.selectedRow : ''}
                    onClick={() => handleSelectUser(user)}
                  >
                    <Table.Td title={user.usercode || ''}>{user.usercode || ''}</Table.Td>
                    <Table.Td className={classes.nameCell} title={user.home_companyid ? `사업장 계정 · 로그인 계정: ${user.home_companyname || user.home_companyid}` : user.username}>
                      {user.username}
                    </Table.Td>
                    <Table.Td title={user.email}>{user.email}</Table.Td>
                    <Table.Td title={user.home_companyid ? `${user.home_companyname || ''} (${user.home_companyid})` : ''}>{user.home_companyid ? (user.home_companyname || user.home_companyid) : '-'}</Table.Td>
                    <Table.Td>
                      <Badge size="sm" variant="light" radius="sm" color={AUTHORITY_COLORS[user.authority] || 'gray'}>
                        {AUTHORITY_LABELS[user.authority] || user.authority || AUTHORITY_LABELS.USER}
                      </Badge>
                    </Table.Td>
                    <Table.Td style={{ textAlign: 'center' }}>
                      <Badge size="sm" variant="light" color={user.useyn === 'Y' ? 'teal' : 'gray'}>
                        {user.useyn === 'Y' ? '사용중' : '사용중지'}
                      </Badge>
                    </Table.Td>
                    <Table.Td title={listDateTime(user.createdat)}>{listDateTime(user.createdat)}</Table.Td>
                    <Table.Td title={user.created_by || ''}>{user.created_by || ''}</Table.Td>
                    <Table.Td title={listDateTime(user.updatedat)}>{listDateTime(user.updatedat)}</Table.Td>
                    <Table.Td title={user.updated_by || ''}>{user.updated_by || ''}</Table.Td>
                  </Table.Tr>
                )) : (
                  <Table.Tr className={classes.emptyRow}>
                    <Table.Td colSpan={USER_COLUMNS.length} className={classes.emptyCell}>
                      <div className={classes.empty}>
                        <span className={classes.emptyIcon}>
                          {loadingUsers ? <IconSearch size={20} /> : companyid ? <IconInbox size={22} /> : <IconBuilding size={20} />}
                        </span>
                        <strong>{loadingUsers ? '조회 중...' : companyid ? '등록된 계정이 없습니다.' : '고객사를 선택해 주세요.'}</strong>
                      </div>
                    </Table.Td>
                  </Table.Tr>
                )}
              </Table.Tbody>
            </Table>
          </ScrollArea>
          <Group className={classes.paginationBar} justify="space-between" wrap="wrap">
            <Group gap="xs" wrap="nowrap">
              <Text component="span" className={classes.totalText}>총 <b>{users.length.toLocaleString('ko-KR')}</b>건</Text>
              <Select
                aria-label="페이지당 표시 건수"
                data={PAGE_SIZE_OPTIONS}
                value={String(pageSize)}
                w={96}
                size="xs"
                allowDeselect={false}
                onChange={(value) => {
                  if (!value) return;
                  pageSizeRef.current = Number(value);
                  setPageSize(Number(value));
                  setPage(1);
                }}
              />
              <Text component="span" className={classes.seatHint}>
                {companyInfo?.company_status === 'ACTIVE'
                  ? <>남은 계정 <b>{Number(remainingSeats || 0).toLocaleString('ko-KR')}</b>개</>
                  : 'ACTIVE 고객사만 계정 등록 가능'}
              </Text>
            </Group>
            <Pagination size="sm" color="red" withEdges value={currentPage} total={pageCount} onChange={setPage} disabled={loadingUsers || !users.length} />
          </Group>
        </Paper>

        <Paper className={classes.formPanel} withBorder>
          <Group className={classes.panelHeader} justify="space-between" wrap="nowrap">
            <Group gap={8} wrap="nowrap">
              <Text className={classes.sectionTitle} fw={700}>사용자 계정 정보</Text>
              <Badge variant="light" radius="sm" color={isNew ? 'red' : 'gray'}>
                {isNew ? '신규 등록' : selectedEmail ? '수정' : '선택 대기'}
              </Badge>
            </Group>
            {companyid && (
              <Button
                size="xs"
                variant="default"
                className={classes.softButton}
                leftSection={<IconKey size={14} />}
                onClick={() => {
                  if (selectedEmail && String(draft.authority || '').toUpperCase() === 'MASTER') {
                    notifications.show({
                      title: '메뉴 권한 설정 불필요',
                      message: '플랫폼 관리자는 모든 메뉴 권한을 가지고 있어 개별 메뉴 권한을 설정하지 않습니다.',
                      color: 'red',
                    });
                    return;
                  }
                  navigate('/UserMenu', {
                    state: { companyid, useremail: selectedEmail || undefined },
                  });
                }}
              >
                메뉴 권한
              </Button>
            )}
          </Group>
          <ScrollArea className={classes.formBody} type="auto">
            <div className={classes.formSections}>
              <section className={classes.formSection}>
                <div className={classes.formSectionHead}><IconBuilding size={15} />소속 고객사</div>
                <div className={classes.formGrid}>
                  <TextInput label="고객사코드" value={companyid} readOnly disabled />
                  <TextInput
                    label="고객사명"
                    withAsterisk
                    value={companyname}
                    maxLength={100}
                    readOnly
                    disabled
                  />
                </div>
              </section>

              <section className={classes.formSection}>
                <div className={classes.formSectionHead}>
                  <IconUserCircle size={15} />계정 정보
                  {readOnlyExisting && <span className={classes.formSectionHint}>조회 전용 계정</span>}
                </div>
                <div className={classes.formGrid}>
                  {/* 사용자 코드: 회사별 내부 관리 코드 (001, 002, …) — 저장할 때 서버가 부여, 바꿀 수 없음 */}
                  <TextInput label="사용자 코드" value={draft.usercode || ''} placeholder="저장 시 자동 부여" readOnly disabled />
                  <TextInput label="사용자명" withAsterisk value={draft.username} onChange={(event) => updateDraft('username', event.currentTarget.value)} maxLength={20} disabled={readOnlyExisting} />
                  <TextInput label="이메일" withAsterisk type="email" value={draft.email} onChange={(event) => updateDraft('email', event.currentTarget.value)} maxLength={50}
                    error={emailError} disabled={readOnlyExisting || Boolean(draft.home_companyid)} />
                  <Select
                    label="권한"
                    withAsterisk
                    data={addingSite
                      ? [{ value: checked.authority, label: AUTHORITY_LABELS[checked.authority] || checked.authority }]   // 추가할 때는 원래 계정 등급 그대로 (저장 뒤 수정)
                      : draft.home_companyid
                      ? [   // 사업장 계정: 추가할 때 원래 계정 등급을 복사, 이후 여기서 바꿈 (플랫폼 관리자는 모스코 계정을 추가한 경우만)
                        ...(draft.home_companyid === '001' && (isPlatformMaster || draft.authority === 'MASTER') ? [{ value: 'MASTER', label: '플랫폼 관리자' }] : []),
                        { value: 'SUBMASTER', label: '고객사 관리자' },
                        { value: 'USER', label: '일반 사용자' },
                      ]
                      : companyid === '001'
                      ? [
                        ...(isPlatformMaster ? [{ value: 'MASTER', label: '플랫폼 관리자' }] : []),
                        { value: 'USER', label: '일반 사용자' },
                      ]
                      : [
                        { value: 'SUBMASTER', label: '고객사 관리자' },
                        { value: 'USER', label: '일반 사용자' },
                      ]}
                    value={draft.authority || 'USER'}
                    onChange={(value) => updateDraft('authority', value || 'USER')}
                    allowDeselect={false}
                    disabled={readOnlyExisting || addingSite}
                  />
                  <Select
                    label="사용여부"
                    data={[{ value: 'Y', label: '사용중' }, { value: 'N', label: '사용중지' }]}
                    value={draft.useyn || 'Y'}
                    onChange={(value) => updateDraft('useyn', value || 'Y')}
                    allowDeselect={false}
                    disabled={isSubmaster && (isNew || readOnlyExisting)}
                  />
                </div>
              </section>

              {/* 사업장 계정: 같은 법인 그룹 다른 고객사의 로그인 계정으로 이 고객사에 들어온다. 권한 · 메뉴 · 사용 여부는 여기서 따로 관리 */}
              {!isNew && draft.home_companyid && (
                <section className={classes.formSection}>
                  <div className={classes.formSectionHead}><IconBuilding size={15} />사업장 계정</div>
                  <Text size="xs" c="dimmed">
                    {draft.home_companyname || draft.home_companyid}에서 로그인하는 계정입니다. 이메일 · 비밀번호는 {draft.home_companyname || draft.home_companyid}에서, 권한 · 메뉴는 여기서 바꿉니다.
                  </Text>
                </section>
              )}
              {addingSite && (
                <section className={classes.formSection}>
                  <div className={classes.formSectionHead}><IconBuilding size={15} />사업장 계정</div>
                  <Text size="xs" c="dimmed">
                    {checked.home_companyname} 계정을 이 고객사에서도 쓰도록 추가합니다. 비밀번호는 필요 없고, 권한 · 메뉴는 {checked.home_companyname} 계정 것으로 시작합니다.
                  </Text>
                </section>
              )}
              {isNew && !addingSite && companyInfo?.company_group && (
                <Text size="xs" c="dimmed" px={4}>
                  같은 법인 그룹 다른 고객사 계정의 이메일이면 사업장 계정으로 추가됩니다.
                </Text>
              )}

              {!draft.home_companyid && !addingSite && (isNew || (draft.email && (isPlatformMaster || (isSubmaster && !readOnlyExisting)))) && (
                <section className={classes.formSection}>
                  <div className={classes.formSectionHead}><IconLock size={15} />비밀번호</div>
                  <div className={classes.formGrid}>
                    {!isNew && isSelectedSelf ? (
                      <Text size="sm" c="dimmed" className={classes.fullWidth}>
                        본인 비밀번호: 우측 상단 계정 메뉴 › 비밀번호 변경 (현재 비밀번호 확인)
                      </Text>
                    ) : (
                    <Group className={classes.fullWidth} align="flex-end" gap="xs" wrap="nowrap">
                      <PasswordInput
                        style={{ flex: 1 }}
                        label={isNew ? '초기 비밀번호' : '새 비밀번호 / 관리자 재설정'}
                        withAsterisk={isNew}
                        description={isNew ? '초기 비밀번호를 입력해 주세요.' : <>변경할 때만 입력 후 저장해 주세요.<br />비워두면 기존 비밀번호를 유지합니다.</>}
                        value={draft.password}
                        onChange={(event) => updateDraft('password', event.currentTarget.value)}
                        autoComplete="new-password"
                      />
                      <Button size="xs" variant="default" className={classes.softButton} leftSection={<IconRefresh size={14} />} onClick={generateTemporaryPassword}>
                        임시값 생성
                      </Button>
                    </Group>
                    )}
                  </div>
                </section>
              )}
            </div>
          </ScrollArea>
        </Paper>
      </div>

      <ConfirmDeleteModal opened={Boolean(deleteTarget)} onClose={() => setDeleteTarget(null)} onConfirm={confirmDelete} loading={deleting}
        title="계정을 삭제할까요?" target={deleteTarget ? `${deleteTarget.username} (${deleteTarget.email})` : ''}
        message="삭제한 계정은 더 이상 로그인할 수 없으며" note="삭제한 계정은 복구할 수 없습니다." />
      {/* 결재자 사용중지 경고: 결재선 · 대기 중인 결재가 걸린 계정 */}
      <ConfirmDeleteModal opened={Boolean(deactivateWarning)} onClose={() => setDeactivateWarning(null)} loading={saving}
        onConfirm={() => { setDeactivateWarning(null); void handleSave({ confirmDeactivate: true }); }}
        title="결재자 사용중지" icon={<IconUserOff size={24} stroke={1.8} />}
        target={draft.username ? `${draft.username} (${draft.email})` : ''} confirmLabel="사용중지" cancelLabel="취소"
        message={<>결재선 변경 필요 (결재 › 결재설정){(deactivateWarning?.short || deactivateWarning?.items || []).map((line) => <span key={line} style={{ display: 'block', marginTop: 6, textAlign: 'left' }}>· {line}</span>)}</>}
        note="" />
    </Box>
  );
}
