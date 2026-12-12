"""문의게시판. 회사 · 작성자는 항상 로그인 계정에서 정한다.

운영사 = 모스코(001) + 모스코와 같은 법인 그룹 고객사(모스코 사업장). 지금 들어가 있는 사업장 기준.
탭: 공지사항(notice) · 재고문의(stock) · 시스템문의(system)   (고객문의 탭은 12/06 삭제)
  - 공지사항   = 운영사가 등록 · 수정 · 삭제 · 상단 고정, 모든 고객사가 본다. 답글 없음.
  - 재고 · 시스템문의 = 각 회사가 자기 문의를 등록 · 관리, 운영사는 전체 열람 · 답글 · 시험 등록
처리상태(답글이 있는 탭): 답글 없음 = waiting(답변대기), 마지막 답글이 운영사 = answered(답변완료),
                         마지막 답글이 문의 회사 = followup(추가문의)
글 · 답글 수정 · 삭제: 작성자 본인만 (12/12). 플랫폼 관리자(모스코 MASTER)는 모든 글 · 답글을 수정 · 삭제한다.

사내게시판 › 공지사항 (12/12, area='company', 메뉴 NOTICE): 문의게시판 공지사항과 같은 글 · 화면을 회사마다 따로 쓴다.
  - category = 'company', 지금 들어가 있는 회사(사업장) 글만 보인다. 모스코 · 다른 회사도 못 본다.
  - 공지사항 메뉴 권한을 받은 사람이 보고 · 등록 · 상단 고정. 답글 없음.
  - 수정 · 삭제 = 작성자 본인 + 그 회사 관리자(퇴사자 글 정리).
  - 문의게시판(area='support')에서는 이 글이 보이지 않는다.
"""
from typing import Literal

from fastapi import HTTPException
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel, ConfigDict, Field

from time import monotonic

from db import connect
from security import has_platform_admin_role

Category = Literal['notice', 'stock', 'system']           # 문의게시판 탭 (주소 조건)
PostCategory = Literal['notice', 'stock', 'system', 'company']
Status = Literal['', 'waiting', 'followup', 'answered']
CATEGORIES = ('notice', 'stock', 'system')
COMPANY_TABS = ('stock', 'system')  # 회사가 쓰는 문의 탭
COMPANY_NOTICE = 'company'          # 사내게시판 › 공지사항 (회사마다)
NO_REPLY = ('notice', COMPANY_NOTICE)   # 답글 없는 탭
PINNABLE = ('notice', COMPANY_NOTICE)   # 상단 고정할 수 있는 탭
SUPPORT, COMPANY = 'support', 'company'   # 게시판 구역: 문의게시판 / 사내게시판
OPERATOR = '001'
# 운영사 고객사: 모스코(001) + 모스코와 같은 법인 그룹(모스코 사업장). SQL 안에서 쓰는 목록 (답변완료 판단)
OPERATOR_COMPANIES_SQL = """(SELECT oc.companyid FROM company01t oc
    WHERE oc.companyid = '001'
       OR (oc.company_group IS NOT NULL
           AND oc.company_group = (SELECT og.company_group FROM company01t og WHERE og.companyid = '001')))"""
_OPERATOR_CACHE = {'until': 0.0, 'ids': frozenset({OPERATOR})}


def operator_companies() -> frozenset:
    """운영사 고객사 코드 (10초 기억 — 고객사관리에서 법인 그룹을 바꾸면 곧 반영)."""
    if monotonic() >= _OPERATOR_CACHE['until']:
        with connect() as connection, connection.cursor() as cursor:
            cursor.execute(OPERATOR_COMPANIES_SQL.strip()[1:-1])
            _OPERATOR_CACHE['ids'] = frozenset(row[0] for row in cursor.fetchall()) | {OPERATOR}
        _OPERATOR_CACHE['until'] = monotonic() + 10
    return _OPERATOR_CACHE['ids']


class PostInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    category: PostCategory
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=20000)
    phone: str = Field(default='', max_length=50)
    pinned: bool = False  # 공지사항만, 운영사만 적용


class ReplyInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    reply: str = Field(min_length=1, max_length=20000)


def is_operator(user):
    return user['companyid'] in operator_companies()


def in_area(category, area):
    return (category == COMPANY_NOTICE) == (area == COMPANY)


def can_create(user, category, area=SUPPORT):
    if not in_area(category, area):
        return False
    return area == COMPANY or is_operator(user) or category in COMPANY_TABS


def is_company_admin(user):
    """그 회사 관리자 (사내 공지 정리용). 모스코 쪽은 MASTER."""
    return str(user.get('authority') or '').upper() in ('SUBMASTER', 'MASTER')


def visible_categories(user):
    return CATEGORIES   # 공지사항은 모든 고객사가 본다 (쓰기는 운영사만)


def visibility(user, area=SUPPORT):
    if area == COMPANY:   # 사내 공지: 지금 회사 글만 (모스코 · 운영사도 다른 회사 것은 못 봄)
        return "(category = 'company' AND companyid = %s)", [user['companyid']]
    if is_operator(user):
        return "category IN ('notice', 'stock', 'system')", []
    return "(category = 'notice' OR (category IN ('stock', 'system') AND companyid = %s))", [user['companyid']]


def is_author(row, user):
    """작성자 본인인가 (같은 회사 + 같은 로그인 계정). 같은 회사의 다른 직원은 아니다."""
    return row.get('companyid') == user['companyid'] and str(row.get('created_by') or '').lower() == str(user.get('email') or '').lower()


def permissions(item, user):
    item = dict(item)
    if item['category'] == COMPANY_NOTICE:   # 사내 공지: 작성자 본인 + 그 회사 관리자, 보는 사람은 누구나 고정
        same = item['companyid'] == user['companyid']
        item.update(can_edit=same and (is_author(item, user) or is_company_admin(user)), can_reply=False, can_pin=same, operator=False)
        return item
    item['can_edit'] = has_platform_admin_role(user) or (is_author(item, user) and can_create(user, item['category']))
    item['can_reply'] = item['category'] not in NO_REPLY and (
        is_operator(user) or item['companyid'] == user['companyid']
    )
    item['can_pin'] = is_operator(user) and item['category'] in PINNABLE
    item['operator'] = item['companyid'] in operator_companies()   # 운영사가 쓴 글 (화면 '운영사' 표시)
    return item


# 목록 · 상세 공통: 답글 수 · 마지막 답글 회사 · 처리상태
_STATUS_SQL = """
    CASE WHEN b.category IN ('notice', 'company') THEN b.category
         WHEN lr.last_company IS NULL THEN 'waiting'
         WHEN lr.last_company IN """ + OPERATOR_COMPANIES_SQL + """ THEN 'answered'
         ELSE 'followup' END
"""
_LATEST_REPLY_JOIN = """
    LEFT JOIN LATERAL (
        SELECT r.companyid AS last_company, r.created_at AS last_at FROM boardreply01t r
        WHERE r.board_id = b.id ORDER BY r.created_at DESC, r.id DESC LIMIT 1
    ) lr ON TRUE
"""


def find_post(cursor, post_id, user, lock=False, area=SUPPORT):
    scope, args = visibility(user, area)
    cursor.execute(f'SELECT * FROM board01t WHERE id = %s AND {scope}' + (' FOR UPDATE' if lock else ''), [post_id, *args])
    item = cursor.fetchone()
    if not item:
        raise HTTPException(404, '게시글을 찾을 수 없습니다.')
    return permissions(item, user)


def list_posts(user, category, keyword, page, page_size, status='', company='', date_from=None, date_to=None, area=SUPPORT):
    scope, args = visibility(user, area)
    where = f'{scope} AND category = %s'
    args.append(category)
    # 등록일 기간 (한국 날짜 기준)
    if date_from:
        where += " AND b.created_at >= (%s::date)::timestamp AT TIME ZONE 'Asia/Seoul'"
        args.append(date_from)
    if date_to:
        where += " AND b.created_at < ((%s::date + 1)::timestamp AT TIME ZONE 'Asia/Seoul')"
        args.append(date_to)
    # 회사 이름 (운영사만 여러 회사 글을 보므로 의미가 있다)
    if company:
        literal = company.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        where += " AND b.companyname ILIKE %s"
        args.append(f'%{literal}%')
    if keyword:
        where += " AND (title ILIKE %s OR content ILIKE %s)"
        literal = keyword.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        args.extend([f'%{literal}%', f'%{literal}%'])
    if status and category not in NO_REPLY:
        where += f' AND ({_STATUS_SQL}) = %s'
        args.append(status)
    with connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute('SELECT companyname FROM company01t WHERE companyid = %s', (OPERATOR,))
        management_company = cursor.fetchone()
        management_company_name = (management_company or {}).get('companyname') or ''
        cursor.execute(f'SELECT COUNT(*) AS total FROM board01t b {_LATEST_REPLY_JOIN} WHERE {where}', args)
        total = cursor.fetchone()['total']
        cursor.execute(f'''SELECT b.id, b.category, b.title, b.companyid, b.companyname, b.created_name,
                          b.created_by, b.updated_by, b.updated_name, b.created_at, b.updated_at, b.pinned,
                          (SELECT COUNT(*) FROM boardreply01t c WHERE c.board_id = b.id) AS reply_count,
                          lr.last_at AS last_reply_at, {_STATUS_SQL} AS status
                          FROM board01t b {_LATEST_REPLY_JOIN} WHERE {where}
                          ORDER BY b.pinned DESC, b.id DESC LIMIT %s OFFSET %s''',
                       [*args, page_size, (page - 1) * page_size])
        return {'items': cursor.fetchall(), 'total': total, 'can_create': can_create(user, category, area),
                'is_operator': is_operator(user), 'management_company_name': management_company_name}


def summary(user):
    """탭별 건수와 처리가 필요한 문의 수 (운영사 = 답변대기 + 추가문의, 회사 = 운영사 답변을 기다리는 내 문의)."""
    scope, args = visibility(user)
    with connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(f'''SELECT b.category, COUNT(*) AS total,
                                  COUNT(*) FILTER (WHERE ({_STATUS_SQL}) IN ('waiting', 'followup')) AS pending,
                                  COUNT(*) FILTER (WHERE ({_STATUS_SQL}) = 'waiting') AS waiting,
                                  COUNT(*) FILTER (WHERE ({_STATUS_SQL}) = 'followup') AS followup
                           FROM board01t b {_LATEST_REPLY_JOIN} WHERE {scope} GROUP BY b.category''', args)
        rows = {row['category']: row for row in cursor.fetchall()}
    return {'categories': {key: {name: (rows.get(key) or {}).get(name, 0) for name in ('total', 'pending', 'waiting', 'followup')}
                           for key in visible_categories(user)},
            'is_operator': is_operator(user)}


def get_post(user, post_id, area=SUPPORT):
    with connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        item = with_replies(cursor, find_post(cursor, post_id, user, area=area), user)
        _mark_read(cursor, post_id, user)   # 글을 열면 이 글의 헤더 알림이 사라진다
        return item


def _mark_read(cursor, post_id, user):
    cursor.execute('''INSERT INTO board_read01t (board_id, useremail) VALUES (%s, %s)
                      ON CONFLICT (board_id, useremail) DO UPDATE SET read_at = CURRENT_TIMESTAMP, updatedat = CURRENT_TIMESTAMP''',
                   (post_id, user['email']))


NOTICE_DAYS = 30   # 새 공지 알림: 최근 30일 공지 중 안 연 것
ANSWER_DAYS = 7    # 답변 알림: 최근 7일 안에 달린 답변 중 안 연 것
NOTIFY_LIMIT = 30


def notifications(user):
    """헤더 알림(종)용 게시판 알림. 글을 열면(읽음) 사라진다.
    운영사: 답변대기 · 추가문의 문의 (고객이 마지막으로 쓴 뒤 아직 안 연 것)
    고객사: 내가 쓴 문의에 달린 운영사 답변(최근 7일) · 새 공지(최근 30일)"""
    email = user['email']
    with connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        if is_operator(user):
            cursor.execute(f'''SELECT * FROM (
                                 SELECT b.id, b.category, b.title, b.companyname, b.created_name,
                                        {_STATUS_SQL} AS status, COALESCE(lr.last_at, b.created_at) AS event_at, rd.read_at
                                   FROM board01t b {_LATEST_REPLY_JOIN}
                                   LEFT JOIN board_read01t rd ON rd.board_id = b.id AND rd.useremail = %s
                                  WHERE b.category IN ('stock', 'system')) x
                               WHERE x.status IN ('waiting', 'followup') AND (x.read_at IS NULL OR x.read_at < x.event_at)
                               ORDER BY x.event_at DESC LIMIT %s''', (email, NOTIFY_LIMIT))
            rows = [{**row, 'kind': 'inquiry'} for row in cursor.fetchall()]
        else:
            cursor.execute(f'''SELECT * FROM (
                                 SELECT b.id, b.category, b.title, b.companyname, b.created_name,
                                        {_STATUS_SQL} AS status, lr.last_at AS event_at, rd.read_at
                                   FROM board01t b {_LATEST_REPLY_JOIN}
                                   LEFT JOIN board_read01t rd ON rd.board_id = b.id AND rd.useremail = %s
                                  WHERE b.category IN ('stock', 'system') AND b.companyid = %s AND b.created_by = %s) x
                               WHERE x.status = 'answered' AND x.event_at >= CURRENT_TIMESTAMP - make_interval(days => %s)
                                 AND (x.read_at IS NULL OR x.read_at < x.event_at)
                               ORDER BY x.event_at DESC LIMIT %s''', (email, user['companyid'], email, ANSWER_DAYS, NOTIFY_LIMIT))
            rows = [{**row, 'kind': 'answer'} for row in cursor.fetchall()]
            cursor.execute('''SELECT b.id, b.category, b.title, b.companyname, b.created_name, 'notice' AS status, b.created_at AS event_at
                                FROM board01t b
                                LEFT JOIN board_read01t rd ON rd.board_id = b.id AND rd.useremail = %s
                               WHERE b.category = 'notice' AND rd.board_id IS NULL
                                 AND b.created_at >= CURRENT_TIMESTAMP - make_interval(days => %s)
                               ORDER BY b.created_at DESC LIMIT %s''', (email, NOTICE_DAYS, NOTIFY_LIMIT))
            rows += [{**row, 'kind': 'notice'} for row in cursor.fetchall()]
    rows.sort(key=lambda row: row['event_at'], reverse=True)
    items = [{key: row.get(key) for key in ('id', 'category', 'title', 'companyname', 'created_name', 'status', 'event_at', 'kind')} for row in rows]
    return {'items': items[:NOTIFY_LIMIT], 'count': len(items), 'is_operator': is_operator(user)}


def company_notifications(user):
    """헤더 알림(종) — 사내 공지 (12/12): 지금 회사의 최근 30일 사내 공지 중 내가 안 연 것. 내가 쓴 공지는 빼고, 글을 열면 사라진다."""
    with connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute('''SELECT b.id, b.category, b.title, b.companyname, b.created_name, 'company' AS status, b.created_at AS event_at
                            FROM board01t b
                            LEFT JOIN board_read01t rd ON rd.board_id = b.id AND rd.useremail = %s
                           WHERE b.category = 'company' AND b.companyid = %s AND rd.board_id IS NULL
                             AND LOWER(COALESCE(b.created_by, '')) <> LOWER(%s)
                             AND b.created_at >= CURRENT_TIMESTAMP - make_interval(days => %s)
                           ORDER BY b.created_at DESC LIMIT %s''', (user['email'], user['companyid'], user['email'], NOTICE_DAYS, NOTIFY_LIMIT))
        rows = cursor.fetchall()
    items = [{**{key: row.get(key) for key in ('id', 'category', 'title', 'companyname', 'created_name', 'status', 'event_at')}, 'kind': 'company'}
             for row in rows]
    return {'items': items, 'count': len(items)}


def with_replies(cursor, item, user=None):
    cursor.execute('''SELECT id, companyid, companyname, created_name, created_by, content, created_at, updated_at, updated_name
                      FROM boardreply01t WHERE board_id=%s ORDER BY created_at, id''', (item['id'],))
    replies = cursor.fetchall()
    operators = operator_companies()
    replies = [dict(reply, operator=reply.get('companyid') in operators) for reply in replies]
    if user is not None:
        replies = [dict(reply, can_edit=reply_can_edit(reply, user), can_delete=reply_can_delete(reply, user)) for reply in replies]
    item['replies'] = replies
    last = replies[-1] if replies else None
    item['status'] = (item['category'] if item['category'] in NO_REPLY else 'waiting' if not last
                      else 'answered' if last.get('companyid') in operators else 'followup')
    return item


def reply_can_edit(reply, user):
    return has_platform_admin_role(user) or is_author(reply, user)


def reply_can_delete(reply, user):
    return reply_can_edit(reply, user)


def create_post(user, data, area=SUPPORT):
    if not can_create(user, data.category, area):
        raise HTTPException(403, '이 게시판에 글을 등록할 권한이 없습니다.')
    pinned = bool(data.pinned) and data.category in PINNABLE and (area == COMPANY or is_operator(user))
    with connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute('''INSERT INTO board01t
            (category, title, content, phone, companyid, companyname, created_by, created_name, pinned)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
            (data.category, data.title, data.content, data.phone, user['companyid'],
             user['companyname'], user['email'], user['username'], pinned))
        return with_replies(cursor, permissions(cursor.fetchone(), user), user)


def update_post(user, post_id, data, area=SUPPORT):
    with connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        item = find_post(cursor, post_id, user, lock=True, area=area)
        if not item['can_edit'] or data.category != item['category']:
            raise HTTPException(403, '게시글을 수정할 권한이 없습니다.')
        pinned = bool(data.pinned) if item['can_pin'] else bool(item.get('pinned'))
        cursor.execute('''UPDATE board01t SET title=%s, content=%s, phone=%s, pinned=%s,
            updated_by=%s, updated_name=%s, updated_at=NOW() WHERE id=%s RETURNING *''',
            (data.title, data.content, data.phone, pinned, user['email'], user['username'], post_id))
        return with_replies(cursor, permissions(cursor.fetchone(), user), user)


def set_pinned(user, post_id, pinned, area=SUPPORT):
    with connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        item = find_post(cursor, post_id, user, lock=True, area=area)
        if not item['can_pin']:
            raise HTTPException(403, '상단 고정은 공지사항만 설정할 수 있습니다.')
        cursor.execute('UPDATE board01t SET pinned=%s WHERE id=%s RETURNING *', (bool(pinned), post_id))
        return with_replies(cursor, permissions(cursor.fetchone(), user), user)


def delete_post(user, post_id, area=SUPPORT):
    with connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        item = find_post(cursor, post_id, user, lock=True, area=area)
        if not item['can_edit']:
            raise HTTPException(403, '게시글을 삭제할 권한이 없습니다.')
        cursor.execute('DELETE FROM board01t WHERE id=%s', (post_id,))


def save_reply(user, post_id, data):
    with connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        item = find_post(cursor, post_id, user, lock=True)
        if not item['can_reply']:
            raise HTTPException(403, '답변을 작성할 권한이 없습니다.')
        cursor.execute('''INSERT INTO boardreply01t
            (board_id, companyid, companyname, created_by, created_name, content)
            VALUES (%s,%s,%s,%s,%s,%s)''',
            (post_id, user['companyid'], user['companyname'], user['email'], user['username'], data.reply))
        # 답글은 게시글의 수정자 · 수정일시를 바꾸지 않는다 (답변 상태는 마지막 답글로 계산)
        cursor.execute('SELECT * FROM board01t WHERE id=%s', (post_id,))
        return with_replies(cursor, permissions(cursor.fetchone(), user), user)


def _find_reply(cursor, post_id, reply_id, user):
    find_post(cursor, post_id, user, lock=True)  # 게시글을 볼 수 있어야 답글도 다룬다
    cursor.execute('SELECT * FROM boardreply01t WHERE id=%s AND board_id=%s FOR UPDATE', (reply_id, post_id))
    reply = cursor.fetchone()
    if not reply:
        raise HTTPException(404, '답글을 찾을 수 없습니다.')
    return reply


def update_reply(user, post_id, reply_id, data):
    with connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        reply = _find_reply(cursor, post_id, reply_id, user)
        if not reply_can_edit(reply, user):
            raise HTTPException(403, '본인이 작성한 답글만 수정할 수 있습니다.')
        cursor.execute('UPDATE boardreply01t SET content=%s, updated_at=NOW(), updated_by=%s, updated_name=%s WHERE id=%s',
                       (data.reply, user['email'], user['username'], reply_id))
        cursor.execute('SELECT * FROM board01t WHERE id=%s', (post_id,))
        return with_replies(cursor, permissions(cursor.fetchone(), user), user)


def delete_reply(user, post_id, reply_id):
    with connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        reply = _find_reply(cursor, post_id, reply_id, user)
        if not reply_can_delete(reply, user):
            raise HTTPException(403, '답글을 삭제할 권한이 없습니다.')
        cursor.execute('DELETE FROM boardreply01t WHERE id=%s', (reply_id,))
        cursor.execute('SELECT * FROM board01t WHERE id=%s', (post_id,))
        return with_replies(cursor, permissions(cursor.fetchone(), user), user)
