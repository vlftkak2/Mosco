import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { apiErrorMessage } from '../../utils/apiError';
import { loadMaster, peekMaster } from '../../utils/masterCache';

// 관리할 수 있는 고객사 목록: 지난번 목록으로 바로 그리고 첫 고객사 사용자를 곧바로 부른다 (목록 응답을 기다리지 않음). 서버 값으로 곧 바뀐다.
const MENU_COMPANIES_KEY = 'user-menu:companies';
import usePageReactivated from '../../components/common/usePageReactivated';
import {
  Badge, Box, Checkbox, Group, Pagination, Paper, ScrollArea, Select, Table, Text, TextInput,
} from '@mantine/core';
import { notifications } from '@mantine/notifications';
import {
  IconBuilding, IconInbox, IconSearch, IconShieldLock, IconUsersGroup,
} from '@tabler/icons-react';
import { useLocation } from 'react-router-dom';
import useErpPageRibbon from '../../components/common/useErpPageRibbon';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import { ColumnResizeHandle, pickerClasses, useResizableColumns } from '../../components/common/PickerModal';
import simpleTheme from '../../styles/pages/SimpleTheme.module.css';
import classes from '../../styles/pages/UserMenu.module.css';


const authConfig = () => ({
  headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` },
});

const errorMessage = (error, fallback) => apiErrorMessage(error, fallback);

const AUTHORITY_LABELS = {
  MASTER: '플랫폼 관리자',
  SUBMASTER: '고객사 관리자',
  USER: '일반 사용자',
};

const STATUS_LABELS = {
  PENDING: '승인대기',
  ACTIVE: '이용중',
  SUSPENDED: '이용정지',
  CLOSED: '종료',
};

const AUTHORITY_COLORS = { MASTER: 'red', SUBMASTER: 'indigo', USER: 'gray' };
const PAGE_SIZE_OPTIONS = [15, 20, 50, 100].map((value) => ({ value: String(value), label: `${value}개씩` }));
const DEFAULT_PAGE_SIZE = 15;

// 화면 표시용 묶음: 사이드 메뉴의 대메뉴 구성과 같은 순서 (권한 저장 값과는 무관)
const MENU_SECTIONS = [
  // 네비게이션과 같은 묶음 · 순서 (2026-12-08 메뉴 개편 3단계). 묶음 안의 순서는 메뉴 카탈로그 sort_order (0049 · 0058)
  // 모스코 전용 메뉴는 서버가 모스코(001) 직원을 고를 때만 내려준다
  { label: '메인', menuids: ['HOME', 'AI_ASSISTANT', 'PAYROLL_MY', 'EAPPROVAL_LEAVE'] },
  // 메뉴(화면) 하나에 권한 하나 (0028). 결재설정만 구역이 둘이라 권한도 둘 (전자결재 · 승인 통제)
  {
    label: '결재',
    menuids: ['EAPPROVAL', 'EAPPROVAL_DRAFTS', 'EAPPROVAL_MINE', 'EAPPROVAL_INBOX', 'EAPPROVAL_DONE', 'EAPPROVAL_FORM_MANAGE', 'EAPPROVAL_FORM', 'CONTROL_MANAGEMENT'],
  },
  { label: '매입', menuids: ['INBOUND_REGISTER', 'INBOUND_RETURN', 'INBOUND_SEARCH'] },
  { label: '재고', menuids: ['STOCK_CURRENT', 'STOCK_HISTORY', 'STOCK_INITIAL', 'INOUTMOVE_REGISTER', 'INOUTMOVE_SEARCH'] },
  {
    label: '가공',
    menuids: ['AI_ORDER_RECOGNITION', 'AI_ORDER_MANAGEMENT', 'AI_OPTIMIZATION', 'ITEM_PROCESS_REGISTER', 'ITEM_PROCESS_SEARCH', 'ITEM_PROCESS_MASTER'],
  },
  { label: '매출', menuids: ['GROSS_PROFIT_DASHBOARD', 'OUTBOUND_REGISTER', 'OUTBOUND_RETURN', 'OUTBOUND_SEARCH', 'GROSS_PROFIT', 'TAX_INVOICE'] },
  { label: '자금', menuids: ['CUSTOMER_BALANCE_DASHBOARD', 'RECEIPT_PAYMENT', 'RECEIPT_PAYMENT_SEARCH', 'INSTRUMENT_STATUS', 'CUSTOMER_LEDGER'] },
  { label: '인사', menuids: ['USER_MANAGEMENT', 'PAYROLL', 'PAYROLL_LEDGER', 'PAYROLL_ITEMS', 'EAPPROVAL_LEAVE_LEDGER', 'EAPPROVAL_LEAVE_SETTING'] },
  { label: '게시판', menuids: ['NOTICE', 'CUSTOMER_SUPPORT'] },
  {
    label: '설정',
    menuids: ['WORKPLACE_MANAGEMENT', 'DATA_CODE', 'DATA_ITEM', 'DATA_CUSTOMER', 'COMPANY_USER_MANAGEMENT', 'USER_MENU_PERMISSION', 'MONTH_CLOSING',
      'PLAN_USAGE'],
  },
  // 어드민 = 모스코 운영 메뉴 (모스코 전용 · 모스코와 모스코 사업장 계정을 고를 때만 보임). 메인의 AI 업무비서처럼 다른 묶음의 모스코 전용 메뉴는 제자리에 두고 '모스코 전용' 표시만
  { label: '어드민', menuids: ['COMPANY_REGISTRATION', 'PREPAID_BALANCE', 'AI_COST', 'LICENSE_REVENUE', 'SHARED_STOCK', 'TAX_INVOICE_USAGE'], platform: true },
];
const PLATFORM_SECTION = MENU_SECTIONS.findIndex((section) => section.platform);
const MENU_SECTION_BY_ID = Object.fromEntries(
  MENU_SECTIONS.flatMap((section, index) => section.menuids.map((menuid) => [menuid, index])),
);
const OTHER_SECTION_LABEL = '기타';
const permKey = (companyid, email) => `${companyid || ''}|${String(email || '').toLowerCase()}`;


const MENU_USER_COLUMNS = [
  { key: 'usercode', label: '사용자 코드', width: 90 },
  { key: 'username', label: '사용자명', width: 130 },
  { key: 'email', label: '이메일', width: 240 },
  { key: 'authority', label: '권한', width: 110 },
  { key: 'useyn', label: '사용여부', width: 90 },
];
const PERM_COLUMNS = [
  { key: 'menu', label: '메뉴', width: 240 },
  { key: 'access', label: '접근', width: 84, minWidth: 70 },
  { key: 'status', label: '운영상태', width: 88 },
  { key: 'created_at', label: '등록일자', width: 140 },
  { key: 'created_by', label: '등록자', width: 90 },
  { key: 'updated_at', label: '수정일자', width: 140 },
  { key: 'updated_by', label: '수정자', width: 90 },
];
// 등록일자 · 수정일자: YYYY-MM-DD HH:mm
const pad2 = (value) => String(value).padStart(2, '0');
const dateTimeText = (value) => {
  const date = value ? new Date(value) : null;
  return date && !Number.isNaN(date.getTime())
    ? `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(date.getHours())}:${pad2(date.getMinutes())}` : '';
};

// 메뉴 한 줄: 값(글자 · 숫자)만 받아 같은 값이면 다시 그리지 않는다 → 사용자를 바꿀 때 체크가 바뀐 줄만 그린다
const MenuPermissionRow = memo(function MenuPermissionRow({
  menuid, menuname, useyn, locked, lockedReason, lockTag, platformTag, checked, disabled,
  createdAt, createdBy, updatedAt, updatedBy, onToggle,
}) {
  const active = useyn === 'Y';
  return (
    <Table.Tr
      className={active ? '' : classes.inactiveMenuRow}
      title={active ? undefined : '이 메뉴는 지금 사용중지 상태라 권한을 주어도 화면에 보이지 않습니다.'}
    >
      <Table.Td className={classes.nameCell} title={menuname}><span className={classes.treeMark}>└</span>{menuname}
        {platformTag && <span className={classes.platformTag}>모스코 전용</span>}
        {lockTag && <span className={classes.platformTag} title={lockedReason}>{lockTag}</span>}</Table.Td>
      <Table.Td className={classes.checkColumn}>
        <Checkbox size="xs" color="red" radius={3}
          checked={checked}
          disabled={disabled}
          title={locked ? lockedReason : undefined}
          onChange={(event) => onToggle(menuid, event.currentTarget.checked)}
          onClick={(event) => event.stopPropagation()}
          aria-label={`${menuname} 접근 허용`} />
      </Table.Td>
      <Table.Td className={`${classes.statusColumn} ${active ? classes.statusOn : classes.statusOff}`}>{active ? '사용중' : '사용중지'}</Table.Td>
      <Table.Td className={classes.auditCell}>{dateTimeText(createdAt)}</Table.Td>
      <Table.Td className={classes.auditCell} title={createdBy || ''}>{createdBy || ''}</Table.Td>
      <Table.Td className={classes.auditCell}>{dateTimeText(updatedAt)}</Table.Td>
      <Table.Td className={classes.auditCell} title={updatedBy || ''}>{updatedBy || ''}</Table.Td>
    </Table.Tr>
  );
});

export default function UserMenu() {
  // 표 열: 머리글 오른쪽 끝을 끌어 너비 조절 (두 번 누르면 기본 너비)
  const userCols = useResizableColumns(MENU_USER_COLUMNS);
  const permCols = useResizableColumns(PERM_COLUMNS);
  const location = useLocation();
  // 모스코(001) 직원이 메뉴권한관리 권한을 받으면 전체 고객사, 다른 회사 직원은 자기 회사만 (서버 규칙과 같게)
  const isPlatformMaster = (localStorage.getItem('user_company') || '') === '001';
  const [companies, setCompanies] = useState(() => peekMaster(MENU_COMPANIES_KEY) || []);
  const [companyid, setCompanyid] = useState(() => (
    isPlatformMaster
      ? location.state?.companyid || peekMaster(MENU_COMPANIES_KEY)?.[0]?.companyid || ''
      : localStorage.getItem('user_company') || ''
  ));
  const [companyInfo, setCompanyInfo] = useState(null);
  const [users, setUsers] = useState([]);
  const [selectedEmail, setSelectedEmail] = useState('');
  const [menus, setMenus] = useState([]);
  const [selectedMenuids, setSelectedMenuids] = useState([]);
  // 오른쪽 표가 지금 누구의 권한인지: 선택한 사용자와 다르면(응답 전) 표를 비우고 저장을 막는다
  const [menusKey, setMenusKey] = useState('');
  const [loadingCompanies, setLoadingCompanies] = useState(false);
  const [loadingUsers, setLoadingUsers] = useState(false);
  const [loadingMenus, setLoadingMenus] = useState(false);
  const [saving, setSaving] = useState(false);
  const preferredEmailRef = useRef(location.state?.useremail || '');
  const [userPage, setUserPage] = useState(1);
  const [userPageSize, setUserPageSize] = useState(DEFAULT_PAGE_SIZE);
  const userPageSizeRef = useRef(DEFAULT_PAGE_SIZE);

  const selectedCompany = useMemo(
    () => companies.find((company) => company.companyid === companyid) || companyInfo,
    [companies, companyInfo, companyid],
  );
  const selectedUser = useMemo(
    () => users.find((user) => user.email === selectedEmail && user.companyid === companyid) || null,
    [companyid, selectedEmail, users],
  );
  const permsReady = Boolean(selectedUser) && menusKey === permKey(companyid, selectedUser.email);
  const shownMenus = useMemo(() => (permsReady ? menus : []), [menus, permsReady]);
  const selectedMenuSet = useMemo(() => new Set(selectedMenuids), [selectedMenuids]);
  // 잠긴 메뉴(고객사의 계정관리 · 메뉴권한관리: 권한으로 정해짐)는 체크를 바꿀 수 없고 저장에서도 뺀다
  const editableMenus = useMemo(() => shownMenus.filter((menu) => !menu.locked), [shownMenus]);
  const lockedGrantedIds = useMemo(() => shownMenus.filter((menu) => menu.locked && menu.granted).map((menu) => menu.menuid), [shownMenus]);
  const allSelected = editableMenus.length > 0 && editableMenus.every((menu) => selectedMenuSet.has(menu.menuid));
  const partiallySelected = editableMenus.some((menu) => selectedMenuSet.has(menu.menuid)) && !allSelected;
  const menuGroups = useMemo(() => {
    const groups = new Map();
    shownMenus.forEach((menu) => {
      const index = MENU_SECTION_BY_ID[menu.menuid] ?? MENU_SECTIONS.length;
      if (!groups.has(index)) {
        groups.set(index, { key: index, label: MENU_SECTIONS[index]?.label || OTHER_SECTION_LABEL, items: [] });
      }
      groups.get(index).items.push(menu);
    });
    return Array.from(groups.values()).sort((a, b) => a.key - b.key);
  }, [shownMenus]);
  const userPageCount = Math.max(1, Math.ceil(users.length / userPageSize));
  const currentUserPage = Math.min(userPage, userPageCount);
  const pagedUsers = useMemo(
    () => users.slice((currentUserPage - 1) * userPageSize, currentUserPage * userPageSize),
    [currentUserPage, userPageSize, users],
  );

  const loadCompanies = useCallback(async () => {
    setLoadingCompanies(true);
    try {
      const rows = await loadMaster(MENU_COMPANIES_KEY, async () => {
        const { data } = await axios.get('/api/user-menu/companies', authConfig());
        return data.items || [];
      });
      setCompanies(rows);
      setCompanyid((current) => (
        rows.some((row) => row.companyid === current)
          ? current
          : rows[0]?.companyid || ''
      ));
    } catch (error) {
      setCompanies([]);
      setCompanyid('');
      if (![401, 403].includes(error.response?.status)) {
        notifications.show({
          title: '고객사 조회 실패',
          message: errorMessage(error, '관리 가능한 고객사를 불러오지 못했습니다.'),
          color: 'red',
        });
      }
    } finally {
      setLoadingCompanies(false);
    }
  }, []);

  const loadUsers = useCallback(async (targetCompanyid, preferredEmail = '') => {
    if (!targetCompanyid) {
      setCompanyInfo(null);
      setUsers([]);
      setUserPage(1);
      setSelectedEmail('');
      return;
    }
    setLoadingUsers(true);
    setUsers([]);
    setUserPage(1);
    setSelectedEmail('');
    setMenus([]);
    setSelectedMenuids([]);
    setMenusKey('');
    latestPermKeyRef.current = '';
    shownKeyRef.current = '';
    try {
      const { data } = await axios.get('/api/user-menu/users', {
        ...authConfig(),
        params: { companyid: targetCompanyid },
      });
      const rows = data.items || [];
      const selected = rows.find((row) => row.email === preferredEmail) || rows[0] || null;
      setCompanyInfo(data.company || null);
      setUsers(rows);
      // 선택된 사용자가 있는 페이지를 보여준다
      const selectedIndex = selected ? rows.indexOf(selected) : -1;
      setUserPage(selectedIndex >= 0 ? Math.floor(selectedIndex / userPageSizeRef.current) + 1 : 1);
      setSelectedEmail(selected?.email || '');
    } catch (error) {
      setCompanyInfo(null);
      notifications.show({
        title: '사용자 조회 실패',
        message: errorMessage(error, '고객사 계정을 불러오지 못했습니다.'),
        color: 'red',
      });
    } finally {
      setLoadingUsers(false);
    }
  }, []);

  // 사용자별 권한은 한 번 읽으면 기억해 두고(조회·고객사 변경·탭 복귀 때 비움), 목록에 마우스를 올리면 미리 읽는다 → 사용자를 바꾸면 바로 보인다
  const permCacheRef = useRef(new Map());
  const permInflightRef = useRef(new Map());
  const permCacheGenRef = useRef(0);
  const latestPermKeyRef = useRef('');
  const shownKeyRef = useRef('');   // 지금 표에 그려진 권한이 누구 것인지 (같은 값을 다시 넣어 표를 또 그리지 않게)
  const showPermissionRows = useCallback((key, rows) => {
    shownKeyRef.current = key;
    setMenus(rows);
    setSelectedMenuids(rows.filter((menu) => menu.granted).map((menu) => menu.menuid));
    setMenusKey(key);
  }, []);
  const clearPermCache = useCallback(() => {
    permCacheGenRef.current += 1;
    permCacheRef.current.clear();
    permInflightRef.current.clear();
  }, []);
  const fetchPermissionRows = useCallback((targetCompanyid, useremail) => {
    const key = permKey(targetCompanyid, useremail);
    if (permCacheRef.current.has(key)) return Promise.resolve(permCacheRef.current.get(key));
    if (permInflightRef.current.has(key)) return permInflightRef.current.get(key);
    const generation = permCacheGenRef.current;
    const request = axios.get('/api/user-menu/permissions', {
      ...authConfig(),
      params: { companyid: targetCompanyid, useremail },
    }).then(({ data }) => {
      const rows = data.items || [];
      if (generation === permCacheGenRef.current) permCacheRef.current.set(key, rows);
      return rows;
    }).finally(() => {
      if (permInflightRef.current.get(key) === request) permInflightRef.current.delete(key);
    });
    permInflightRef.current.set(key, request);
    return request;
  }, []);
  const prefetchPermissions = useCallback((useremail) => {
    if (companyid && useremail) fetchPermissionRows(companyid, useremail).catch(() => {});
  }, [companyid, fetchPermissionRows]);

  const loadPermissions = useCallback(async (targetCompanyid, useremail, { force = false } = {}) => {
    const key = permKey(targetCompanyid, useremail);
    latestPermKeyRef.current = key;
    if (!targetCompanyid || !useremail) {
      shownKeyRef.current = '';
      setMenus([]);
      setSelectedMenuids([]);
      setMenusKey('');
      return;
    }
    if (force) permCacheRef.current.delete(key);
    else if (shownKeyRef.current === key) return;   // 목록을 누를 때 기억해 둔 권한으로 이미 그렸다
    setLoadingMenus(true);
    try {
      const rows = await fetchPermissionRows(targetCompanyid, useremail);
      // 빠르게 다른 사용자를 누른 경우: 늦게 온 응답은 버린다
      if (latestPermKeyRef.current !== key) return;
      showPermissionRows(key, rows);
    } catch (error) {
      if (latestPermKeyRef.current !== key) return;
      shownKeyRef.current = '';
      setMenus([]);
      setSelectedMenuids([]);
      setMenusKey('');
      notifications.show({
        title: '메뉴 권한 조회 실패',
        message: errorMessage(error, '사용자의 메뉴 권한을 불러오지 못했습니다.'),
        color: 'red',
      });
    } finally {
      if (latestPermKeyRef.current === key) setLoadingMenus(false);
    }
  }, [fetchPermissionRows, showPermissionRows]);

  // 목록에서 사용자 선택: 기억해 둔 권한이 있으면 같은 순간에 표까지 바꾼다
  //  (표를 비웠다가 다시 그리지 않고 체크만 바뀐다 → 누르자마자 보인다)
  const selectUser = useCallback((email) => {
    const key = permKey(companyid, email);
    const cached = permCacheRef.current.get(key);
    latestPermKeyRef.current = key;
    setSelectedEmail(email);
    if (cached) {
      setLoadingMenus(false);
      showPermissionRows(key, cached);
    }
  }, [companyid, showPermissionRows]);

  // 탭에 돌아오면 지금 조건 그대로 다시 불러온다 (다른 탭에서 데이터가 바뀌었을 수 있음)
  usePageReactivated(() => { clearPermCache(); void loadCompanies(); });
  useEffect(() => { void loadCompanies(); }, [loadCompanies]);
  useEffect(() => {
    const preferredEmail = preferredEmailRef.current;
    preferredEmailRef.current = '';
    clearPermCache();
    void loadUsers(companyid, preferredEmail);
  }, [clearPermCache, companyid, loadUsers]);
  useEffect(() => {
    if (selectedUser) void loadPermissions(companyid, selectedUser.email);
  }, [companyid, loadPermissions, selectedUser]);

  const toggleMenu = useCallback((menuid, checked) => {
    setSelectedMenuids((current) => (
      checked
        ? Array.from(new Set([...current, menuid]))
        : current.filter((id) => id !== menuid)
    ));
  }, []);

  const handleSave = useCallback(async () => {
    if (!companyid || !selectedUser || !permsReady) {
      notifications.show({
        title: '사용자 선택 필요',
        message: '메뉴 권한을 저장할 사용자를 선택해 주세요.',
        color: 'orange',
      });
      return;
    }
    setSaving(true);
    const lockedIds = new Set(menus.filter((menu) => menu.locked).map((menu) => menu.menuid));
    const savedMenuids = selectedMenuids.filter((menuid) => !lockedIds.has(menuid));
    try {
      await axios.put('/api/user-menu/permissions', {
        companyid,
        useremail: selectedUser.email,
        menuids: savedMenuids,
      }, authConfig());
      notifications.show({
        title: '메뉴 권한 저장 완료',
        message: `${selectedUser.username} 계정에 ${savedMenuids.length}개 메뉴 권한을 반영했습니다.`,
        color: 'teal',
      });
      // 내 권한을 바꿨으면 왼쪽 메뉴도 바로 다시 읽는다
      if (selectedUser.email.toLowerCase() === String(localStorage.getItem('user_email') || '').toLowerCase()) {
        window.dispatchEvent(new Event('menu-permissions-changed'));
      }
      await loadPermissions(companyid, selectedUser.email, { force: true });
    } catch (error) {
      notifications.show({
        title: '메뉴 권한 저장 실패',
        message: errorMessage(error, '메뉴 권한을 저장하지 못했습니다.'),
        color: 'red',
      });
    } finally {
      setSaving(false);
    }
  }, [companyid, loadPermissions, menus, permsReady, selectedMenuids, selectedUser]);

  const handleSearch = useCallback(async () => {
    clearPermCache();
    await loadUsers(companyid, selectedEmail);
  }, [clearPermCache, companyid, loadUsers, selectedEmail]);

  useErpPageRibbon({
    onSearch: handleSearch,
    // 사용자를 바꾸는 동안 저장 버튼을 껐다 켜면 화면 틀 전체가 다시 그려져 느려진다 → 사용자가 선택돼 있으면 켜 두고 handleSave 가 준비 여부를 본다
    onSave: selectedUser && !saving ? handleSave : undefined,
    showExcel: false,
    useSaveColor: false,
  });

  return (
    <Box className={`${simpleTheme.simple} ${simpleTheme.noIcons} ${sharedClasses.pageShell} ${classes.page}`}>
      <Box component="nav" className={classes.breadcrumb}>
        <Text component="span" className={classes.breadcrumbParent}>설정</Text>
        <Text component="span" className={classes.breadcrumbChevron}>›</Text>
        <Text component="span" className={classes.breadcrumbCurrent}>권한관리</Text>
      </Box>

      <div className={classes.workspace}>
        <Paper className={classes.userPanel} withBorder>
          <Group className={classes.panelHeader} justify="space-between" wrap="nowrap">
            <Group gap={8} wrap="nowrap">
              <span className={classes.titleIcon}><IconUsersGroup size={15} /></span>
              <Text className={classes.sectionTitle}>사용자 목록</Text>
              <Badge className={classes.countBadge} variant="light" color="gray" radius="sm">{users.length.toLocaleString('ko-KR')}건</Badge>
            </Group>
            {selectedCompany && (
              <Badge
                variant="light"
                radius="sm"
                color={selectedCompany.company_status === 'ACTIVE' ? 'teal' : 'orange'}
              >
                {STATUS_LABELS[selectedCompany.company_status] || selectedCompany.company_status}
              </Badge>
            )}
          </Group>

          <Group className={classes.companyBar} wrap="nowrap">
            {isPlatformMaster ? (
              <Select
                className={classes.companySelect}
                label="고객사"
                leftSection={<IconBuilding size={15} />}
                data={companies.map((company) => ({
                  value: company.companyid,
                  label: `${company.companyid} - ${company.companyname}`,
                }))}
                value={companyid || null}
                onChange={(value) => setCompanyid(value || '')}
                searchable
                allowDeselect={false}
                disabled={loadingCompanies}
              />
            ) : (
              <TextInput
                className={classes.companySelect}
                label="고객사"
                leftSection={<IconBuilding size={15} />}
                value={selectedCompany ? `${selectedCompany.companyid} - ${selectedCompany.companyname}` : ''}
                readOnly
                disabled
              />
            )}
          </Group>

          <ScrollArea className={classes.tableWrap} type="always" scrollbars="xy" scrollbarSize={10}>
            <Table className={`${sharedClasses.table} ${classes.userTable}`} highlightOnHover style={{ width: `max(100%, ${userCols.tableWidth}px)` }}>
              <colgroup>{MENU_USER_COLUMNS.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: userCols.widthOf(column) }} />)}</colgroup>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th className={pickerClasses.resizableHead}>사용자 코드<ColumnResizeHandle column={MENU_USER_COLUMNS[0]} columns={userCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>사용자명<ColumnResizeHandle column={MENU_USER_COLUMNS[1]} columns={userCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>이메일<ColumnResizeHandle column={MENU_USER_COLUMNS[2]} columns={userCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>권한<ColumnResizeHandle column={MENU_USER_COLUMNS[3]} columns={userCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>사용여부<ColumnResizeHandle column={MENU_USER_COLUMNS[4]} columns={userCols} /></Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {pagedUsers.length ? pagedUsers.map((user) => (
                  <Table.Tr
                    key={`${user.companyid}:${user.email}`}
                    className={selectedEmail === user.email ? classes.selectedRow : ''}
                    onClick={() => selectUser(user.email)}
                    onMouseEnter={() => prefetchPermissions(user.email)}
                  >
                    <Table.Td title={user.usercode || ''}>{user.usercode || ''}</Table.Td>
                    <Table.Td className={classes.nameCell} title={user.username}>{user.username}</Table.Td>
                    <Table.Td title={user.email}>{user.email}</Table.Td>
                    <Table.Td>
                      <Badge size="sm" variant="light" radius="sm" color={AUTHORITY_COLORS[user.authority] || 'gray'}>
                        {AUTHORITY_LABELS[user.authority] || user.authority}
                      </Badge>
                    </Table.Td>
                    <Table.Td>
                      <Badge size="sm" variant="light" color={user.useyn === 'Y' ? 'teal' : 'gray'}>
                        {user.useyn === 'Y' ? '사용중' : '사용중지'}
                      </Badge>
                    </Table.Td>
                  </Table.Tr>
                )) : (
                  <Table.Tr className={classes.emptyRow}>
                    <Table.Td colSpan={MENU_USER_COLUMNS.length} className={classes.emptyCell}>
                      <div className={classes.empty}>
                        <span className={classes.emptyIcon}>
                          {loadingUsers ? <IconSearch size={20} /> : !companyid ? <IconBuilding size={20} /> : <IconInbox size={22} />}
                        </span>
                        <strong>
                          {loadingUsers
                            ? '조회 중...'
                            : !companyid
                              ? '고객사를 선택해 주세요.'
                              : isPlatformMaster && companyid === '001'
                                ? '플랫폼 관리자는 모든 메뉴를 쓰므로 설정할 모스코 계정이 없습니다.'
                                : isPlatformMaster
                                  ? '선택한 고객사에 메뉴 권한을 관리할 계정이 없습니다.'
                                  : '등록된 계정이 없습니다. 고객사관리에서 계정을 추가해 주세요.'}
                        </strong>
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
                value={String(userPageSize)}
                w={96}
                size="xs"
                allowDeselect={false}
                onChange={(value) => {
                  if (!value) return;
                  userPageSizeRef.current = Number(value);
                  setUserPageSize(Number(value));
                  setUserPage(1);
                }}
              />
            </Group>
            <Pagination size="sm" color="red" withEdges value={currentUserPage} total={userPageCount} onChange={setUserPage} disabled={loadingUsers || !users.length} />
          </Group>
        </Paper>

        <Paper className={classes.menuPanel} withBorder>
          <Group className={classes.panelHeader} justify="space-between" wrap="nowrap">
            <Group gap={8} wrap="nowrap">
              <span className={classes.titleIcon}><IconShieldLock size={15} /></span>
              <Text className={classes.sectionTitle}>메뉴 권한</Text>
              <Badge className={classes.countBadge} variant="light" color={selectedMenuids.length ? 'red' : 'gray'} radius="sm">{permsReady ? selectedMenuids.length : 0} / {shownMenus.length}</Badge>
            </Group>
            {selectedUser && (
              <Group gap={7} wrap="nowrap" className={classes.selectedUserInfo}>
                <Text className={classes.selectedUser} title={selectedUser.email}>
                  <b>{selectedUser.username}</b> · {selectedUser.email}
                </Text>
                <Badge
                  size="sm"
                  variant="light"
                  color={selectedUser.useyn === 'Y' ? 'teal' : 'gray'}
                >
                  {selectedUser.useyn === 'Y' ? '사용중' : '사용중지'}
                </Badge>
              </Group>
            )}
          </Group>

          <Group className={classes.permissionBar} justify="flex-end" wrap="nowrap">
            <Text className={classes.permissionHint}>※ 수정 후 위쪽 [저장]을 눌러 주세요. 선택한 사용자 권한만 바뀝니다.</Text>
          </Group>

          {/* 권한 표 (파로스 권한관리 모양): 머리글 체크로 모든 메뉴를 한 번에 체크 */}
          <ScrollArea className={classes.tableWrap} type="auto">
            <Table className={`${sharedClasses.table} ${classes.menuTable} ${classes.permMatrix}`} style={{ width: `max(100%, ${permCols.tableWidth}px)` }}>
              <colgroup>{PERM_COLUMNS.map((column) => <col key={column.key} data-column-key={column.key} style={{ width: permCols.widthOf(column) }} />)}</colgroup>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th className={pickerClasses.resizableHead}>메뉴<ColumnResizeHandle column={PERM_COLUMNS[0]} columns={permCols} /></Table.Th>
                  <Table.Th className={`${pickerClasses.resizableHead} ${classes.checkColumn}`}>
                    <span className={classes.headCheck}>
                      <Checkbox size="xs" color="red" radius={3} aria-label="모든 메뉴 접근 허용"
                        checked={allSelected} indeterminate={partiallySelected} disabled={!permsReady || editableMenus.length === 0}
                        onChange={(event) => setSelectedMenuids(event.currentTarget.checked
                          ? [...editableMenus.map((menu) => menu.menuid), ...lockedGrantedIds] : lockedGrantedIds)} />
                      접근
                    </span>
                    <ColumnResizeHandle column={PERM_COLUMNS[1]} columns={permCols} />
                  </Table.Th>
                  <Table.Th className={`${pickerClasses.resizableHead} ${classes.statusColumn}`}>운영상태<ColumnResizeHandle column={PERM_COLUMNS[2]} columns={permCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>등록일자<ColumnResizeHandle column={PERM_COLUMNS[3]} columns={permCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>등록자<ColumnResizeHandle column={PERM_COLUMNS[4]} columns={permCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>수정일자<ColumnResizeHandle column={PERM_COLUMNS[5]} columns={permCols} /></Table.Th>
                  <Table.Th className={pickerClasses.resizableHead}>수정자<ColumnResizeHandle column={PERM_COLUMNS[6]} columns={permCols} /></Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {shownMenus.length ? menuGroups.map((group) => {
                  const grantedCount = group.items.filter((menu) => selectedMenuSet.has(menu.menuid)).length;
                  return [
                    <Table.Tr key={`group:${group.key}`} className={classes.groupRow}>
                      <Table.Td><span className={classes.groupLabel}>{group.label}</span><span className={classes.groupCount}>{grantedCount} / {group.items.length}</span></Table.Td>
                      {/* 나머지 칸도 같은 색으로 (칸 수 = 표 칼럼 수) */}
                      {PERM_COLUMNS.slice(1).map((column) => <Table.Td key={column.key} />)}
                    </Table.Tr>,
                    ...group.items.map((menu) => (
                      <MenuPermissionRow key={menu.menuid}
                        menuid={menu.menuid} menuname={menu.menuname} useyn={menu.useyn} locked={Boolean(menu.locked)}
                        lockedReason={menu.locked_reason} lockTag={menu.locked
                          ? (menu.access_scope === 'PLATFORM' ? '본사에서 지정' : menu.granted ? '고객사 관리자 기본' : '고객사 관리자만') : ''}
                        platformTag={menu.access_scope === 'PLATFORM' && group.key !== PLATFORM_SECTION}
                        checked={selectedMenuSet.has(menu.menuid)} disabled={!permsReady || Boolean(menu.locked)}
                        createdAt={menu.created_at} createdBy={menu.created_by} updatedAt={menu.updated_at} updatedBy={menu.updated_by}
                        onToggle={toggleMenu} />
                    )),
                  ];
                }) : (
                  <Table.Tr className={classes.emptyRow}>
                    <Table.Td colSpan={PERM_COLUMNS.length} className={classes.emptyCell}>
                      <div className={classes.empty}>
                        <strong>
                          {loadingMenus || (selectedUser && !permsReady)
                            ? '조회 중...'
                            : selectedUser
                              ? '권한을 부여할 수 있는 메뉴가 없습니다.'
                              : '왼쪽에서 사용자를 선택해 주세요.'}
                        </strong>
                      </div>
                    </Table.Td>
                  </Table.Tr>
                )}
              </Table.Tbody>
            </Table>
          </ScrollArea>
        </Paper>
      </div>
    </Box>
  );
}
