// 충전금관리(모스코) · 충전금현황(고객사) 공통 (서버: backend/services/masterdata/Prepaid.py)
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
export const requestText = (request) => `${num(request.qty)}원`;
// 내역 구분: 충전 · 환불 · 충전 취소 · 계산서(발행 차감) · 계산서 되돌림(발행 실패) · AI. GIFT 는 0055 전 무상 지급
export const entryLabel = (row) => (row.kind === 'AI' ? 'AI' : { CHARGE: '입금 충전', GIFT: '무상 지급', CANCEL: '충전 취소', PAYBACK: '환불', USE: '계산서', RETURN: '되돌림' }[row.entrytype]);
export const fail = (title, error, message) => notifications.show({ title, message: apiErrorMessage(error, message), color: 'red' });
export const done = (title, message) => notifications.show({ title, message, color: 'green' });
export const periodOk = (range) => {
  if (range.date_from && range.date_to && range.date_from <= range.date_to) return true;
  notifications.show({ title: '조회기간 확인', message: '기간을 올바르게 입력해 주세요.', color: 'orange' });
  return false;
};
// 충전 알림 단계 (서버 need_level 과 같다, 심한 것부터): limit = 정발행이 막힘 · empty = 0원 이하(AI 멈춤) · low = 부족 알림 기준 밑
export const needLevel = ({ prepaid = true, balance, issue_fee: fee, overdraft, low_balance: low }) => {
  if (!prepaid) return null;   // 모스코 쪽은 충전금을 쓰지 않는다
  if (balance - (fee || 0) < -(overdraft || 0)) return 'limit';
  if (balance <= 0) return 'empty';
  return balance < (low || 0) ? 'low' : null;
};
// 헤더 종 · 충전금현황에 쓰는 문구 (tag = 짧은 표시, title = 알림 한 줄)
export const NEED_LEVEL = {
  limit: { tag: '발행 불가', title: (balance) => (balance <= 0 ? '충전금이 모자라 세금계산서 발행 · AI 사용이 멈췄습니다' : '충전금이 모자라 세금계산서를 발행할 수 없습니다') },
  empty: { tag: '잔액 없음', title: () => '충전금을 다 써서 AI를 사용할 수 없습니다' },
  low: { tag: '잔액 부족', title: (balance) => `충전금이 ${num(balance)}원 남았습니다` },
};
