"""등록 · 수정일시는 DB 서버 시간대(AWS 기본 UTC 등)와 상관없이 한국 시간 (12/06).

앱은 DB 연결마다 TimeZone=Asia/Seoul 을 지정한다 (db.py DB_TIMEZONE). 그래서
  - 시간대 없는 칸(거래처 · 계정 등록 · 수정일시)에 들어가는 CURRENT_TIMESTAMP 가 한국 시각
  - 시간대 있는 칸은 화면 · 엑셀로 나갈 때 +09:00 로 나간다
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import db
from helpers import ok, one

KST = ZoneInfo("Asia/Seoul")


def _close_to_now(value: datetime) -> bool:
    now = datetime.now(KST).replace(tzinfo=None)
    return abs(value.replace(tzinfo=None) - now) < timedelta(minutes=2)


def test_app_connection_uses_korea_time():
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SHOW timezone")
        assert cursor.fetchone()[0] == "Asia/Seoul"
        cursor.execute("SELECT localtimestamp, now()")
        local, now = cursor.fetchone()
    assert _close_to_now(local), f"시간대 없는 칸에 들어갈 시각이 한국 시간이 아닙니다: {local}"
    assert now.utcoffset() == timedelta(hours=9)


def test_customer_created_at_is_korea_time(api):
    """거래처 등록일시(시간대 없는 칸)가 한국 시각으로 저장 · 응답된다."""
    from helpers import execute
    code = "TZ-CHECK"
    execute("DELETE FROM customer01t WHERE companyid = 'T01' AND customercode = %s", (code,))
    try:
        ok(api.post("/api/create", json={"companyid": "T01", "companyname": "", "customercode": code, "customername": "시간확인거래처"}))
        row = one("SELECT createdat FROM customer01t WHERE companyid = 'T01' AND customercode = %s", (code,))
        assert _close_to_now(row["createdat"]), f"거래처 등록일시가 한국 시간이 아닙니다: {row['createdat']}"
    finally:
        execute("DELETE FROM customer01t WHERE companyid = 'T01' AND customercode = %s", (code,))


def test_document_created_at_goes_out_as_korea_time(api):
    """전표 등록일시(시간대 있는 칸)는 응답에 +09:00 로 나간다 (화면 · 엑셀이 그대로 한국 시각으로 보인다)."""
    from helpers import create_inbound, inbound_line
    receiptno, _ = create_inbound(api, "2026-11-20", lines=[inbound_line(qty="1", weight="100")])
    try:
        body = ok(api.get(f"/api/inbound-register/receipts/{receiptno}"))
        receipt = body.get("receipt") or body
        created = str(receipt.get("created_at") or "")
        assert created.endswith("+09:00"), created
        assert _close_to_now(datetime.fromisoformat(created))
    finally:
        ok(api.delete(f"/api/inbound-register/receipts/{receiptno}"))
