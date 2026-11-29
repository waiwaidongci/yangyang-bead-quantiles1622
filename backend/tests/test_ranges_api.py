"""反复过筛换算范围的接口用例：导入、运行、补筛、接单、实测、复核与导出。"""

import csv
import io
import os
import tempfile
import uuid

os.environ['DATABASE_URL'] = f"sqlite:///{tempfile.mkdtemp(prefix='ranges-api-')}/{uuid.uuid4().hex}.db"
os.environ['SEED_DEMO'] = 'true'

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from src.main import app  # noqa: E402


@pytest.fixture(scope='module')
def client():
    with TestClient(app) as test_client:
        yield test_client


def _token(client, email):
    response = client.post('/api/auth/login', json={'email': email, 'password': 'Demo-2611!'})
    assert response.status_code == 200, response.text
    return {'Authorization': f'Bearer {response.json()["access_token"]}'}


@pytest.fixture(scope='module')
def analyst(client):
    return _token(client, 'analyst@demo.local')


@pytest.fixture(scope='module')
def admin(client):
    return _token(client, 'admin@demo.local')


@pytest.fixture(scope='module')
def viewer(client):
    return _token(client, 'viewer@demo.local')


def _dataset_id(client, analyst):
    return client.get('/api/ranges/datasets', headers=analyst).json()[0]['id']


def _new_run(client, analyst, label):
    response = client.post('/api/ranges', headers=analyst,
                           json={'label': label, 'dataset_id': _dataset_id(client, analyst),
                                 'settings': {}})
    assert response.status_code == 201, response.text
    return response.json()['id']


def _late_payload(client, analyst):
    text = client.get('/api/ranges/demo-late.csv', headers=analyst).text
    rows = list(csv.DictReader(io.StringIO(text.lstrip('﻿'))))
    return {
        'test': [{'pass_id': row['pass_id'], 'lower_um': row['lower_um'],
                  'upper_um': row['upper_um'], 'bead_count': row['bead_count']}
                 for row in rows if row['bench'] == 'test'],
        'reference': [{'pass_id': row['pass_id'], 'lower_um': row['lower_um'],
                       'upper_um': row['upper_um'], 'bead_count': row['bead_count']}
                      for row in rows if row['bench'] == 'reference'],
    }


def test_spec_exposes_range_contract(client, analyst):
    body = client.get('/api/ranges/spec', headers=analyst).json()
    assert body['id'] == 'yangyang-bead-quantiles-ranges'
    assert 'pass_id' in body['columns']
    assert body['columns'][0] == 'stage'
    assert body['parameters']['fine_cut_um']['default'] == 150.0


def test_demo_initial_run_opens_resieve_orders(client, analyst):
    run_id = _new_run(client, analyst, '初筛分档')
    body = client.get(f'/api/ranges/{run_id}', headers=analyst).json()
    result = body['result']
    statuses = {item['sample_id']: item['status'] for item in result['items']}
    assert statuses['GB-1129-01'] == 'graded'
    assert statuses['GB-1129-03'] == 'resieve_pending'
    assert statuses['GB-1129-09'] == 'resieve_pending'
    pending = {order['sample_id'] for order in result['orders'] if order['status'] == 'pending'}
    assert pending == {'GB-1129-03', 'GB-1129-04', 'GB-1129-05', 'GB-1129-06',
                       'GB-1129-09', 'GB-1129-10', 'RF-1129-11'}
    assert result['metrics']['graded'] == 4
    reference = {item['sample_id']: item for item in result['items']}['RF-1129-11']
    assert reference['bench'] == 'reference'
    assert reference['status'] == 'resieve_pending'
    assert reference['low_um'] == 130.0


def test_late_records_withdraw_unaccepted_orders_and_grade_them(client, analyst):
    run_id = _new_run(client, analyst, '补筛撤单')
    response = client.post(f'/api/ranges/{run_id}/late-records', headers=analyst,
                           json=_late_payload(client, analyst))
    assert response.status_code == 200, response.text
    body = client.get(f'/api/ranges/{run_id}', headers=analyst).json()
    items = {item['sample_id']: item for item in body['result']['items']}
    assert items['GB-1129-04']['status'] == 'graded'
    assert items['GB-1129-04']['basis'] == 'conversion'
    assert items['GB-1129-04']['order']['status'] == 'withdrawn'
    orders = {order['sample_id']: order for order in body['result']['orders']}
    assert orders['GB-1129-04']['withdrawn_seq'] is not None
    assert orders['GB-1129-05']['status'] == 'pending'


def test_accepted_order_waits_for_measurement_even_after_late(client, analyst):
    run_id = _new_run(client, analyst, '接单待实测')
    assert client.post(f'/api/ranges/{run_id}/orders/accept', headers=analyst,
                       json={'sample_id': 'GB-1129-05'}).status_code == 200
    assert client.post(f'/api/ranges/{run_id}/late-records', headers=analyst,
                       json=_late_payload(client, analyst)).status_code == 200
    body = client.get(f'/api/ranges/{run_id}', headers=analyst).json()
    item = {entry['sample_id']: entry for entry in body['result']['items']}['GB-1129-05']
    assert item['status'] == 'awaiting_measurement'
    assert item['grade'] is None
    assert item['order']['status'] == 'accepted'
    # 实测后可定档，并以实测为定档依据。
    measured = client.post(f'/api/ranges/{run_id}/orders/measure', headers=analyst,
                           json={'sample_id': 'GB-1129-05', 'd50_um': 228})
    assert measured.status_code == 200, measured.text
    body = client.get(f'/api/ranges/{run_id}', headers=analyst).json()
    item = {entry['sample_id']: entry for entry in body['result']['items']}['GB-1129-05']
    assert item['status'] == 'graded'
    assert item['grade'] == 'coarse'
    assert item['basis'] == 'measured'


def test_measure_without_acceptance_is_rejected(client, analyst):
    run_id = _new_run(client, analyst, '未接单实测')
    response = client.post(f'/api/ranges/{run_id}/orders/measure', headers=analyst,
                           json={'sample_id': 'GB-1129-03', 'd50_um': 155})
    assert response.status_code == 409


def test_add_and_measure_require_existing_order(client, analyst):
    run_id = _new_run(client, analyst, '无单可接')
    response = client.post(f'/api/ranges/{run_id}/orders/accept', headers=analyst,
                           json={'sample_id': 'GB-1129-01'})
    assert response.status_code == 409


def test_review_gates_export_and_export_carries_basis(client, analyst, admin, viewer):
    run_id = _new_run(client, analyst, '下载分档单')
    assert client.get(f'/api/ranges/{run_id}/export/items', headers=admin).status_code == 409
    assert client.post(f'/api/ranges/{run_id}/review', headers=admin,
                       json={'decision': 'approved', 'note': '已核对换算范围与复筛单'}
                       ).status_code == 201
    export = client.get(f'/api/ranges/{run_id}/export/items', headers=viewer)
    assert export.status_code == 200
    header = export.text.lstrip('﻿').splitlines()[0].split(',')
    assert 'basis' in header and 'basis_detail' in header
    rows = list(csv.DictReader(io.StringIO(export.text.lstrip('﻿'))))
    by_id = {row['sample_id']: row for row in rows}
    assert by_id['GB-1129-01']['basis'] == 'conversion'
    assert by_id['GB-1129-01']['grade'] == 'fine'
    assert '分位' in by_id['GB-1129-01']['basis_detail']


def test_late_record_invalidates_review(client, analyst, admin):
    run_id = _new_run(client, analyst, '补筛失效复核')
    client.post(f'/api/ranges/{run_id}/review', headers=admin,
                json={'decision': 'approved', 'note': '已核对换算范围与复筛单'})
    assert client.get(f'/api/ranges/{run_id}/export/items', headers=admin).status_code == 200
    client.post(f'/api/ranges/{run_id}/late-records', headers=analyst,
                json=_late_payload(client, analyst))
    body = client.get(f'/api/ranges/{run_id}', headers=analyst).json()
    assert body['review'] is None
    assert client.get(f'/api/ranges/{run_id}/export/items', headers=admin).status_code == 409


def test_viewer_only_sees_approved(client, analyst, admin, viewer):
    run_id = _new_run(client, analyst, '查阅限制')
    assert client.get(f'/api/ranges/{run_id}', headers=viewer).status_code == 404
    client.post(f'/api/ranges/{run_id}/review', headers=admin,
                json={'decision': 'approved', 'note': '已核对换算范围与复筛单'})
    assert client.get(f'/api/ranges/{run_id}', headers=viewer).status_code == 200


def test_inconsistent_late_sieve_is_rejected(client, analyst):
    run_id = _new_run(client, analyst, '补筛报数不一致')
    payload = {'test': [{'pass_id': 'T-LATE', 'lower_um': 80, 'upper_um': 118,
                         'bead_count': 999}], 'reference': []}
    response = client.post(f'/api/ranges/{run_id}/late-records', headers=analyst, json=payload)
    assert response.status_code == 422
    assert '累计报数' in response.json()['detail']

def test_reference_bench_reading_gets_its_own_range(client, analyst, admin, viewer):
    run_id = _new_run(client, analyst, '参考台报数范围')
    body = client.get(f'/api/ranges/{run_id}', headers=analyst).json()
    item = {entry['sample_id']: entry for entry in body['result']['items']}['RF-1129-11']
    assert item['bench'] == 'reference'
    assert item['test_d50_um'] is None
    assert item['status'] == 'resieve_pending'
    assert item['low_um'] == 130.0
    assert item['high_um'] == 150.0
    assert client.post(f'/api/ranges/{run_id}/orders/accept', headers=analyst,
                       json={'sample_id': 'RF-1129-11'}).status_code == 200
    assert client.post(f'/api/ranges/{run_id}/orders/measure', headers=analyst,
                       json={'sample_id': 'RF-1129-11', 'd50_um': 172}).status_code == 200
    body = client.get(f'/api/ranges/{run_id}', headers=analyst).json()
    item = {entry['sample_id']: entry for entry in body['result']['items']}['RF-1129-11']
    assert item['status'] == 'graded'
    assert item['grade'] == 'medium'
    assert item['basis'] == 'measured'
    assert item['reason'] is None


def test_basis_is_present_for_every_downloaded_item(client, analyst, admin, viewer):
    run_id = _new_run(client, analyst, '逐条定档依据')
    client.post(f'/api/ranges/{run_id}/review', headers=admin,
                json={'decision': 'approved', 'note': '已核对换算范围与复筛单'})
    export = client.get(f'/api/ranges/{run_id}/export/items', headers=viewer)
    rows = list(csv.DictReader(io.StringIO(export.text.lstrip('﻿'))))
    graded = [row for row in rows if row['status'] == 'graded']
    assert graded
    for row in graded:
        assert row['basis'] in ('conversion', 'measured')
        assert row['basis_detail']
