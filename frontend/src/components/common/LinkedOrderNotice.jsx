// 현재고가 확정된 가공계획(PL…)에 잡혔거나 AI 주문(AI…)에 연결되어 있으면 표시한다. 이런 재고는 선택할 수 없다.
// 출고등록 · 재고이동 · 가공등록의 현재고 선택 창, 기초재고 목록에서 사용. 서버 linked_orders = 'PL…, AI…' 문자열.
import { Badge, Tooltip } from '@mantine/core';
import { IconLink } from '@tabler/icons-react';

export function splitLinkRefs(refs) {
  const items = String(refs || '').split(',').map((ref) => ref.trim()).filter(Boolean);
  return { plans: items.filter((ref) => ref.startsWith('PL')), orders: items.filter((ref) => !ref.startsWith('PL')) };
}

// 선택 창 사유 (짧게): '계획확정 PL…' / '주문연결 AI…'
export function linkedReason(refs) {
  const { plans, orders } = splitLinkRefs(refs);
  if (plans.length) return `계획확정 ${plans.join(', ')}`;
  if (orders.length) return `주문연결 ${orders.join(', ')}`;
  return '';
}

function linkedTip(refs) {
  const { plans, orders } = splitLinkRefs(refs);
  if (plans.length) return `가공계획 ${plans.join(', ')} 확정 재고 · 가공 최적화에서 계획 취소 후 선택 가능`;
  return `주문 ${orders.join(', ')} 연결 재고 · 주문서 관리에서 연결 해제 후 선택 가능`;
}

// 기본: 작은 배지('계획확정' · '주문연결'), compact: 좁은 칸용 아이콘. 마우스를 올리면 번호와 푸는 방법.
export function LinkedOrderBadge({ orders, compact = false }) {
  if (!orders) return null;
  const isPlan = splitLinkRefs(orders).plans.length > 0;
  const tip = linkedTip(orders);
  if (compact) {
    return <Tooltip label={tip} withinPortal>
      <span role="img" aria-label={linkedReason(orders)}
        style={{ display: 'inline-flex', marginLeft: 4, verticalAlign: 'middle', color: isPlan ? 'var(--mantine-color-violet-6)' : '#e8590c', cursor: 'help' }}>
        <IconLink size={14} stroke={2.2} />
      </span>
    </Tooltip>;
  }
  return <Tooltip label={tip} withinPortal>
    <Badge size="xs" radius="sm" variant="light" color={isPlan ? 'violet' : 'orange'} aria-label={linkedReason(orders)}
      style={{ marginLeft: 5, verticalAlign: 'middle', cursor: 'help', textTransform: 'none' }}>
      {isPlan ? '계획확정' : '주문연결'}
    </Badge>
  </Tooltip>;
}
