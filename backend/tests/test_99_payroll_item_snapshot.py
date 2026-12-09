"""12/08: 급여설정에서 추가 항목 이름 · 과세 구분을 바꿔도 마감된 명세서(이름 · 과세 지급액)는 그대로."""
from pathlib import Path

import pytest

from helpers import execute, rows
from test_99_payroll_manual_leave_cancel import ADM, C, EMP, OUT, call  # noqa: F401  (fixture)

YM = "2026-11"


@pytest.fixture
def pay(call):  # noqa: F811
    def clean():
        execute("DELETE FROM pay_item01t WHERE companyid IN ('PM1', 'PM2')")

    class Pay:
        key = None

        def items(self, label="통신비", limit=None, use=True, fixed=True):
            now = call("GET", ADM, "/api/payroll/items").json()["pay_items"]
            send = [{k: i[k] for k in ("key", "label", "limit", "fixed")} for i in now if i["builtin"]]
            if use:
                send.append({**({"key": self.key} if self.key else {}), "label": label, "limit": limit, "fixed": fixed})
            r = call("PUT", ADM, "/api/payroll/items", json={"items": send})
            assert r.status_code == 200, r.text
            self.key = self.key or next(i["key"] for i in r.json()["pay_items"] if not i["builtin"])

        def calc(self, slip, ym=YM):
            auto = call("POST", ADM, "/api/payroll/calc", json={"payym": ym, "slip": slip}).json()
            return {**slip, **{k: v for k, v in auto.items() if k.startswith("ded_") and k != "ded_total"}, "pay_limits": auto["pay_limits"]}

        def save(self, slip, ym=YM, ok=200):
            r = call("PUT", ADM, "/api/payroll/slips", json={"payym": ym, "useremail": EMP, "paydate": f"{ym}-25", "slip": slip})
            assert r.status_code == ok, r.text

        def get(self, ym=YM):
            return next(i for i in call("GET", ADM, "/api/payroll/slips", params={"payym": ym}).json()["items"] if i["useremail"] == EMP)

        def close(self, close=True, ym=YM, ok=200):
            assert call("POST", ADM, "/api/payroll/close", json={"payym": ym, "close": close}).status_code == ok

        def state(self, ym=YM):
            s = self.get(ym)
            return s["pay_names"].get(self.key), s["pay_limits"].get(self.key), s["taxable"]

    clean()
    execute("INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby) VALUES (%s, %s, 'PAYROLL_ITEMS', 'Y', 'pytest'), (%s, %s, 'PAYROLL_LEDGER', 'Y', 'pytest'), (%s, %s, 'PAYROLL_MY', 'Y', 'pytest')",
            (C, ADM, C, ADM, C, EMP))
    import security
    security.invalidate_all_access_cache()
    p = Pay()
    p.call = call
    yield p
    clean()


def _draft(pay, **extra):
    return {"pay_base": 3_000_000, pay.key: 200_000, **extra}


def test_closed_slip_keeps_name_and_tax(pay):
    pay.items(limit=100_000)
    pay.save(pay.calc(_draft(pay)))
    assert pay.state() == (None, 100_000, 3_100_000)
    pay.close()
    before = pay.get()
    assert pay.state() == ("통신비", 100_000, 3_100_000)
    for change in ({"label": "통신수당"}, {"label": "통신수당", "limit": 200_000}, {"use": False}):
        pay.items(**change)
        pay.close()                                           # 이미 마감된 달을 또 마감해도 그대로
        assert pay.get() == before
        mine = pay.call("GET", EMP, "/api/payroll/my").json()["items"][0]
        ledger = pay.call("GET", ADM, "/api/payroll/ledger-period", params={"from_ym": YM, "to_ym": YM}).json()["items"][0]
        for got in (mine, ledger):
            assert (got["pay_names"], got["pay_limits"], got["taxable"], got["net_pay"]) == ({pay.key: "통신비"}, {pay.key: 100_000}, 3_100_000, before["net_pay"])
    assert "extra_info" not in before


def test_basis_follows_calculation_not_save(pay):
    pay.items()
    pay.save(pay.calc(_draft(pay)))
    pay.items("통신수당", 200_000)
    assert pay.state() == (None, None, 3_200_000)             # 저장 뒤 설정 변경: 공제와 과세 기준이 같이 예전 것
    pay.save({**pay.get(), "bankname": "국민"})               # 계좌만 고침
    assert pay.state() == (None, None, 3_200_000)
    pay.close()
    assert pay.state() == ("통신수당", None, 3_200_000)       # 이름은 마감할 때 것
    pay.items("통신비", 50_000)
    pay.save(_draft(pay), ok=400)
    pay.close(False)
    assert pay.state() == (None, None, 3_200_000)             # 마감취소: 이름은 지금 설정, 과세 기준은 다시 계산할 때까지 그대로
    pay.close()
    assert pay.state() == ("통신비", None, 3_200_000)
    pay.close(False)
    old = pay.get()
    pay.save(pay.calc(old))                                   # 다시 계산하면 새 기준 + 새 공제
    assert pay.state() == (None, 50_000, 3_150_000) and pay.get()["ded_employ"] < old["ded_employ"]


def test_copy_bad_basis_old_rows_and_other_company(pay):
    pay.items()
    pay.save(pay.calc(_draft(pay)))
    pay.close()
    pay.items("통신수당", 200_000)
    assert pay.call("POST", ADM, "/api/payroll/generate", json={"payym": "2026-12", "paydate": "2026-12-25"}).status_code == 200
    assert pay.state("2026-12") == (None, 200_000, 3_000_000) and pay.state() == ("통신비", None, 3_200_000)
    for bad in (-1, 10_000_001, "5", True, 1.5, [], {}):      # 이상한 기준은 지금 설정으로
        pay.save(_draft(pay, pay_limits={pay.key: bad, "x99": 1}), "2026-12")
        assert pay.get("2026-12")["pay_limits"] == {pay.key: 200_000}
    for bad in (None, "x", [1]):
        pay.save(_draft(pay, pay_limits=bad), "2026-12")
        assert pay.get("2026-12")["pay_limits"] == {pay.key: 200_000}
    pay.save({"pay_base": 3_000_000}, "2026-12")              # 금액을 지우면 기준도 없다
    assert pay.get("2026-12")["pay_limits"] == {}
    execute("UPDATE pay_slip01t SET extra_info = '{}'::jsonb WHERE companyid = %s", (C,))
    assert pay.state() == (None, None, 3_000_000)             # 기준이 없는 급여는 지금 설정
    sql = (Path(__import__("services.payroll.Payroll", fromlist=["x"]).__file__).parents[2] / "sql/migrations/0054_payroll_item_snapshot.sql").read_text(encoding="utf-8")
    for _ in range(2):
        execute(sql)
        assert pay.state() == ("통신수당", 200_000, 3_000_000)
    pay.close(False, ym="2026-10", ok=400)
    before = rows("SELECT extra_info, closeyn FROM pay_slip01t WHERE companyid = %s ORDER BY payym", (C,))
    assert pay.call("POST", OUT, "/api/payroll/close", json={"payym": YM, "close": False}).status_code == 400
    assert rows("SELECT extra_info, closeyn FROM pay_slip01t WHERE companyid = %s ORDER BY payym", (C,)) == before
