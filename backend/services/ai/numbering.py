"""AI 주문 · 가공계획 번호: 한 번 쓴 번호는 지워도 다시 쓰지 않는다 (테이블 ainumber01t · 마이그레이션 0012).

next_number(cur, companyid, numkey, current_max) → 다음 번호
  - numkey 줄을 잠가(UPDATE) 동시에 번호를 받는 요청을 줄 세운다 (같은 트랜잭션 안에서 INSERT 까지 하므로 중복 없음)
  - current_max = 지금 데이터의 최댓값 (처음 쓸 때 · 예전 데이터가 있을 때 그 뒤부터 이어서)
"""
from __future__ import annotations


def next_number(cur, companyid: str, numkey: str, current_max: int = 0) -> int:
    cur.execute("""INSERT INTO ainumber01t (companyid, numkey, lastno) VALUES (%s, %s, 0)
                   ON CONFLICT (companyid, numkey) DO NOTHING""", (companyid, numkey))
    cur.execute("""UPDATE ainumber01t SET lastno = GREATEST(lastno, %s) + 1, updated_at = CURRENT_TIMESTAMP
                    WHERE companyid = %s AND numkey = %s RETURNING lastno""", (int(current_max or 0), companyid, numkey))
    row = cur.fetchone()
    return int(row["lastno"] if isinstance(row, dict) else row[0])


def reserve_numbers(cur, companyid: str, numkey: str, count: int, current_max: int = 0) -> list[int]:
    """번호 여러 개를 한 번에 (상세 행 여러 줄 추가)."""
    if count <= 0:
        return []
    cur.execute("""INSERT INTO ainumber01t (companyid, numkey, lastno) VALUES (%s, %s, 0)
                   ON CONFLICT (companyid, numkey) DO NOTHING""", (companyid, numkey))
    cur.execute("""UPDATE ainumber01t SET lastno = GREATEST(lastno, %s) + %s, updated_at = CURRENT_TIMESTAMP
                    WHERE companyid = %s AND numkey = %s RETURNING lastno""", (int(current_max or 0), int(count), companyid, numkey))
    row = cur.fetchone()
    last = int(row["lastno"] if isinstance(row, dict) else row[0])
    return list(range(last - count + 1, last + 1))
