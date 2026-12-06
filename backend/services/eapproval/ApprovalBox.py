"""결재함 · 보낸문서함 한 목록: 전자결재 문서(eappr_doc01t) + 통제 승인요청(approval_request01t).

두 종류를 같은 칸(상태 · 번호 · 구분 · 신청자 · 제목 · 결재 진행 · 일시)으로 합쳐 정렬 · 페이지를 나눈다. 새 테이블 없음.
  box = todo : 결재 대기 — 내가 결재선에 남아 있는 진행 중 건 (내 차례가 위로, 아직 차례가 아니면 'n차 대기')
        done : 결재 완료 — 내가 직접 승인 · 반려한 단계가 있는 건
        mine : 내가 올린 것 — 내가 신청한 문서(임시저장 제외) · 내가 요청한 통제 건
  결재 문서는 그 화면의 메뉴권한(결재함: 결재 대기 · 완료, 보낸문서함: 내가 올린 것)이 있을 때만 섞는다. 통제 건은 결재선에 있거나 내가 올린 것만 (통제관리 권한자의
  회사 전체 관리는 결재설정 › 진행 문서 › [통제 승인]).
  상세는 화면이 종류별로 기존 화면(문서 상세 · 통제 상세)을 그대로 쓴다 → item 에 원래 행을 담는다.
"""
import json

import db as _db
from services.control import Approval as control
from services.eapproval import EApproval as eappr

# 상태: 두 종류를 같은 이름으로 (문서 '결재중' · 통제 '대기' → 진행중)
STATUS_LABEL = {"PENDING": "진행중", "PROCESSING": "진행중", "APPROVED": "완료", "REJECTED": "반려", "CANCELED": "회수"}   # 통제 요청 취소 = 회수 (전자결재와 같은 말)
STATUSES = {"PENDING", "APPROVED", "REJECTED", "CANCELED"}
BOXES = {"todo", "done", "mine"}


def _parse_category(category: str) -> tuple[bool, bool, str, str]:
    """'' 전체 · 'DOC' 결재 문서 전체 · 'DOC:LEAVE' 양식 · 'CONTROL' 통제 전체 · 'CONTROL:OUTBOUND' 대상
    → (문서 포함, 통제 포함, 양식 코드, 통제 대상)"""
    text = str(category or "").strip().upper()
    if not text:
        return True, True, "", ""
    kind, _, code = text.partition(":")
    if kind == "DOC":
        return True, False, code, ""
    if kind == "CONTROL":
        return False, True, "", code
    raise ValueError("구분을 다시 선택해 주세요.")


def list_box(user: dict, box: str = "todo", status: str = "", category: str = "", q: str = "",
             date_from=None, date_to=None, page: int = 1, page_size: int = 30) -> dict:
    if box not in BOXES:
        raise ValueError("목록 구분을 다시 선택해 주세요.")
    status = str(status or "").upper()
    if status and status not in STATUSES:
        raise ValueError("상태를 다시 선택해 주세요.")
    companyid, email = user["companyid"], user.get("email")
    with_doc, with_ctl, formcode, target = _parse_category(category)
    with_doc = with_doc and eappr._has(user, {"mine": eappr.MENU_MINE, "done": eappr.MENU_DONE}.get(box, eappr.MENU_INBOX))
    text = q.strip()
    pattern = f"%{text}%"

    parts, params = [], []
    if with_doc and status != "CANCELED":   # 문서에는 '취소'가 없다
        where, p = ["d.companyid = %s"], [companyid]
        if box == "todo":
            where += ["d.status = 'PENDING'",
                      "EXISTS (SELECT 1 FROM eappr_step01t s WHERE s.companyid = d.companyid AND s.docno = d.docno AND s.approver = %s "
                      "AND s.status = 'WAIT' AND s.step >= d.current_step)"]
            p.append(email)
        elif box == "done":   # 본인이 직접 처리한 단계만 (본인 단계 자동 승인 · 관리자 반려 제외 — 전자결재 '결재 완료'와 같음)
            where.append("EXISTS (SELECT 1 FROM eappr_step01t s WHERE s.companyid = d.companyid AND s.docno = d.docno AND s.approver = %s "
                         "AND s.status <> 'WAIT' AND s.updated_by = s.approver)")
            p.append(email)
        else:
            where += ["d.created_by = %s", "d.status <> 'DRAFT'"]
            p.append(email)
        if status:
            where.append("d.status = %s")
            p.append(status)
        if formcode:
            where.append("d.formcode = %s")
            p.append(formcode)
        if date_from:
            where.append("COALESCE(d.submitted_at, d.createdat) >= (%s::date)::timestamp AT TIME ZONE 'Asia/Seoul'")
            p.append(date_from)
        if date_to:
            where.append("COALESCE(d.submitted_at, d.createdat) < (%s::date + 1)::timestamp AT TIME ZONE 'Asia/Seoul'")
            p.append(date_to)
        if text:
            where.append("(d.docno ILIKE %s OR d.title ILIKE %s OR w.username ILIKE %s)")
            p += [pattern] * 3
        my_turn = ("(d.status = 'PENDING' AND EXISTS (SELECT 1 FROM eappr_step01t s WHERE s.companyid = d.companyid AND s.docno = d.docno "
                   "AND s.step = d.current_step AND s.approver = %s AND s.status = 'WAIT'))")
        parts.append(f"""SELECT 'doc' AS kind, d.docno AS no, {my_turn} AS my_turn, (d.status = 'PENDING') AS pend,
                                COALESCE(d.submitted_at, d.createdat) AS at
                           FROM eappr_doc01t d LEFT JOIN user01t w ON w.companyid = d.companyid AND w.email = d.created_by
                          WHERE {' AND '.join(where)}""")
        params += [email, *p]
    if with_ctl:
        where, p = ["q.companyid = %s"], [companyid]
        if box == "todo":
            where += ["q.status = 'PENDING'", "q.steps @> %s::jsonb"]
            p.append(json.dumps([{"approver": email, "status": "WAIT"}]))
        elif box == "done":   # 본인이 직접 승인 · 반려한 단계 (관리자 반려 · 결재자 변경은 acted_by 가 달라 빠짐)
            where.append("q.steps @> %s::jsonb")
            p.append(json.dumps([{"approver": email, "acted_by": email}]))
        else:
            where.append("q.created_by = %s")
            p.append(email)
        if status:
            where.append("q.status = %s")
            p.append(status)
        if target:
            where.append("q.target = %s")
            p.append(target)
        if date_from:
            where.append("q.createdat >= (%s::date)::timestamp AT TIME ZONE 'Asia/Seoul'")
            p.append(date_from)
        if date_to:
            where.append("q.createdat < (%s::date + 1)::timestamp AT TIME ZONE 'Asia/Seoul'")
            p.append(date_to)
        if text:
            where.append(f"(q.requestno ILIKE %s OR q.summary ILIKE %s OR ru.username ILIKE %s OR {control._PARTY_SQL} ILIKE %s)")
            p += [pattern] * 4
        parts.append(f"""SELECT 'control' AS kind, q.requestno AS no, ({control._MY_TURN_SQL}) AS my_turn, (q.status = 'PENDING') AS pend,
                                q.createdat AS at
                           FROM approval_request01t q{control._USER_JOINS}
                          WHERE {' AND '.join(where)}""")
        params += [email, *p]
    if not parts:
        return {"items": [], "total": 0, "page": page, "page_size": page_size}

    with _db.connect() as connection, connection.cursor() as cursor:
        # 1) 두 종류의 키만 합쳐 정렬 · 페이지 (내 차례 → 진행중 → 최근)  2) 고른 줄만 종류별 기존 조회로 내용을 붙인다
        cursor.execute(
            f"""WITH keys AS ({' UNION ALL '.join(parts)})
                SELECT kind, no, COUNT(*) OVER () AS total FROM keys
                 ORDER BY my_turn DESC, pend DESC, at DESC, no DESC LIMIT %s OFFSET %s""",
            (*params, page_size, (page - 1) * page_size),
        )
        keys = cursor.fetchall()
        total = keys[0][2] if keys else 0
        if not keys and page > 1:
            cursor.execute(f"SELECT COUNT(*) FROM ({' UNION ALL '.join(parts)}) k", params)
            total = cursor.fetchone()[0]
        doc_nos = [no for kind, no, _ in keys if kind == "doc"]
        ctl_nos = [no for kind, no, _ in keys if kind == "control"]
        docs, ctls = {}, {}
        if doc_nos:
            names = eappr._user_names(cursor, companyid)
            cursor.execute(
                f"""SELECT {eappr._DOC_COLUMNS},
                           (SELECT MIN(s.step) FROM eappr_step01t s WHERE s.companyid = d.companyid AND s.docno = d.docno
                              AND s.approver = %s AND s.status = 'WAIT') AS my_step
                      FROM {eappr._DOC_FROM} WHERE d.companyid = %s AND d.docno = ANY(%s)""",
                (email, companyid, doc_nos),
            )
            docs = {row["docno"]: eappr._decorate(row, names) for row in eappr._rows(cursor)}
            # 결재 멈춤: 지금 결재자가 결재할 수 없음(사용중지 · 전자결재 권한 없음) — 진행 문서와 같은 기준
            state = eappr._approver_state(cursor, companyid)
            for row in docs.values():
                approver = row.get("current_approver")
                row["stalled"] = bool(row["status"] == "PENDING" and approver and (state.get(approver) or {"problem": "계정 없음"})["problem"])
        if ctl_nos:
            cursor.execute(f"SELECT {control._REQUEST_COLUMNS} FROM {control._REQUEST_FROM} WHERE q.companyid = %s AND q.requestno = ANY(%s)",
                           (companyid, ctl_nos))
            rows = [control._decorate(row, email) for row in control._rows(cursor)]
            ctls = {row["requestno"]: row for row in control._attach_steps(cursor, companyid, rows, email)}

    items = []
    for kind, no, _ in keys:
        if kind == "doc" and no in docs:
            d = docs[no]
            pending = d["status"] == "PENDING"
            items.append({
                "kind": "doc", "no": no, "status": d["status"], "status_label": STATUS_LABEL.get(d["status"], d["status_label"]),
                "category": f"전자결재 · {d['formname']}", "writer_name": d.get("writer_name"), "title": d.get("title") or "(제목 없음)",
                "step_total": d.get("step_total") or 0, "step_done": d.get("step_done") or 0,
                "current_approver_name": d.get("current_approver_name") if pending else "",
                "my_turn": bool(pending and d.get("my_step") is not None and d.get("my_step") == d.get("current_step")),
                "my_step": d.get("my_step") if pending else None, "stalled": bool(d.get("stalled")), "warn": False, "at": d.get("submitted_at") or d.get("createdat"),
                "item": d,
            })
        elif kind == "control" and no in ctls:
            c = ctls[no]
            items.append({
                "kind": "control", "no": no, "status": c["status"], "status_label": STATUS_LABEL.get(c["status"], c["status_label"]),
                "category": f"승인통제 · {c['target_label']} {c['action_label']}", "writer_name": c.get("requested_name"),
                "title": c.get("party") or c.get("note") or c.get("summary") or "",   # 금액은 목록에 넣지 않는다 (상세에서 본다)
                "step_total": c.get("step_total") or 0, "step_done": c.get("step_done") or 0,
                "current_approver_name": c.get("current_approver_name") or "", "my_turn": bool(c.get("my_turn")),
                "my_step": c.get("my_step"), "stalled": bool(c.get("stalled")), "warn": bool(c.get("warn")), "at": c.get("requested_at"),
                "item": c,
            })
    return {"items": items, "total": total, "page": page, "page_size": page_size}
