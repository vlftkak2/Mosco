"""사내게시판 › 공지사항 API — 메뉴 권한(NOTICE)을 받은 계정만, 지금 회사 글만.
글 · 화면은 문의게시판 공지사항과 같다 (Board.py area='company')."""
from datetime import date

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from security import require_menu_access
from services.system import Board

router = APIRouter(prefix='/api/company-notice', tags=['company-notice'])
notice_user = require_menu_access('NOTICE')
AREA = Board.COMPANY


@router.get('')
def list_posts(keyword: str = Query('', max_length=200), page: int = Query(1, ge=1), page_size: int = Query(15, ge=1, le=200),
               date_from: date | None = None, date_to: date | None = None, user: dict = Depends(notice_user)):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail='시작일은 종료일보다 늦을 수 없습니다.')
    return Board.list_posts(user, Board.COMPANY_NOTICE, keyword.strip(), page, page_size, date_from=date_from, date_to=date_to, area=AREA)


@router.get('/notifications')
def notifications(user: dict = Depends(notice_user)):
    """헤더 알림(종): 최근 30일 안 연 사내 공지 (내가 쓴 것 제외). 글을 열면 사라진다."""
    return Board.company_notifications(user)


@router.post('', status_code=201)
def create_post(data: Board.PostInput, user: dict = Depends(notice_user)):
    return {'item': Board.create_post(user, data, area=AREA)}


@router.get('/{post_id}')
def get_post(post_id: int, user: dict = Depends(notice_user)):
    return {'item': Board.get_post(user, post_id, area=AREA)}


@router.put('/{post_id}')
def update_post(post_id: int, data: Board.PostInput, user: dict = Depends(notice_user)):
    return {'item': Board.update_post(user, post_id, data, area=AREA)}


@router.delete('/{post_id}')
def delete_post(post_id: int, user: dict = Depends(notice_user)):
    Board.delete_post(user, post_id, area=AREA)
    return {'success': True}


@router.put('/{post_id}/pin')
def set_pinned(post_id: int, pinned: bool = Body(..., embed=True), user: dict = Depends(notice_user)):
    return {'item': Board.set_pinned(user, post_id, pinned, area=AREA)}
