import { IconAlertTriangle } from '@tabler/icons-react';
import ConfirmDeleteModal from './ConfirmDeleteModal';

/**
 * 저장하지 않은 변경이 있을 때 묻는 공통 확인 창 — 모든 화면 같은 모양 · 같은 문구.
 *  [취소] = 그대로 머무름 (onClose) · [계속] = 저장하지 않고 진행 (onConfirm)
 *  target: 무엇이 바뀌었는지 짧게 (탭 이름 · '비고 3건' 등, 없으면 생략)
 */
export default function UnsavedConfirmModal({ opened, onClose, onConfirm, target }) {
  return <ConfirmDeleteModal opened={opened} onClose={onClose} onConfirm={onConfirm} target={target}
    icon={<IconAlertTriangle size={24} stroke={1.8} />} title="저장하지 않은 변경 사항이 있습니다"
    message="계속하면 입력한 내용이 저장되지 않습니다." note="" confirmLabel="계속" cancelLabel="취소" />;
}
