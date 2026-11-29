"""反复过筛分档单的 CSV 导出。

分档单（items）在下载时逐条带上**定档依据**：按换算定档的条目给出所在台的分位
区间、允许粒径范围和落档说明（待校准台经跨台换算，参考台用自身锚点）；按实测
定档的条目给出实测值与落档说明。复筛单与两侧锚点另表导出，供复核与追溯。
"""

from fastapi import HTTPException

from src.constants.workflow import Decision
from src.services.ranges import get_run

_ITEM_COLUMNS = ['sample_id', 'batch', 'bench', 'test_d50_um', 'reference_d50_um',
                 'reference_measured', 'percentile_low', 'percentile_high',
                 'low_um', 'high_um',
                 'status', 'grade', 'basis', 'basis_detail', 'reason', 'detail',
                 'order_status', 'order_opened_seq', 'order_accepted_seq',
                 'order_withdrawn_seq', 'order_measured_seq', 'order_measured_d50_um']

_ORDER_COLUMNS = ['sample_id', 'status', 'reason', 'detail', 'opened_seq',
                  'accepted_seq', 'withdrawn_seq', 'measured_seq', 'measured_d50_um']

_ANCHOR_COLUMNS = ['bench', 'pass_ids', 'segments', 'total_beads', 'support_um',
                   'edges_um', 'cumulative']


def _require_approved(review):
    if review is None or review.decision != Decision.APPROVED:
        raise HTTPException(409, '复核通过后可下载正式分档单')


def _cell(item, order, column):
    if column == 'batch':
        return item.get('batch')
    if column.startswith('order_'):
        return order.get(column[len('order_'):])
    value = item.get(column)
    if column in ('status', 'grade', 'basis', 'basis_detail', 'reason', 'detail',
                  'order_status'):
        return value or ''
    return value


def _item_table(result):
    rows = []
    for item in result['items']:
        item = {**item, 'batch': result['batch']}
        order = item.get('order') or {}
        rows.append({column: _cell(item, order, column) for column in _ITEM_COLUMNS})
    return {'key': 'items', 'columns': _ITEM_COLUMNS, 'rows': rows}


def _orders_table(result):
    rows = [{column: order.get(column) for column in _ORDER_COLUMNS}
            for order in result['orders']]
    return {'key': 'orders', 'columns': _ORDER_COLUMNS, 'rows': rows}


def _anchors_table(result):
    rows = []
    for bench in ('test', 'reference'):
        anchor = result['anchors'][bench]
        rows.append({
            'bench': bench,
            'pass_ids': '|'.join(anchor['passes']),
            'segments': anchor['segments'],
            'total_beads': anchor['total_beads'],
            'support_um': '|'.join(f'{edge:g}' for edge in anchor['support_um']),
            'edges_um': '|'.join(f'{edge:g}' for edge in anchor['edges_um']),
            'cumulative': '|'.join(str(count) for count in anchor['cumulative']),
        })
    return {'key': 'anchors', 'columns': _ANCHOR_COLUMNS, 'rows': rows}


def range_csv(session, run_id, key, actor):
    run, review = get_run(session, run_id, actor)
    _require_approved(review)
    builders = {'items': _item_table, 'orders': _orders_table, 'anchors': _anchors_table}
    if key not in builders:
        raise LookupError('找不到结果表')
    return builders[key](run.result)
