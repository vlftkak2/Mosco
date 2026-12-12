"""문의게시판 API — 메뉴 권한(CUSTOMER_SUPPORT)을 받은 계정만. 탭 · 글 권한은 그대로 Board.py 에서 회사 기준으로 판단."""
from datetime import date

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from security import require_menu_access
from services.system import Board

router = APIRouter(prefix='/api/board', tags=['board'])
board_user = require_menu_access('CUSTOMER_SUPPORT')


@router.get('')
def list_posts(category: Board.Category = 'notice', keyword: str = Query('', max_length=200),
               status: Board.Status = '', page: int = Query(1, ge=1), page_size: int = Query(15, ge=1, le=200),
               company: str = Query('', max_length=100), date_from: date | None = None, date_to: date | None = None,
               user: dict = Depends(board_user)):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail='시작일은 종료일보다 늦을 수 없습니다.')
    return Board.list_posts(user, category, keyword.strip(), page, page_size, status, company.strip(), date_from, date_to)


@router.get('/summary')
def summary(user: dict = Depends(board_user)):
    return Board.summary(user)


@router.get('/notifications')
def notifications(user: dict = Depends(board_user)):
    """헤더 알림(종): 운영사 = 답변 기다리는 문의, 고객사 = 내 문의 답변 · 새 공지. 글을 열면 사라진다."""
    return Board.notifications(user)


@router.post('', status_code=201)
def create_post(data: Board.PostInput, user: dict = Depends(board_user)):
    return {'item': Board.create_post(user, data)}


@router.get('/{post_id}')
def get_post(post_id: int, user: dict = Depends(board_user)):
    return {'item': Board.get_post(user, post_id)}


@router.put('/{post_id}')
def update_post(post_id: int, data: Board.PostInput, user: dict = Depends(board_user)):
    return {'item': Board.update_post(user, post_id, data)}


@router.delete('/{post_id}')
def delete_post(post_id: int, user: dict = Depends(board_user)):
    Board.delete_post(user, post_id)
    return {'success': True}


@router.put('/{post_id}/pin')
def set_pinned(post_id: int, pinned: bool = Body(..., embed=True), user: dict = Depends(board_user)):
    return {'item': Board.set_pinned(user, post_id, pinned)}


@router.post('/{post_id}/replies', status_code=201)
@router.put('/{post_id}/reply', deprecated=True)
def save_reply(post_id: int, data: Board.ReplyInput, user: dict = Depends(board_user)):
    return {'item': Board.save_reply(user, post_id, data)}


@router.put('/{post_id}/replies/{reply_id}')
def update_reply(post_id: int, reply_id: int, data: Board.ReplyInput, user: dict = Depends(board_user)):
    return {'item': Board.update_reply(user, post_id, reply_id, data)}


@router.delete('/{post_id}/replies/{reply_id}')
def delete_reply(post_id: int, reply_id: int, user: dict = Depends(board_user)):
    return {'item': Board.delete_reply(user, post_id, reply_id)}
