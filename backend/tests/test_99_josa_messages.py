"""12/05 결정: 안내 문구의 조사는 '을(를)' 처럼 괄호로 쓰지 않고 앞 단어 받침에 맞춘다.

화면(frontend/src)과 서버 문구(backend 서비스)에 괄호 조사가 다시 들어오지 않는지 보고,
DB 함수가 보낸 'MOSCO:' 문구도 화면에 보여 줄 때 조사가 맞춰지는지 본다.
"""
import re
from pathlib import Path

import db
from validation_messages import josa

ROOT = Path(db.__file__).resolve().parents[1]   # 테스트 사본 위치와 상관없이 저장소 기준
MARK = re.compile(r"을\(를\)|은\(는\)|이\(가\)|과\(와\)|와\(과\)")
SKIP = {"venv", "node_modules", "dist", "tests", "_tests_verify", "sql", "__pycache__"}


def _sources():
    for base, patterns in ((ROOT / "backend", ("*.py",)), (ROOT / "frontend" / "src", ("*.js", "*.jsx"))):
        for pattern in patterns:
            for path in base.rglob(pattern):
                if not SKIP.intersection(path.relative_to(ROOT).parts):
                    yield path


def test_no_bracket_josa_in_messages():
    found = []
    for path in _sources():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0] if path.suffix == ".py" else line
            if MARK.search(code) and not code.lstrip().startswith(("//", '"""', "*")):
                found.append(f"{path.relative_to(ROOT)}:{number}")
    assert not found, found


def test_josa_rules():
    assert josa("매출처", "을를") == "매출처를"
    assert josa("매출일자, 매출처", "을를") == "매출일자, 매출처를"
    assert josa("코드 A1", "은는") == "코드 A1은"
    assert josa("'원'", "은는") == "'원'은"
    assert josa("1,250", "이가") == "1,250이"


def test_db_function_message_josa():
    text = "재고 ST2026120500001 / 순번 5은(는) 승인 대기 중인 요청(CA-2026-00001)에 예약되어 있어 줄이거나 지울 수 없습니다."
    assert db._fix_josa(text).startswith("재고 ST2026120500001 / 순번 5는 승인 대기")
    assert db._fix_josa("순번 3은(는) 예약") == "순번 3은 예약"
    assert db._fix_josa("12월까지 마감되어") == "12월까지 마감되어"
