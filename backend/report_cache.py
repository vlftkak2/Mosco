"""무거운 집계(매출이익 · 거래처원장 · 채권채무 · 홈)의 결과 캐시.

계산식은 그대로이고, 같은 회사 · 같은 조건의 결과를 잠깐 다시 쓰는 것뿐이다.
데이터가 틀리지 않게 하는 규칙:
  · 키 = (집계 이름, 회사, 조회 조건 전부, 그 회사의 데이터 버전)
  · 그 회사에서 저장 · 수정 · 삭제 요청(GET 이 아닌 요청)이 들어오면 요청 전과 끝난 뒤에 버전을 올린다
    (request_context.py). → 끝난 뒤에 올리므로 저장 도중에 계산된 값도 다시 쓰이지 않는다.
  · 다른 회사의 저장은 영향이 없다 (회사마다 따로).
  · 그래도 최대 TTL(기본 60초)만 보관한다 — 앱 밖(관리 스크립트 · DB 직접 수정)이나 백엔드를 여러 개 띄운 경우의 안전장치.
결과 객체는 여러 요청이 같이 읽으므로 호출하는 쪽에서 고치지 않는다 (읽기 전용으로 쓴다).
"""
import functools
import os
import threading
import time

TTL_SECONDS = max(0.0, float(os.getenv("REPORT_CACHE_SECONDS", "60") or 60))
MAX_ENTRIES = 300

_lock = threading.Lock()
_versions: dict[str, int] = {}
_entries: dict[tuple, tuple[float, object]] = {}


def bump(companyid: str) -> None:
    """그 회사 데이터가 바뀌었을 수 있다 → 그 회사의 캐시를 모두 무효로 한다."""
    if not companyid:
        return
    with _lock:
        _versions[companyid] = _versions.get(companyid, 0) + 1
        for key in [key for key in _entries if key[1] == companyid]:
            _entries.pop(key, None)


def clear() -> None:
    with _lock:
        _entries.clear()


def cached(name: str):
    """첫 번째 인자가 companyid 인 집계 함수에 붙인다. 나머지 인자 전체가 키가 된다."""
    def decorate(function):
        @functools.wraps(function)
        def wrapper(companyid, *args, **kwargs):
            if TTL_SECONDS <= 0 or not companyid:
                return function(companyid, *args, **kwargs)
            now = time.monotonic()
            with _lock:
                version = _versions.get(companyid, 0)
                key = (name, companyid, version, args, tuple(sorted(kwargs.items())))
                hit = _entries.get(key)
                if hit and hit[0] > now:
                    return hit[1]
            result = function(companyid, *args, **kwargs)
            with _lock:
                # 계산하는 동안 그 회사에 저장이 있었으면(버전이 바뀜) 결과를 남기지 않는다
                if _versions.get(companyid, 0) == version:
                    if len(_entries) >= MAX_ENTRIES:
                        expired = [k for k, v in _entries.items() if v[0] <= now] or list(_entries)[: MAX_ENTRIES // 3]
                        for stale in expired:
                            _entries.pop(stale, None)
                    _entries[key] = (now + TTL_SECONDS, result)
            return result

        wrapper.uncached = function
        return wrapper

    return decorate


@cached("row-count")
def count_rows(companyid: str, sql: str, params: tuple) -> int:
    """목록 화면의 전체 건수 (쪽을 넘겨도 같은 값). sql 은 회사 조건이 들어 있는 SELECT COUNT(*) 한 줄."""
    import db

    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone()[0]
