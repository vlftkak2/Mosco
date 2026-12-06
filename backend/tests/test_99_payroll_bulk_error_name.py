"""급여 일괄저장 오류 문구: 앞에 계정 이메일이 아니라 직원 이름이 나온다 (화면 알림 문구 규칙)."""
from helpers import T01_USER, execute

PAYYM = "2026-06"


def test_bulk_error_shows_employee_name_not_email(api):
    execute("DELETE FROM pay_slip01t WHERE companyid = 'T01' AND payym = %s", (PAYYM,))
    response = api.put("/api/payroll/slips/bulk", json={
        "payym": PAYYM, "paydate": "2026-06-25",
        "rows": [{"useremail": T01_USER, "slip": {"pay_base": -1}}],
    })
    assert response.status_code in (400, 409, 422), response.text
    detail = str(response.json().get("detail"))
    assert "급여를 저장하지 못했습니다" in detail and "0 이상" in detail, detail
    assert T01_USER not in detail, detail
