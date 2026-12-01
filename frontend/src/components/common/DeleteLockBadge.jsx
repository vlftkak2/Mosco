import { Badge, Popover, Text } from '@mantine/core';
import inboundClasses from '../../styles/pages/InboundRegister.module.css';

// 삭제를 막는 전표 목록: 종류별 한 줄 (매출 5건 · OUT…, OUT… 외 n건). 배지 팝업 · 삭제 창 공용 (매입등록 · 재고가공등록)
// docs = [{ kind: '매출', nos: [...], count }]
export function BlockingDocList({ docs }) {
  return (
    <span className={inboundClasses.blockingDocs}>
      {docs.map((group) => (
        <span key={group.kind} className={inboundClasses.blockingDocRow}>
          <span className={inboundClasses.blockingDocKind}>{group.kind} {group.count}건</span>
          <span className={inboundClasses.blockingDocNos}>{group.nos.join(', ')}{group.count > group.nos.length ? ` 외 ${group.count - group.nos.length}건` : ''}</span>
        </span>
      ))}
    </span>
  );
}

// 저장된 전표의 상태 배지: 삭제를 막는 사유가 있으면 주황(눌러서 막는 전표 보기), 없으면 회색 savedLabel
export default function DeleteLockBadge({ label, message, docs = [], savedLabel = '저장됨' }) {
  if (!message) return <Badge color="gray" variant="light">{savedLabel}</Badge>;
  if (!docs.length) return <Badge color="orange" variant="light" title={message}>{label || '삭제 불가'}</Badge>;
  return (
    <Popover position="bottom-end" shadow="md" withArrow width={320}>
      <Popover.Target>
        <Badge component="button" type="button" color="orange" variant="light" className={inboundClasses.lockBadgeButton} title="눌러서 삭제를 막는 전표 보기">
          {label || '삭제 불가'} ▾
        </Badge>
      </Popover.Target>
      <Popover.Dropdown>
        <Text size="xs" fw={700} mb={4}>삭제를 막는 전표</Text>
        <Text size="xs" c="dimmed" mb={6}>{message}</Text>
        <BlockingDocList docs={docs} />
      </Popover.Dropdown>
    </Popover>
  );
}
