-- 0039: 결재 메뉴 이름 바꾸기 (2026-12-06) · 다시 실행해도 같은 결과
--  새 문서 작성 → 문서작성 · 내 결재현황 → 보낸문서함 · 결재·통제 설정 → 결재설정
--  권한 ID 는 그대로 (이름만 리본 메뉴와 같게).
UPDATE menucatalog01t m
   SET menuname = v.menuname
  FROM (VALUES
        ('EAPPROVAL',          '문서작성'),
        ('EAPPROVAL_MINE',     '보낸문서함'),
        ('EAPPROVAL_FORM',     '결재설정(전자결재)'),
        ('CONTROL_MANAGEMENT', '결재설정(승인 통제)')
       ) AS v(menuid, menuname)
 WHERE m.menuid = v.menuid AND m.menuname IS DISTINCT FROM v.menuname;
