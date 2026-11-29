"""补筛与接单并发的服务层用例：按实际入账顺序裁决。"""

import os
import tempfile
import threading
import uuid

os.environ.setdefault('DATABASE_URL', f"sqlite:///{tempfile.mkdtemp(prefix='ranges-conc-')}/{uuid.uuid4().hex}.db")
os.environ.setdefault('SEED_DEMO', 'true')

from migrations.bootstrap import bootstrap  # noqa: E402
from scripts.seed_demo import seed  # noqa: E402
from src.config.database import Session  # noqa: E402
from src.domain.fixtures import range_late_rows  # noqa: E402
from src.domain.spec import REFERENCE, TEST  # noqa: E402
from src.models.account import Account  # noqa: E402
from src.models.range import RangeDataset, RangeEvent  # noqa: E402
from src.schemas.ranges import LateSieve, SegmentRow  # noqa: E402
from src.services import ranges  # noqa: E402


def _late_payload():
    rows = range_late_rows()
    def segments(bench):
        return [SegmentRow(pass_id=row['pass_id'], lower_um=row['lower_um'],
                           upper_um=row['upper_um'], bead_count=row['bead_count'])
                for row in rows if row['bench'] == bench]
    return LateSieve(test=segments(TEST), reference=segments(REFERENCE))


def _setup(label):
    bootstrap()
    seed()
    with Session.begin() as session:
        admin = session.query(Account).filter_by(role='admin').first()
        analyst = session.query(Account).filter_by(role='analyst').first()
        dataset = session.query(RangeDataset).first()
        dataset_id, analyst_id, admin_id = dataset.id, analyst.id, admin.id
    with Session() as session:
        analyst = session.get(Account, analyst_id)
        info = ranges.create_run(session, type('P', (), {
            'label': label, 'dataset_id': dataset_id, 'settings': {}}), analyst)
    with Session() as session:
        admin = session.get(Account, admin_id)
        run_id = info['id']
    return run_id, analyst_id


def test_events_are_replayed_in_recorded_order():
    run_id, analyst_id = _setup('顺序裁决')
    with Session() as session:
        analyst = session.get(Account, analyst_id)
        ranges.accept_order(session, run_id, 'GB-1129-05', analyst)
        ranges.add_late_records(session, run_id, _late_payload(), analyst)
    with Session() as session:
        analyst = session.get(Account, analyst_id)
        run, _ = ranges.get_run(session, run_id, analyst)
        items = {item['sample_id']: item for item in run.result['items']}
        assert items['GB-1129-05']['status'] == 'awaiting_measurement'
        assert items['GB-1129-04']['order']['status'] == 'withdrawn'


def test_concurrent_accept_and_late_serialize():
    run_id, analyst_id = _setup('并发裁决')
    barrier = threading.Barrier(2)
    results = {}

    def accept():
        with Session() as session:
            analyst = session.get(Account, analyst_id)
            barrier.wait()
            try:
                ranges.accept_order(session, run_id, 'GB-1129-05', analyst)
                results['accept'] = True
            except Exception as error:  # noqa: BLE001 - 记录后断言
                results['accept_error'] = error

    def late():
        with Session() as session:
            analyst = session.get(Account, analyst_id)
            barrier.wait()
            try:
                ranges.add_late_records(session, run_id, _late_payload(), analyst)
                results['late'] = True
            except Exception as error:  # noqa: BLE001
                results['late_error'] = error

    threads = [threading.Thread(target=accept), threading.Thread(target=late)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    with Session() as session:
        analyst = session.get(Account, analyst_id)
        run, _ = ranges.get_run(session, run_id, analyst)
        events = [(event.id, event.kind) for event in session.query(RangeEvent)
                  .filter_by(run_id=run_id).order_by('id')]
        items = {item['sample_id']: item for item in run.result['items']}
        accept_seq = next(seq for seq, kind in events if kind == 'accept')
        late_seq = next(seq for seq, kind in events if kind == 'late')
        if accept_seq < late_seq:
            # 接单先入账：补筛不撤已接的单，仍等实测。
            assert items['GB-1129-05']['status'] == 'awaiting_measurement'
        else:
            # 补筛先入账：05 仍跨档，接单有效；若补筛已令其单档，接单会失败。
            assert items['GB-1129-05']['order']['status'] in ('accepted', 'withdrawn')
