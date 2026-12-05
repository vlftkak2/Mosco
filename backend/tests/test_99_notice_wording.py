"""화면 알림 문구 (2026-12-05): 고객사 화면에 테이블명 · 파일 경로 · 환경변수 · 영어 내부 코드 · 개발자 용어를 보이지 않는다.
자세한 원인은 서버 로그에만 남기고, 화면에는 '무엇이 안 됐는지 · 어떻게 하면 되는지'만 높임 문장으로 보여 준다.
"""
import ast
import re
from pathlib import Path

from helpers import T01_MASTER, T01_USER

BACKEND = Path(__file__).resolve().parents[1]
# 개발자에게만 의미 있는 말: 화면 문구(한글 문장)에 섞이면 안 된다
DEV_WORDS = re.compile(
    r"\b[a-z_]+0[0-9]t\b|\.sql\b|\.env\b|backend/|requirements\.txt|pip install|OPENAI|OpenAI|API 키|"
    r"테이블|마이그레이션|데이터베이스|백엔드|서버 로그|토큰 한도|원천 라인|원천행|\bACTIVE\b|\bSUBMASTER\b|\(MASTER\)|"
    r"RECEIPT 또는|BASIC 또는|Y 또는 N(?!으로 입력)|NaN"   # 엑셀에 직접 적는 값 안내('Y 또는 N으로 입력해 주세요')는 허용
)
SQL = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE FROM|WHERE)\b")
KOREAN = re.compile(r"[가-힣]")
# 나중에 고칠 파일을 잠시 빼 둘 때만 쓴다 (AIChat.py는 12/05 수정 완료)
PENDING: set[str] = set()
SKIP_DIRS = {"venv", "tests", "scripts", "sql", "instance", "__pycache__"}
SKIP_FILES = {"services/ai/AIChatGuides.py", "services/ai/AIChatTools.py"}   # AI 에게만 가는 설명 (화면 알림 아님)


def _user_strings(path: Path):
    """한글이 든 문자열 상수 (docstring · logger 호출 · SQL 제외)."""
    tree = ast.parse(path.read_bytes())   # 바이트 그대로 (문자열 안의 CR 문자 보존)
    skip = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)) and node.body \
                and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
            skip.add(id(node.body[0].value))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) \
                and node.func.value.id in ("logger", "logging"):
            skip.update(id(sub) for sub in ast.walk(node))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            text = node.value
            if KOREAN.search(text) and not SQL.search(text):
                yield node.lineno, text


def test_backend_messages_have_no_developer_words():
    found = []
    for path in sorted(BACKEND.rglob("*.py")):
        rel = path.relative_to(BACKEND).as_posix()
        if SKIP_DIRS & set(path.relative_to(BACKEND).parts) or rel in PENDING or rel in SKIP_FILES:
            continue
        for lineno, text in _user_strings(path):
            # AI 주문서인식 프롬프트 · 스키마 설명은 AI 에게만 간다
            if rel == "services/ai/AIOrder.py" and ("추출" in text or "JSON" in text or len(text) > 300):
                continue
            match = DEV_WORDS.search(text)
            if match:
                found.append(f"{rel}:{lineno} [{match.group(0)}] {text[:80]}")
    assert not found, "화면 문구에 개발자 용어가 있습니다:\n" + "\n".join(found)


def test_customer_company_sees_plain_permission_message(api):
    # 모스코 전용 메뉴를 고객사 계정이 부르면: 운영사 코드 · 이름 대신 일반 안내
    for url in ("/api/ai-cost", "/api/shared-stock/summary"):
        response = api.get(url, T01_MASTER)
        assert response.status_code in (403, 404), (url, response.status_code)
        if response.status_code == 403:
            assert "권한이 없습니다" in response.text and "001" not in response.text and "모스코" not in response.text, response.text


def test_receipt_payment_kind_message_is_plain(api):
    body = {"receiptno": "", "receiptdate": "2026-11-10", "transactiontype": "XX", "customcode": "C001", "customname": "매출처A",
            "manager": "", "description": "", "items": []}
    response = api.put("/api/receipt-payment/documents", T01_MASTER, json=body)
    assert response.status_code in (400, 422), response.text
    assert "수금 또는 지급을 선택해 주세요" in response.text and "RECEIPT" not in response.text, response.text


def test_account_authority_message_is_plain(api):
    body = {"companyid": "T01", "email": "wording.check@mosco-test.local", "username": "문구확인", "authority": "BOSS",
            "useyn": "Y", "password": "Wording#2026a"}
    response = api.post("/api/company-users", T01_MASTER, json=body)
    assert response.status_code in (400, 403, 422), response.text
    if response.status_code != 403:
        assert "권한을 다시 선택해 주세요" in response.text and "SUBMASTER" not in response.text, response.text
    assert api.get("/api/ai-cost", T01_USER).status_code in (403, 404)
