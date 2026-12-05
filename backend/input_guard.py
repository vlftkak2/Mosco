"""입력값의 NUL 문자(\\x00) 막기 — 12/04 재검증 L4.

PostgreSQL 문자열에는 NUL 문자가 들어갈 수 없어, 검색어 · 입력칸에 NUL 이 섞이면 DB 단계에서 오류가 나
237개 화면 API 가 서버 오류(500)를 냈다 (일부는 영어 내부 문구까지 노출). 각 API 를 고치는 대신
요청 입구에서 주소(경로 · 검색어) · 입력 내용(JSON · 폼)을 한 번 보고 400 으로 돌려준다.

파일 업로드(multipart: 사진 · 엑셀 · PDF)는 내용에 NUL 바이트가 정상적으로 들어 있으므로 보지 않는다.
"""
import json

MESSAGE = "입력값에 쓸 수 없는 문자가 들어 있습니다. 다시 입력해 주세요."
_JSON_NUL = (b"\\u0000",)           # JSON 문자열 안의 NUL 표기 (\u0000)
_URL_NUL = (b"%00", b"\x00")      # 주소 · 폼 안의 NUL


def _has_url_nul(raw: bytes) -> bool:
    return any(token in raw for token in _URL_NUL)


class NulInputGuardMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        raw_path = scope.get("raw_path") or scope.get("path", "").encode("utf-8", "surrogatepass")
        if _has_url_nul(raw_path) or "\x00" in scope.get("path", "") or _has_url_nul(scope.get("query_string") or b""):
            await _reject(send)
            return

        content_type = ""
        for name, value in scope.get("headers") or []:
            if name == b"content-type":
                content_type = value.decode("latin-1").lower()
                break
        # 형식 판정은 FastAPI 와 같게 (12/05 검토 ⑤): 'json' 글자가 경계값(boundary)에 들어간 업로드를 JSON 으로 오인하지 않고,
        # Content-Type 없이 본문을 보낸 요청은 FastAPI 가 JSON 으로 읽으므로 함께 검사한다.
        media_type = content_type.split(";", 1)[0].strip()
        has_body_method = scope.get("method", "GET").upper() not in ("GET", "HEAD", "OPTIONS")
        is_json = (media_type == "application/json" or (media_type.startswith("application/") and media_type.endswith("+json"))
                   or (not media_type and has_body_method))
        is_form = media_type == "application/x-www-form-urlencoded"
        if media_type.startswith("multipart/") or not (is_json or is_form):
            await self.app(scope, receive, send)
            return

        # 본문을 모아 검사한 뒤, 같은 내용을 앱에 다시 넘긴다
        chunks, more = [], True
        while more:
            message = await receive()
            if message["type"] != "http.request":   # 연결 끊김 등
                await self.app(scope, _replay([message]), send)
                return
            chunks.append(message.get("body", b""))
            more = message.get("more_body", False)
        body = b"".join(chunks)
        if b"\x00" in body or (is_json and _json_has_nul(body)) or (is_form and _has_url_nul(body)):
            await _reject(send)
            return
        await self.app(scope, _replay([{"type": "http.request", "body": body, "more_body": False}], receive), send)


def _json_has_nul(body: bytes) -> bool:
    """\\u0000 표기가 보일 때만 실제로 풀어 본다 (글자 그대로 '\\u0000' 을 쓴 경우 '\\\\u0000' 이라 NUL 이 아니다)."""
    if not any(token in body for token in _JSON_NUL):
        return False
    try:
        data = json.loads(body)
    except ValueError:
        return False   # 잘못된 JSON 은 원래대로 입력값 검사(422)가 처리한다

    def walk(value) -> bool:
        if isinstance(value, str):
            return "\x00" in value
        if isinstance(value, dict):
            return any(walk(key) or walk(item) for key, item in value.items())
        if isinstance(value, list):
            return any(walk(item) for item in value)
        return False
    return walk(data)


def _replay(messages, receive=None):
    queue = list(messages)

    async def replay():
        if queue:
            return queue.pop(0)
        if receive is not None:
            return await receive()   # 본문을 다 넘긴 뒤에는 원래 receive (연결 끊김 알림 등)
        return {"type": "http.disconnect"}
    return replay


async def _reject(send):
    body = json.dumps({"detail": MESSAGE}, ensure_ascii=False).encode("utf-8")
    await send({"type": "http.response.start", "status": 400,
                "headers": [(b"content-type", b"application/json; charset=utf-8"),
                            (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})
