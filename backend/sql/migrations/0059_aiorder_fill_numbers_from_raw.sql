-- 0059: 주문 품목 수량 · 중량 숫자 칸 채우기 (2026-12-12) · 다시 실행해도 같은 결과
--  주문서관리 저장이 '숫자 = 원문'이면 숫자 칸을 비워 저장해 왔다 (원문 칸에만 숫자가 남음).
--  계산(목록 총중량 · 재고 배분 · 0 검사)은 숫자 칸만 보므로, 원문이 순수한 숫자인 행은 숫자 칸을 채운다.
--  원문은 그대로 둔다. '전량' · '나머지' · 일부만 읽힌 값처럼 숫자가 아닌 원문은 손대지 않는다.
--  순수한 숫자 = 600 · 600.5 · 1,200 · 1,200.25 (서버 AIOrderManage._PLAIN_NUMBER 와 같은 규칙, numeric(15,3) 범위)
-- 자료를 바꾸는 파일이라 운영 배포 때 번호 승인 필요: --allow-data-change 0059

UPDATE aiorder02t
   SET quantity = REPLACE(BTRIM(quantity_raw, E' \t\r\n'), ',', '')::numeric(15,3)
 WHERE quantity IS NULL
   AND BTRIM(quantity_raw, E' \t\r\n') ~ '^([0-9]{1,12}(\.[0-9]{1,3})?|[0-9]{1,3}(,[0-9]{3}){1,3}(\.[0-9]{1,3})?)$';

UPDATE aiorder02t
   SET weight_kg = REPLACE(BTRIM(weight_raw, E' \t\r\n'), ',', '')::numeric(15,3)
 WHERE weight_kg IS NULL
   AND BTRIM(weight_raw, E' \t\r\n') ~ '^([0-9]{1,12}(\.[0-9]{1,3})?|[0-9]{1,3}(,[0-9]{3}){1,3}(\.[0-9]{1,3})?)$';
