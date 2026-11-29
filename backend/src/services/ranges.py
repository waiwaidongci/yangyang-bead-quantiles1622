"""反复过筛换算范围的运行、补筛、接单、实测与复核服务。

补筛、接单、实测都在一个事务里先锁运行行，再按事件**入账序号**顺序重算。事件
落库后的自增 id 就是实际入账顺序，所以并发时后办者一定读到先办成者的事件。
"""

import hashlib
import json
import logging

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm.exc import StaleDataError

from src.constants.workflow import Decision, RangeStatus, Role
from src.domain.ranges import evaluate, parse_range_rows, validate_options
from src.domain.spec import LATE, RANGE_COLUMNS, REFERENCE, TEST
from src.models.range import RangeDataset, RangeEvent, RangeReview, RangeRun
from src.services.audit import record, utc_stamp

MAX_RETRIES = 4


# ---------------------------------------------------------------------------
# 台账导入
# ---------------------------------------------------------------------------


def dataset_overview(dataset):
    return {'id': dataset.id, 'name': dataset.name, 'checksum': dataset.checksum,
            'count': len(dataset.rows)}


def list_datasets(session):
    statement = select(RangeDataset).order_by(RangeDataset.id.desc()).limit(100)
    return [dataset_overview(dataset) for dataset in session.scalars(statement)]


def get_dataset(session, dataset_id):
    dataset = session.get(RangeDataset, dataset_id)
    if dataset is None:
        raise LookupError('找不到反复过筛台账')
    return dataset


def add_dataset(session, name, rows, owner):
    cells = [{column: str(row[column]) if row[column] is not None else '' for column in RANGE_COLUMNS}
             for row in rows]
    parse_range_rows(cells)
    encoded = json.dumps(cells, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    dataset = RangeDataset(name=name, rows=cells, checksum=hashlib.sha256(encoded).hexdigest(),
                           created_by=owner)
    session.add(dataset)
    session.flush()
    return dataset


def import_dataset(session, name, csv_text, owner):
    from src.utils.csv_files import read_rows
    dataset = add_dataset(session, name, read_rows(csv_text, RANGE_COLUMNS), owner)
    record(session, 'range_dataset.imported', dataset.id, owner)
    session.commit()
    return dataset_overview(dataset)


# ---------------------------------------------------------------------------
# 运行
# ---------------------------------------------------------------------------


def _event_records(session, run_id):
    events = session.scalars(select(RangeEvent).where(RangeEvent.run_id == run_id)
                             .order_by(RangeEvent.id)).all()
    loaded = []
    for event in events:
        payload = dict(event.payload or {})
        payload['seq'] = event.id
        loaded.append({'type': event.kind, **payload})
    return loaded


def _render(run, dataset_rows, events):
    try:
        study = parse_range_rows(dataset_rows)
        run.result = evaluate(study, events, run.settings)
        run.error = None
        run.status = RangeStatus.COMPLETED
    except ValueError as error:
        run.result = None
        run.error = str(error)
        run.status = RangeStatus.FAILED
    except Exception:
        logging.getLogger(__name__).exception('分档运行 %s 计算失败', run.id)
        run.result = None
        run.error = '计算遇到内部错误，请检查台账后重试。'
        run.status = RangeStatus.FAILED


def _run_info(run, review):
    result = run.result or {}
    return {
        'id': run.id, 'label': run.label, 'dataset_id': run.dataset_id,
        'created_at': run.created_at, 'status': run.status, 'settings': run.settings,
        'decision': review.decision if review else None,
        'metrics': result.get('metrics') if result else None,
        'error': run.error,
    }


def _review_info(review):
    return {'run_id': review.run_id, 'decision': review.decision, 'note': review.note,
            'created_at': review.created_at}


def create_run(session, payload, actor):
    dataset = get_dataset(session, payload.dataset_id)
    validate_options(payload.settings or {})
    run = RangeRun(label=payload.label, dataset_id=dataset.id, created_by=actor.id,
                   created_at=utc_stamp(), status=RangeStatus.COMPLETED,
                   settings=dict(payload.settings or {}))
    _render(run, dataset.rows, [])
    session.add(run)
    session.flush()
    record(session, 'range.queued', run.id, actor.id)
    session.commit()
    return _run_info(run, None)


def get_run(session, run_id, actor):
    run = session.get(RangeRun, run_id)
    review = session.get(RangeReview, run.id) if run else None
    if run is None or (actor.role == Role.VIEWER and (
            review is None or review.decision != Decision.APPROVED)):
        raise LookupError('找不到可查看的分档运行')
    return run, review


def run_detail(session, run_id, actor):
    run, review = get_run(session, run_id, actor)
    return {**_run_info(run, review), 'result': run.result,
            'review': _review_info(review) if review else None,
            'events': [{'seq': event.id, 'type': event.kind, 'created_at': event.created_at}
                       for event in session.scalars(
                           select(RangeEvent).where(RangeEvent.run_id == run_id)
                           .order_by(RangeEvent.id))]}


def list_runs(session, actor):
    statement = (select(RangeRun, RangeReview)
                 .outerjoin(RangeReview, RangeRun.id == RangeReview.run_id)
                 .order_by(RangeRun.id.desc()).limit(100))
    if actor.role == Role.VIEWER:
        statement = statement.where(RangeReview.decision == Decision.APPROVED)
    return [_run_info(run, review) for run, review in session.execute(statement)]


# ---------------------------------------------------------------------------
# 事件入账：补筛 / 接单 / 实测
# ---------------------------------------------------------------------------


def _lock_run(session, run_id):
    """先对运行行做一次更新取得写锁，再重读；保证事件按提交先后入账。"""
    run = session.scalar(select(RangeRun).where(RangeRun.id == run_id).with_for_update())
    if run is None:
        raise LookupError('找不到分档运行')
    return run


def _append(session, run, kind, payload, actor):
    if run.status == RangeStatus.FAILED:
        raise HTTPException(409, '仅成功完成的分档运行可补录，请核对台账后重试')
    dataset = get_dataset(session, run.dataset_id)
    event = RangeEvent(run_id=run.id, kind=kind, payload=payload, actor_id=actor.id,
                       created_at=utc_stamp())
    session.add(event)
    session.flush()
    events = _event_records(session, run.id)
    # 先试算，补筛报数不一致等输入问题按 422 原子退回，不留半套状态。
    result = evaluate(parse_range_rows(dataset.rows), events, run.settings)
    _invalidate_review(session, run)
    run.result = result
    run.error = None
    run.status = RangeStatus.COMPLETED
    record(session, f'range.{kind}', run.id, actor.id)
    session.commit()
    return _run_info(run, None)


def _invalidate_review(session, run):
    review = session.get(RangeReview, run.id)
    if review is not None:
        session.delete(review)
        run.status = RangeStatus.COMPLETED


def _mutate(session, run_id, action):
    for _ in range(MAX_RETRIES):
        run = _lock_run(session, run_id)
        try:
            result = action(run)
            session.commit()
            return result
        except StaleDataError:
            session.rollback()
    raise HTTPException(409, '补筛与接单并发冲突，请刷新后按最新状态重试')


def add_late_records(session, run_id, payload, actor):
    cells = {
        TEST: [row.model_dump() for row in payload.test],
        REFERENCE: [row.model_dump() for row in payload.reference],
    }
    if not cells[TEST] and not cells[REFERENCE]:
        raise ValueError('请至少提交一台的晚到补筛段')

    def action(run):
        return _append(session, run, LATE, cells, actor)

    return _mutate(session, run_id, action)


def accept_order(session, run_id, sample_id, actor):
    def action(run):
        result = run.result or {}
        pending = {order['sample_id'] for order in result.get('orders', [])
                   if order['status'] == 'pending'}
        if sample_id not in pending:
            raise HTTPException(409, f'样本 {sample_id} 没有待接的复筛单')
        return _append(session, run, 'accept', {'sample_id': sample_id}, actor)

    return _mutate(session, run_id, action)


def measure_order(session, run_id, sample_id, d50_um, actor):
    try:
        reading = float(d50_um)
    except (TypeError, ValueError) as exc:
        raise ValueError('实测 D50 必须为数值') from exc
    if not 0 < reading <= 10_000.0:
        raise ValueError('实测 D50 必须大于 0 且不超过 10000 μm')

    def action(run):
        result = run.result or {}
        accepted = {order['sample_id'] for order in result.get('orders', [])
                    if order['status'] == 'accepted'}
        if sample_id not in accepted:
            raise HTTPException(409, f'样本 {sample_id} 的复筛单尚未接单，不能登记实测')
        return _append(session, run, 'measure', {'sample_id': sample_id, 'd50_um': reading}, actor)

    return _mutate(session, run_id, action)


# ---------------------------------------------------------------------------
# 复核
# ---------------------------------------------------------------------------


def review(session, run_id, payload, actor):
    run = _lock_run(session, run_id)
    if run.status != RangeStatus.COMPLETED or run.result is None:
        raise HTTPException(409, '仅成功完成的分档运行可复核')
    if session.get(RangeReview, run_id) is not None:
        raise HTTPException(409, '该运行已复核，仅可复核一次')
    item = RangeReview(run_id=run_id, reviewer_id=actor.id, decision=payload.decision,
                       note=payload.note, created_at=utc_stamp())
    session.add(item)
    run.status = RangeStatus.APPROVED if payload.decision == Decision.APPROVED else RangeStatus.REJECTED
    record(session, 'review.' + payload.decision, run_id, actor.id)
    session.commit()
    return _review_info(item)

