"""볼타(Bolta) 세금계산서 API 연결 — https://docs.bolta.io (대리 정발행)

환경 변수 (backend/.env · 운영 서버 환경):
  BOLTA_API_KEY         볼타 개발자센터 API 키. test_ 로 시작하면 테스트(가상 발행, 포인트 차감 없음), live_ 면 실제 국세청 전송.
  BOLTA_WEBHOOK_SECRET  웹훅 서명키 (whsec_…). 개발자센터 [연동] > [웹훅] > [설정]에서 발급. 테스트 · 운영 키가 다르다.
  BOLTA_API_BASE        (선택) 기본 https://xapi.bolta.io

인증: HTTP Basic — Authorization: Basic base64("API키:")
새 패키지를 쓰지 않으려고 표준 라이브러리(urllib)로 부른다.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE = "https://xapi.bolta.io"
TIMEOUT_SECONDS = 15
WEBHOOK_TOLERANCE_SECONDS = 5 * 60   # 볼타 안내: 현재 시각 ±5분을 벗어난 웹훅은 거절


def clean_message(message: str) -> str:
    """볼타 오류 문구를 담당자가 읽을 문장으로: 끝의 개발용 꼬리표('[요청 유형=…, clientReferenceId=…]')를 떼고,
    시스템 용어로 된 문구는 쉬운 문장으로 바꾼다. 한글 안내(예: 사업자등록번호가 유효하지 않습니다)는 그대로 둔다."""
    text = re.sub(r"\s*\[[^\]]*\]", "", str(message or "")).strip()
    if "이미 접수된 요청" in text:
        return "같은 요청이 이미 처리되어 이번 발행은 진행되지 않았습니다."
    if not re.search(r"[가-힣]", text):   # 비어 있거나 영문 시스템 문구
        return "국세청 발행 처리 중 문제가 생겼습니다."
    return text if text.endswith((".", "다", "요")) else text + "."


class BoltaError(Exception):
    """볼타가 오류로 답했다 (4xx · 5xx). status 0 = 연결 실패 · 시간 초과 (접수됐는지 알 수 없음)."""

    def __init__(self, status: int, code: str, message: str, trace_id: str = ""):
        super().__init__(message or code or "세금계산서 연동 중 오류가 발생했습니다. 잠시 뒤 다시 시도해 주세요.")
        self.status = status
        self.code = code or ""
        self.message = message or ""
        self.trace_id = trace_id or ""

    @property
    def unknown_outcome(self) -> bool:
        """요청이 볼타에 닿았는지 모른다 → 같은 요청을 다시 보내지 말고 요청자 관리번호로 조회한다."""
        return self.status == 0 or self.status >= 500


def api_key() -> str:
    return os.getenv("BOLTA_API_KEY", "").strip()


def configured() -> bool:
    return bool(api_key())


def env() -> str:
    """test · live (키가 없으면 test)."""
    return "live" if api_key().startswith("live_") else "test"


def _base() -> str:
    return (os.getenv("BOLTA_API_BASE", "").strip() or DEFAULT_BASE).rstrip("/")


def _request(method: str, path: str, body: dict | None = None, params: dict | None = None,
             client_reference: str | None = None, timeout: float = TIMEOUT_SECONDS) -> dict | list:
    key = api_key()
    if not key:
        raise BoltaError(0, "NOT_CONFIGURED", "세금계산서 연동이 설정되지 않았습니다. 관리자에게 문의해 주세요.")
    url = _base() + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers = {
        "Authorization": "Basic " + base64.b64encode(f"{key}:".encode()).decode(),
        "Accept": "application/json",
    }
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if client_reference:
        headers["Bolta-Client-Reference-Id"] = client_reference
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as error:
        raw = error.read() or b""
        try:
            detail = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            detail = {}
        if not isinstance(detail, dict):
            detail = {}
        raise BoltaError(error.code, str(detail.get("code") or ""), clean_message(detail.get("message")),
                         str(detail.get("traceId") or "")) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise BoltaError(0, "NETWORK", "세금계산서 서버에 연결하지 못했습니다. 잠시 후 [상태 확인]을 눌러 주세요.") from error
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8"))


# ── 발급자 · 인증서 ────────────────────────────────────────────────
def register_issuer(identification_number: str, organization_name: str, representative_name: str,
                    tax_registration_id: str | None = None) -> dict:
    return _request("POST", "/v1/issuers", {
        "identificationNumber": identification_number,
        "taxRegistrationId": tax_registration_id,
        "organizationName": organization_name,
        "representativeName": representative_name,
    })


def list_issuers() -> list:
    """이 API 키(연동 · 환경)에 등록된 발급자 전체."""
    result = _request("GET", "/v1/issuers")
    return result if isinstance(result, list) else []


def get_issuer(issuer_id: str) -> dict:
    return _request("GET", f"/v1/issuers/{urllib.parse.quote(issuer_id, safe='')}")


def certificate_url(issuer_id: str) -> str:
    """공동인증서 등록 화면 주소 (5분간 유효)."""
    return str(_request("GET", f"/v1/issuers/{urllib.parse.quote(issuer_id, safe='')}/certificates/url").get("url") or "")


def certificate_latest_history(issuer_id: str) -> dict | None:
    """가장 최근 인증서 등록 결과 (등록 후 30초 안에만 조회된다). code '0000' = 성공."""
    return _request("GET", f"/v1/issuers/{urllib.parse.quote(issuer_id, safe='')}/certificates/latestHistory").get("latestHistory")


# ── 세금계산서 ─────────────────────────────────────────────────────
def issue(body: dict, client_reference: str) -> str:
    """정발행 → issuanceKey (접수). 최종 결과는 웹훅 또는 retrieve() 로 확인."""
    return str(_request("POST", "/v1/taxInvoices/issue", body, client_reference=client_reference).get("issuanceKey") or "")


def amend_termination(issuance_key: str, write_date: str, client_reference: str) -> str:
    """수정발행 — 계약의 해제 (원본 전체를 음수로 상계) → 수정분 issuanceKey."""
    return str(_request("POST", f"/v1/taxInvoices/{urllib.parse.quote(issuance_key, safe='')}/amend/termination",
                        {"date": write_date}, client_reference=client_reference).get("issuanceKey") or "")


def retrieve(issuance_key: str) -> dict:
    """발행 완료된 세금계산서 (국세청승인번호 ntsTransactionId 포함). 아직 발행 전이면 오류가 난다."""
    return _request("GET", f"/v1/taxInvoices/{urllib.parse.quote(issuance_key, safe='')}")


def status_by_reference(client_reference: str) -> dict:
    """요청자 관리번호로 접수 여부 조회 → {issuanceKey, clientReferenceId, message}. 접수 안 됐으면 400."""
    return _request("GET", "/v1/taxInvoices/issue/status", params={"clientReferenceId": client_reference})


def issue_due_date(write_date: str) -> str:
    """작성일자의 발행 마감일 (YYYY-MM-DD). 포인트 차감 없음."""
    return str(_request("GET", "/v1/taxInvoiceIssueDueDates", params={"date": write_date}).get("issueDueDate") or "")


# ── 웹훅 서명 (Standard Webhooks) ──────────────────────────────────
def verify_webhook(headers: dict, body: bytes, secret: str | None = None, now: float | None = None) -> bool:
    """서명 = HMAC-SHA256(key, "{webhook-id}.{webhook-timestamp}.{본문 원문}") 을 Base64 한 값.
    key = 서명키에서 whsec_ 를 뺀 나머지를 Base64 디코딩. webhook-signature 는 "v1,<서명>" 여러 개(공백 구분)."""
    secret = (secret if secret is not None else os.getenv("BOLTA_WEBHOOK_SECRET", "")).strip()
    if not secret:
        return False
    lower = {str(k).lower(): str(v) for k, v in headers.items()}
    msg_id = lower.get("webhook-id", "")
    timestamp = lower.get("webhook-timestamp", "")
    signatures = lower.get("webhook-signature", "")
    if not msg_id or not timestamp or not signatures:
        return False
    try:
        sent_at = int(timestamp)
    except ValueError:
        return False
    if abs((now if now is not None else time.time()) - sent_at) > WEBHOOK_TOLERANCE_SECONDS:
        return False
    try:
        key = base64.b64decode(secret.removeprefix("whsec_"))
    except ValueError:
        return False
    signed = msg_id.encode() + b"." + timestamp.encode() + b"." + body
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    for item in signatures.split():
        version, _, value = item.partition(",")
        if version == "v1" and hmac.compare_digest(value, expected):
            return True
    return False
