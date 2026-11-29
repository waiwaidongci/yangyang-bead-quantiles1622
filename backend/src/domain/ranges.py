"""反复过筛的累计报数与跨台换算范围。

业务口径（见 BUSINESS.md「反复过筛的换算范围与复筛单」）：

* 同一校准批在同一台用不同筛网反复过筛，各次过筛覆盖同一堆珠，因此任一筛孔上的
  **累计报数**必须一致；不同筛网只决定能读到哪些筛孔。把同一台各次过筛的累计报数
  按筛孔合并，就得到该台经验分布的一组合法锚点。
* 锚点之间不假设插值，只知道经验累积分布单调。待校准台一条读数 x 的分位区间取
  ``[L(x), U(x)]``：L 为不超过 x 的最大锚点累计数，U 为不小于 x 的最小锚点累计数。
  再按参考台锚点求对应的参考粒径范围 ``[lo, hi]``。
* 换算范围跨过参考档界（两端落在不同档）或算不出（读数超出反复过筛支持区间）时
  开复筛单。
* 晚到的补筛记录只增加锚点、收窄范围。范围因此落入单档时，尚未接单的复筛单撤掉
  并按换算定档；参考台已经接单的仍等实测定档。补筛与接单按实际入账顺序裁决。
"""

from bisect import bisect_right
from dataclasses import dataclass

from .spec import (
    COARSE,
    FINE,
    LATE,
    MAX_DIAMETER_UM,
    MEASURED,
    MEDIUM,
    ORIGINAL,
    RANGE_COLUMNS,
    RANGE_PARAMETERS,
    READING,
    REFERENCE,
    SIEVE,
    TEST,
)

CROSS_GRADE = "cross_grade"
UNCOMPUTABLE = "uncomputable"


@dataclass(frozen=True, slots=True)
class SieveSegment:
    bench: str
    batch: str
    pass_id: str
    lower_um: float
    upper_um: float
    bead_count: int
    source: str = ORIGINAL


@dataclass(frozen=True)
class RangeStudy:
    batch: str
    passes: dict[str, tuple[SieveSegment, ...]]
    readings: dict[str, dict[str, tuple[float, str]]]


# ---------------------------------------------------------------------------
# 解析与组装
# ---------------------------------------------------------------------------


def _printable(value: str, limit: int = 80) -> bool:
    return bool(value) and len(value) <= limit and value.isprintable()


def _diameter(value: str, line: int, field: str) -> float:
    try:
        diameter = float(value)
    except ValueError as exc:
        raise ValueError(f"CSV 第 {line} 行的 {field} 必须为粒径数值") from exc
    if not 0 < diameter <= MAX_DIAMETER_UM:
        raise ValueError(f"CSV 第 {line} 行的 {field} 必须大于 0 且不超过 {MAX_DIAMETER_UM:g} μm")
    return diameter


def parse_range_rows(raw_rows: list[dict[str, str]],
                     columns: tuple[str, ...] = RANGE_COLUMNS) -> RangeStudy:
    """校验反复过筛台账，组装校准批、各台过筛段与两台各自的读数。"""
    if not isinstance(raw_rows, list) or not raw_rows:
        raise ValueError("CSV 至少需要一行记录")
    fields = set(columns)
    passes: dict[str, dict[str, list[SieveSegment]]] = {TEST: {}, REFERENCE: {}}
    readings: dict[str, dict[str, tuple[float, str]]] = {}
    batch = None
    for line, raw in enumerate(raw_rows, start=2):
        if not isinstance(raw, dict) or raw.keys() != fields or any(not isinstance(v, str) for v in raw.values()):
            raise ValueError(f"CSV 第 {line} 行必须使用以下文本字段：{', '.join(columns)}")
        cell = {field: raw[field].strip() for field in columns}
        stage, bench = cell['stage'], cell['bench']
        if stage not in (SIEVE, READING) or bench not in (TEST, REFERENCE):
            raise ValueError(f"CSV 第 {line} 行的 stage 或 bench 无效")
        if not _printable(cell['batch']):
            raise ValueError(f"CSV 第 {line} 行的 batch 须为 1 至 80 个可打印字符")
        if batch is None:
            batch = cell['batch']
        elif cell['batch'] != batch:
            raise ValueError(f"CSV 第 {line} 行属于另一校准批；一次分档只接受同一校准批")

        if stage == SIEVE:
            if cell['sample_id'] or cell['d50_um']:
                raise ValueError(f"CSV 第 {line} 行的过筛记录须留空 sample_id 与 d50_um")
            if not _printable(cell['pass_id']):
                raise ValueError(f"CSV 第 {line} 行的 pass_id 须为 1 至 80 个可打印字符")
            source = cell['source'] or ORIGINAL
            if source not in (ORIGINAL, LATE):
                raise ValueError(f"CSV 第 {line} 行的过筛记录 source 须为 original 或 late")
            if not cell['bead_count'].isascii() or not cell['bead_count'].isdecimal() \
                    or len(cell['bead_count']) > 10:
                raise ValueError(f"CSV 第 {line} 行的过筛记录须填写整数 bead_count")
            start = _diameter(cell['lower_um'], line, 'lower_um')
            stop = _diameter(cell['upper_um'], line, 'upper_um')
            amount = int(cell['bead_count'])
            if start >= stop or amount > 1_000_000_000:
                raise ValueError(f"CSV 第 {line} 行的筛孔区间须递增且珠粒数不得超过 10 亿")
            passes[bench].setdefault(cell['pass_id'], []).append(
                SieveSegment(bench, batch, cell['pass_id'], start, stop, amount, source))
            continue

        if cell['pass_id'] or cell['lower_um'] or cell['upper_um'] or cell['bead_count']:
            raise ValueError(f"CSV 第 {line} 行的读数记录须将过筛字段留空")
        if not _printable(cell['sample_id']):
            raise ValueError(f"CSV 第 {line} 行的 sample_id 须为 1 至 80 个可打印字符")
        source = cell['source'] or ORIGINAL
        if source not in (ORIGINAL, MEASURED):
            raise ValueError(f"CSV 第 {line} 行的读数记录 source 须为 original 或 measured")
        if source == MEASURED and bench != REFERENCE:
            raise ValueError(f"CSV 第 {line} 行的实测读数只能来自参考台")
        d50 = _diameter(cell['d50_um'], line, 'd50_um')
        pair = readings.setdefault(cell['sample_id'], {})
        if bench in pair:
            raise ValueError(f"样本 {cell['sample_id']} 的 {bench} 台读数重复")
        pair[bench] = (d50, source)

    if batch is None:
        raise ValueError("CSV 至少需要一行记录")
    for sample, pair in readings.items():
        if TEST in pair and REFERENCE in pair and pair[REFERENCE][1] != MEASURED:
            raise ValueError(
                f"样本 {sample} 同时有待校准台报数和参考台原始报数；参考台读数只有"
                "作为该样本的实测（source=measured）才能与待校准台读数同列")
    for bench, by_pass in passes.items():
        if not by_pass:
            raise ValueError(f"{bench} 台须至少提供一次过筛记录")
        if len(by_pass) > 24:
            raise ValueError(f"{bench} 台的过筛次数超过 24 次，请拆分台账")
    if not readings:
        raise ValueError("至少需要一条读数")
    if len(readings) > 1000:
        raise ValueError("单个台账最多 1000 个待分档读数")

    assembled = {}
    for bench, by_pass in passes.items():
        rows = []
        for pass_id in sorted(by_pass):
            rows.extend(_ordered_pass(bench, pass_id, by_pass[pass_id]))
        assembled[bench] = tuple(rows)
    anchors_for(TEST, assembled[TEST])
    anchors_for(REFERENCE, assembled[REFERENCE])
    return RangeStudy(batch, assembled, readings)


def _ordered_pass(bench: str, pass_id: str, segments: list[SieveSegment]) -> list[SieveSegment]:
    ordered = sorted(segments, key=lambda entry: entry.lower_um)
    if any(first.upper_um != second.lower_um for first, second in zip(ordered, ordered[1:])):
        raise ValueError(f"{bench} 台 {pass_id} 的筛孔区间须首尾相接，空段请显式填写 0")
    return ordered


def segments_to_passes(segments: list[SieveSegment] | tuple[SieveSegment, ...]
                       ) -> dict[str, list[SieveSegment]]:
    grouped: dict[str, list[SieveSegment]] = {}
    for segment in segments:
        grouped.setdefault(segment.pass_id, []).append(segment)
    ordered = {}
    for pass_id in sorted(grouped):
        ordered[pass_id] = _ordered_pass(grouped[pass_id][0].bench, pass_id, grouped[pass_id])
    return ordered


# ---------------------------------------------------------------------------
# 同一台各次过筛的累计锚点
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Anchors:
    bench: str
    total: int
    edges: tuple[float, ...]
    cumulative: tuple[int, ...]
    pass_ids: tuple[str, ...]

    @property
    def support_um(self) -> tuple[float, float]:
        return self.edges[0], self.edges[-1]

    def percentile_bounds(self, diameter: float) -> tuple[float, float] | None:
        """读数 diameter 在该台的分位区间；超出反复过筛支持区间则算不出。"""
        if not self.edges[0] <= diameter <= self.edges[-1]:
            return None
        index = bisect_right(self.edges, diameter)
        if index and self.edges[index - 1] == diameter:
            value = self.cumulative[index - 1] / self.total
            return value, value
        return self.cumulative[index - 1] / self.total, self.cumulative[index] / self.total

    def quantile_bounds(self, low: float, high: float) -> tuple[float, float]:
        """分位区间 [low, high] 在该台上对应的一维粒径范围。

        只利用锚点的累计数，区间内不假设分布：下界取能与 ``low`` 相容的最小筛孔，
        上界取能与 ``high`` 相容的最大筛孔。若分位恰好等于某锚点累计，对应筛孔
        即为端点；若落在两个锚点之间，则把相邻筛孔都算进范围。
        """
        if low > high:
            low, high = high, low
        required_low = low * self.total
        required_high = high * self.total
        lower = self._lower_edge(required_low)
        upper = self._upper_edge(required_high)
        return lower, upper

    def _lower_edge(self, required: float) -> float:
        """能与累计 required 相容的最小筛孔。"""
        if required <= 1e-9:
            return self.edges[0]
        for index, count in enumerate(self.cumulative):
            if count >= required - 1e-9:
                if abs(count - required) <= 1e-9:
                    return self.edges[index]  # 分位恰在锚点上，端点即该筛孔。
                return self.edges[index - 1] if index else self.edges[0]
        return self.edges[-1]

    def _upper_edge(self, required: float) -> float:
        """能与累计 required 相容的最大筛孔。"""
        for index, count in enumerate(self.cumulative):
            if count >= required - 1e-9:
                return self.edges[index]
        return self.edges[-1]


def anchors_for(bench: str, segments: list[SieveSegment] | tuple[SieveSegment, ...]) -> Anchors:
    """把同一台各次过筛的累计报数合并成合法锚点；报数不一致即拒绝。"""
    grouped = segments_to_passes(segments)
    if not grouped:
        raise ValueError(f"{bench} 台须至少提供一次过筛记录")
    cumulative: dict[float, int] = {}
    owner: dict[float, str] = {}
    for pass_id in sorted(grouped):
        running = 0
        start = grouped[pass_id][0].lower_um
        if start in cumulative and cumulative[start] != 0:
            raise ValueError(
                f"{bench} 台 {pass_id} 从 {start:g} μm 起筛，但该筛孔上已有 "
                f"{owner[start]} 报告 {cumulative[start]} 颗更细的珠粒；反复过筛须覆盖同一"
                "堆珠、从同一最小筛孔起筛，细端珠粒不能漏记")
        cumulative.setdefault(start, 0)
        owner.setdefault(start, pass_id)
        for segment in grouped[pass_id]:
            running += segment.bead_count
            edge = segment.upper_um
            if edge in cumulative and cumulative[edge] != running:
                raise ValueError(
                    f"{bench} 台 {pass_id} 在筛孔 {edge:g} μm 的累计报数 {running} "
                    f"与 {owner[edge]} 的 {cumulative[edge]} 不一致；重叠筛段须来自同一堆珠")
            cumulative[edge] = running
            owner.setdefault(edge, pass_id)
    edges = sorted(cumulative)
    counts = [cumulative[edge] for edge in edges]
    for previous, current, edge in zip(counts, counts[1:], edges[1:]):
        if current < previous:
            raise ValueError(
                f"{bench} 台在筛孔 {edge:g} μm 的累计报数 {current} 小于前一筛孔的 {previous}；"
                "各次过筛的报数来自同一堆珠，累计数不能倒退")
    if counts[-1] <= 0:
        raise ValueError(f"{bench} 台的过筛珠粒总数须为正")
    return Anchors(bench, counts[-1], tuple(edges), tuple(counts), tuple(sorted(grouped)))


# ---------------------------------------------------------------------------
# 换算与定档
# ---------------------------------------------------------------------------


def grade(diameter: float, fine_cut: float, coarse_cut: float) -> str:
    if diameter < fine_cut:
        return FINE
    if diameter < coarse_cut:
        return MEDIUM
    return COARSE


def crosses_grades(low: float, high: float, fine_cut: float, coarse_cut: float) -> bool:
    return grade(low, fine_cut, coarse_cut) != grade(high, fine_cut, coarse_cut)


def convert(reading: float, test: Anchors, reference: Anchors) -> dict:
    """一条待校准台读数的换算范围；算不出时给出原因。"""
    percentiles = test.percentile_bounds(reading)
    if percentiles is None:
        return {'ok': False, 'reason': UNCOMPUTABLE,
                'detail': f"读数 {reading:g} μm 超出反复过筛支持区间 "
                          f"[{test.support_um[0]:g}, {test.support_um[1]:g}] μm"}
    low, high = reference.quantile_bounds(*percentiles)
    return {'ok': True, 'percentile_low': percentiles[0], 'percentile_high': percentiles[1],
            'low_um': low, 'high_um': high}


def classify(reading: float, test: Anchors, reference: Anchors,
             fine_cut: float, coarse_cut: float) -> dict:
    """按换算范围给出单档定档或复筛原因。"""
    converted = convert(reading, test, reference)
    if not converted['ok']:
        return {'gradable': False, 'reason': converted['reason'], 'detail': converted['detail'],
                'percentile_low': None, 'percentile_high': None,
                'low_um': None, 'high_um': None, 'grade': None}
    low, high = converted['low_um'], converted['high_um']
    if crosses_grades(low, high, fine_cut, coarse_cut):
        return {'gradable': False, 'reason': CROSS_GRADE,
                'detail': f"换算范围 [{low:g}, {high:g}] μm 跨 "
                          f"{grade(low, fine_cut, coarse_cut)}/{grade(high, fine_cut, coarse_cut)} 档界"
                          f"（参考档界 {fine_cut:g}/{coarse_cut:g} μm）",
                **converted, 'grade': None}
    return {'gradable': True, 'reason': None, 'detail': None,
            **converted, 'grade': grade(low, fine_cut, coarse_cut)}


def classify_reference(reading: float, reference: Anchors,
                       fine_cut: float, coarse_cut: float) -> dict:
    """参考台自身报数的允许范围：只用参考台锚点，不跨台换算。"""
    percentiles = reference.percentile_bounds(reading)
    if percentiles is None:
        return {'gradable': False, 'reason': UNCOMPUTABLE,
                'detail': f"参考台读数 {reading:g} μm 超出反复过筛支持区间 "
                          f"[{reference.support_um[0]:g}, {reference.support_um[1]:g}] μm",
                'percentile_low': None, 'percentile_high': None,
                'low_um': None, 'high_um': None, 'grade': None}
    low, high = reference.quantile_bounds(*percentiles)
    if crosses_grades(low, high, fine_cut, coarse_cut):
        return {'gradable': False, 'reason': CROSS_GRADE,
                'detail': f"参考台允许范围 [{low:g}, {high:g}] μm 跨 "
                          f"{grade(low, fine_cut, coarse_cut)}/{grade(high, fine_cut, coarse_cut)} 档界"
                          f"（参考档界 {fine_cut:g}/{coarse_cut:g} μm）",
                'percentile_low': percentiles[0], 'percentile_high': percentiles[1],
                'low_um': low, 'high_um': high, 'grade': None}
    return {'gradable': True, 'reason': None, 'detail': None,
            'percentile_low': percentiles[0], 'percentile_high': percentiles[1],
            'low_um': low, 'high_um': high, 'grade': grade(low, fine_cut, coarse_cut)}


def validate_options(options: dict) -> dict[str, float]:
    if not isinstance(options, dict):
        raise ValueError("分析选项必须是对象")
    unknown = options.keys() - RANGE_PARAMETERS.keys()
    if unknown:
        raise ValueError(f"未知分析选项：{', '.join(sorted(map(str, unknown)))}")
    resolved = {}
    for name, rule in RANGE_PARAMETERS.items():
        value = options.get(name, rule["default"])
        if type(value) not in (int, float) or not rule["min"] <= value <= rule["max"]:
            raise ValueError(f"{name} 必须是 {rule['min']:g} 至 {rule['max']:g} 范围内的有限数值")
        resolved[name] = float(value)
    if resolved["fine_cut_um"] >= resolved["coarse_cut_um"]:
        raise ValueError("细档上界必须小于粗档起点")
    return resolved


# ---------------------------------------------------------------------------
# 事件回放：补筛与接单按实际入账顺序裁决
# ---------------------------------------------------------------------------

BASIS_CONVERSION = "conversion"
BASIS_MEASURED = "measured"

ORDER_PENDING = "pending"
ORDER_ACCEPTED = "accepted"
ORDER_MEASURED = "measured"
ORDER_WITHDRAWN = "withdrawn"

ITEM_GRADED = "graded"
ITEM_RESIEVE = "resieve_pending"
ITEM_AWAITING = "awaiting_measurement"

RESIEVE_ORDER_STATUSES = (ORDER_PENDING, ORDER_ACCEPTED, ORDER_MEASURED, ORDER_WITHDRAWN)


@dataclass
class OrderState:
    sample_id: str
    status: str
    reason: str | None
    detail: str | None
    opened_seq: int
    accepted_seq: int | None = None
    withdrawn_seq: int | None = None
    measured_seq: int | None = None
    measured_d50_um: float | None = None

    def as_dict(self) -> dict:
        return {
            'sample_id': self.sample_id, 'status': self.status,
            'reason': self.reason, 'detail': self.detail,
            'opened_seq': self.opened_seq, 'accepted_seq': self.accepted_seq,
            'withdrawn_seq': self.withdrawn_seq, 'measured_seq': self.measured_seq,
            'measured_d50_um': self.measured_d50_um,
        }


def _base_segments(study: RangeStudy, bench: str) -> list[SieveSegment]:
    """台账里登记的全部过筛段作为初始校准；晚到补筛在事件回放时再追加。"""
    return list(study.passes[bench])


def _item_record(sample: str, pair: dict[str, tuple[float, str]]) -> dict:
    test_pair = pair.get(TEST)
    reference_pair = pair.get(REFERENCE)
    return {
        'sample_id': sample,
        'bench': TEST if test_pair else REFERENCE,
        'test_d50_um': test_pair[0] if test_pair else None,
        'reference_d50_um': reference_pair[0] if reference_pair else None,
        'reference_measured': bool(reference_pair and reference_pair[1] == MEASURED),
        'percentile_low': None,
        'percentile_high': None,
        'low_um': None,
        'high_um': None,
        'reason': None,
        'detail': None,
        'status': None,
        'grade': None,
        'basis': None,
        'basis_detail': None,
        'order': None,
    }


def evaluate(study: RangeStudy, events: list[dict] | None, options: dict | None = None) -> dict:
    """按事件入账顺序回放补筛与接单，给出逐条状态与复筛单。

    ``events`` 中每项带 ``seq``（入账序号）、``type`` 与负载；调用方保证 seq 唯一。
    待校准台读数经跨台换算，参考台读数只用参考台锚点；两者都在参考档界上定档。
    """
    config = validate_options(options or {})
    fine, coarse = config['fine_cut_um'], config['coarse_cut_um']
    test_segments = _base_segments(study, TEST)
    reference_segments = _base_segments(study, REFERENCE)
    anchors = {TEST: anchors_for(TEST, test_segments),
               REFERENCE: anchors_for(REFERENCE, reference_segments)}

    items = {}
    for sample in sorted(study.readings):
        items[sample] = _item_record(sample, study.readings[sample])
    orders: dict[str, OrderState] = {}

    def judge(item: dict) -> dict:
        """按条目所在台选择换算口径。"""
        if item['test_d50_um'] is not None:
            return classify(item['test_d50_um'], anchors[TEST], anchors[REFERENCE], fine, coarse)
        return classify_reference(item['reference_d50_um'], anchors[REFERENCE], fine, coarse)

    def reclassify(sample: str, seq: int) -> None:
        item = items[sample]
        if item['basis'] == BASIS_MEASURED:
            return  # 已实测的条目不再受补筛影响
        order = orders.get(sample)
        if order is not None and order.status == ORDER_ACCEPTED:
            return  # 已接单的条目仍等实测，不因补筛撤单
        outcome = judge(item)
        _fill(item, outcome)
        if outcome['gradable']:
            item['status'] = ITEM_GRADED
            item['grade'] = outcome['grade']
            item['basis'] = BASIS_CONVERSION
            item['basis_detail'] = basis_detail(item, outcome)
            if order is not None and order.status == ORDER_PENDING:
                order.status = ORDER_WITHDRAWN
                order.withdrawn_seq = seq
            return
        item['status'] = ITEM_RESIEVE
        item['grade'] = None
        item['basis'] = None
        item['basis_detail'] = None
        if order is None:
            orders[sample] = OrderState(sample, ORDER_PENDING, outcome['reason'],
                                        outcome['detail'], seq)
        else:
            order.reason, order.detail = outcome['reason'], outcome['detail']

    for sample in sorted(items):
        item = items[sample]
        if item['reference_measured'] and item['test_d50_um'] is not None:
            # 带参考台实测的待校准台条目直接按实测定档，标 BASIS_MEASURED。
            item['status'] = ITEM_GRADED
            item['grade'] = grade(item['reference_d50_um'], fine, coarse)
            item['basis'] = BASIS_MEASURED
            item['basis_detail'] = f"参考台实测 {item['reference_d50_um']:g} μm 直接定档"
            continue
        reclassify(sample, 0)

    history = []
    for event in sorted(events or [], key=lambda entry: entry['seq']):
        seq, kind = event['seq'], event['type']
        if kind == 'late':
            for bench in (TEST, REFERENCE):
                existing = test_segments if bench == TEST else reference_segments
                additions = [_late_segment(bench, study.batch, cell)
                             for cell in event.get(bench) or []]
                if not additions:
                    continue
                combined = existing + additions
                anchors[bench] = anchors_for(bench, combined)
                if bench == TEST:
                    test_segments = combined
                else:
                    reference_segments = combined
            for sample in sorted(items):
                reclassify(sample, seq)
        elif kind == 'accept':
            sample = event['sample_id']
            order = orders.get(sample)
            if order is None or order.status != ORDER_PENDING:
                raise ValueError(f"样本 {sample} 没有待接的复筛单，不能接单")
            order.status = ORDER_ACCEPTED
            order.accepted_seq = seq
            item = items[sample]
            item['status'] = ITEM_AWAITING
            item['grade'] = None
            item['basis'] = None
            item['basis_detail'] = None
        elif kind == 'measure':
            sample = event['sample_id']
            order = orders.get(sample)
            if order is None or order.status != ORDER_ACCEPTED:
                raise ValueError(f"样本 {sample} 的复筛单尚未接单，不能登记实测")
            reading = float(event['d50_um'])
            order.status = ORDER_MEASURED
            order.measured_seq = seq
            order.measured_d50_um = reading
            item = items[sample]
            item['reference_d50_um'] = reading
            item['reference_measured'] = True
            item['status'] = ITEM_GRADED
            item['grade'] = grade(reading, fine, coarse)
            item['basis'] = BASIS_MEASURED
            item['basis_detail'] = f"参考台实测 {reading:g} μm 直接定档"
            # 实测已取代换算范围，清掉旧的区间与复筛原因，只留实测点。
            item['low_um'] = item['high_um'] = reading
            item['percentile_low'] = item['percentile_high'] = None
            item['reason'] = item['detail'] = None
        else:
            raise ValueError(f"未知事件类型：{kind}")
        history.append({'seq': seq, 'type': kind,
                        **{key: value for key, value in event.items()
                           if key not in ('seq', 'type', 'test', 'reference')}})

    for item in items.values():
        order = orders.get(item['sample_id'])
        item['order'] = order.as_dict() if order else None

    ordered_items = [items[sample] for sample in sorted(items)]
    counts = {
        ITEM_GRADED: sum(1 for item in ordered_items if item['status'] == ITEM_GRADED),
        ITEM_RESIEVE: sum(1 for item in ordered_items if item['status'] == ITEM_RESIEVE),
        ITEM_AWAITING: sum(1 for item in ordered_items if item['status'] == ITEM_AWAITING),
    }
    order_list = [orders[sample].as_dict() for sample in sorted(orders)]
    order_counts = {status: sum(1 for entry in order_list if entry['status'] == status)
                    for status in RESIEVE_ORDER_STATUSES}
    return {
        'batch': study.batch,
        'options': config,
        'anchors': {
            TEST: _anchors_detail(anchors[TEST], test_segments),
            REFERENCE: _anchors_detail(anchors[REFERENCE], reference_segments),
        },
        'items': ordered_items,
        'orders': order_list,
        'events': history,
        'metrics': {
            'items': len(ordered_items),
            **counts,
            'resieve_orders': len(order_list),
            **{f'orders_{status}': count for status, count in order_counts.items()},
        },
    }


def _fill(item: dict, outcome: dict) -> None:
    for key in ('percentile_low', 'percentile_high', 'low_um', 'high_um', 'reason', 'detail'):
        item[key] = outcome.get(key)


def _late_segment(bench: str, batch: str, cell: dict) -> SieveSegment:
    """把一条晚到补筛记录归一成过筛段；补筛只追加窄段，不重写原登记。"""
    if not isinstance(cell, dict):
        raise ValueError("晚到补筛记录须为对象")
    pass_id = str(cell.get('pass_id') or '').strip()
    if not _printable(pass_id):
        raise ValueError("晚到补筛记录须带 1 至 80 个可打印字符的 pass_id")
    try:
        lower = float(cell.get('lower_um'))
        upper = float(cell.get('upper_um'))
        count = int(cell.get('bead_count'))
    except (TypeError, ValueError) as exc:
        raise ValueError("晚到补筛记录须填写数值 lower_um、upper_um 与整数 bead_count") from exc
    if not 0 < lower < upper <= MAX_DIAMETER_UM:
        raise ValueError("晚到补筛记录的筛孔区间须递增且不超过粒径上限")
    if count < 0 or count > 1_000_000_000:
        raise ValueError("晚到补筛记录的 bead_count 须介于 0 与 10 亿之间")
    return SieveSegment(bench, batch, pass_id, lower, upper, count, LATE)


def basis_detail(item: dict, outcome: dict) -> str:
    """按换算定档的定档依据：待校准台给出分位到参考粒径，参考台给出自身允许范围。"""
    if item['test_d50_um'] is None:
        return (f"参考台自有报数 {item['reference_d50_um']:g} μm → 允许范围 "
                f"[{outcome['low_um']:g}, {outcome['high_um']:g}] μm 落在 {outcome['grade']} 档")
    if outcome['percentile_low'] == outcome['percentile_high']:
        band = f"分位 {outcome['percentile_low']:.4f}"
    else:
        band = f"分位 [{outcome['percentile_low']:.4f}, {outcome['percentile_high']:.4f}]"
    return (f"{band} → 参考粒径范围 [{outcome['low_um']:g}, {outcome['high_um']:g}] μm "
            f"落在 {outcome['grade']} 档")


def _anchors_detail(anchors: Anchors, segments: list[SieveSegment]) -> dict:
    return {
        'bench': anchors.bench,
        'passes': list(anchors.pass_ids),
        'total_beads': anchors.total,
        'support_um': list(anchors.support_um),
        'edges_um': list(anchors.edges),
        'cumulative': list(anchors.cumulative),
        'segments': len(segments),
    }
