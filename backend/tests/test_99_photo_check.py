"""인사기록부 사진 (2026-12-06): 이름 · 형식 표시만 .png 인 가짜 파일을 막는다 (사업장관리 이미지와 같은 내용 검사)."""
import base64
from io import BytesIO

from PIL import Image

from helpers import T01_MASTER, execute, ok, one

C = "T01"


def _png() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (12, 16), (200, 60, 60)).save(buffer, format="PNG")
    return buffer.getvalue()


def _put(api, photo):
    row = one("SELECT empno, team, position, worktype, birthdate, mobile, hiredate, retiredate FROM user01t WHERE companyid = %s AND email = %s", (C, T01_MASTER))
    body = {"email": T01_MASTER, "empno": row["empno"] or "", "team": row["team"] or "", "position": row["position"] or "",
            "worktype": row["worktype"] or "REGULAR", "birthdate": row["birthdate"] and row["birthdate"].isoformat(),
            "mobile": row["mobile"] or "", "hiredate": row["hiredate"] and row["hiredate"].isoformat(),
            "retiredate": row["retiredate"] and row["retiredate"].isoformat(), "photo": photo}
    return api.put("/api/users", json=body)


def test_photo_content_checked(api):
    before = one("SELECT photoimage, photomime FROM user01t WHERE companyid = %s AND email = %s", (C, T01_MASTER))
    try:
        # 진짜 PNG → 저장 (형식은 실제 내용 기준)
        ok(_put(api, "data:image/png;base64," + base64.b64encode(_png()).decode()))
        assert one("SELECT photomime FROM user01t WHERE companyid = %s AND email = %s", (C, T01_MASTER))["photomime"] == "image/png"
        # 실제 PNG 인데 jpeg 라고 보내도 png 로 저장
        ok(_put(api, "data:image/jpeg;base64," + base64.b64encode(_png()).decode()))
        assert one("SELECT photomime FROM user01t WHERE companyid = %s AND email = %s", (C, T01_MASTER))["photomime"] == "image/png"
        # 이미지가 아닌 내용 → 막고 그대로
        response = _put(api, "data:image/png;base64," + base64.b64encode(b"this is not an image" * 20).decode())
        assert response.status_code == 400 and "이미지가 아닙니다" in response.text, response.text
        # 빈칸 = 사진 삭제
        ok(_put(api, ""))
        assert one("SELECT photoimage FROM user01t WHERE companyid = %s AND email = %s", (C, T01_MASTER))["photoimage"] is None
    finally:
        execute("UPDATE user01t SET photoimage = %s, photomime = %s WHERE companyid = %s AND email = %s",
                (before["photoimage"], before["photomime"], C, T01_MASTER))
