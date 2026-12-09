// 충전금관리(모스코) · 충전금내역(고객사) 공통 (서버: backend/services/masterdata/Prepaid.py)
import { notifications } from '@mantine/notifications';
import { apiErrorMessage } from '../../utils/apiError';

export const authConfig = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('access_token') || ''}` } });
export const num = (value) => Math.round(Number(value) || 0).toLocaleString('ko-KR');
export const digits = (value) => String(value ?? '').replace(/\D/g, '').slice(0, 9);
// 부가세 10% (원 미만 반올림) — 서버 vat_of 와 같다
export const vatOf = (supply) => Math.floor((Number(supply) + 5) / 10);
export const withVat = (supply) => Number(supply) + vatOf(supply);
export const kstToday = () => new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul' }).format(new Date());
export const monthStart = (back = 0) => {
  const [year, month] = kstToday().split('-').map(Number);
  const index = year * 12 + month - 1 - back;
  return `${Math.floor(index / 12)}-${String((index % 12) + 1).padStart(2, '0')}-01`;
};
export const issuable = (balance, fee) => (fee > 0 ? Math.max(0, Math.floor(balance / fee)) : null);   // 단가 0원이면 제한 없음
export const requestText = (request) => (request.kind === 'TAX' ? `계산서 ${num(request.qty)}원` : `AI ${num(request.qty)}회`);
export const KIND_TABS = [['TAX', '계산서'], ['AI', 'AI']];
export const ENTRY_LABELS = { CHARGE: '충전', GIFT: '무상 지급', CANCEL: '충전 취소', PAYBACK: '환불', USE: '차감', RETURN: '되돌림' };
export const fail = (title, error, message) => notifications.show({ title, message: apiErrorMessage(error, message), color: 'red' });
export const done = (title, message) => notifications.show({ title, message, color: 'green' });
export const periodOk = (range) => {
  if (range.date_from && range.date_to && range.date_from <= range.date_to) return true;
  notifications.show({ title: '조회기간 확인', message: '기간을 올바르게 입력해 주세요.', color: 'orange' });
  return false;
};
