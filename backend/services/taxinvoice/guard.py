"""세금계산서가 발행된 매출전표 보호 (매출 수정 · 삭제 · 단가 변경 · 매출반품 등록 · 삭제가 부른다).

다른 서비스 모듈을 불러오지 않는다 (매출 · 반품 서비스가 이 파일을 불러도 순환 참조가 생기지 않게).
'살아 있는' 세금계산서 = 정발행(ISSUE) 중 실패(FAILED)가 아니고, 발행완료된 수정발행도 없는 장.
  수정발행이 아직 접수 중이면 살아 있는 것으로 본다 (취소가 실패하면 원 세금계산서가 그대로 유효하므로).
호출하는 쪽이 전표 잠금(outbound:{companyid}:{receiptno})을 잡은 상태에서 부른다 — 발행도 같은 잠금 안에서 검사한다.
12/06: 지금 쓰는 키와 같은 환경(test · live)의 세금계산서만 본다. 테스트 키로 보낸 장은 국세청에 가지 않았으므로
  운영 키로 바꾼 뒤에는 매출을 잠그지 않는다 (안 그러면 테스트 때 발행한 매출을 영영 고칠 수 없다).
"""
import os


def current_env() -> str:
    """bolta.env() 와 같은 규칙 (이 파일은 다른 모듈을 불러오지 않으므로 여기서 직접 본다)."""
    return "live" if os.getenv("BOLTA_API_KEY", "").strip().startswith("live_") else "test"


# t = 정발행 행. 다른 쿼리에 그대로 끼워 쓴다 (매출 목록의 발행 여부 등).
ALIVE_CONDITION = """t.kind = 'ISSUE' AND t.status <> 'FAILED'
   AND NOT EXISTS (SELECT 1 FROM taxinvoice01t c
                    WHERE c.companyid = t.companyid AND c.invoiceno = t.cancelno AND c.status = 'ISSUED')"""

ACTIVE_SQL = f"""SELECT t.invoiceno FROM taxinvoice01t t
                  WHERE t.companyid = %s AND t.receiptnos @> ARRAY[%s]::varchar[] AND t.env = %s AND {ALIVE_CONDITION}
                  ORDER BY t.invoiceno LIMIT 1"""


def active_invoice(cursor, companyid: str, receiptno: str) -> str | None:
    cursor.execute(ACTIVE_SQL, (companyid, str(receiptno or "").strip(), current_env()))
    row = cursor.fetchone()
    return row[0] if row else None


def ensure_not_invoiced(cursor, companyid: str, receiptno: str, action: str) -> None:
    invoiceno = active_invoice(cursor, companyid, receiptno)
    if invoiceno:
        raise ValueError(
            f"세금계산서({invoiceno})가 발행된 매출전표는 {action}할 수 없습니다. "
            "세금계산서 발행 화면에서 먼저 수정발행해 주세요."
        )
