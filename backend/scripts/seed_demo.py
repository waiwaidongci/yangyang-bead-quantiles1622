import json

from sqlalchemy import func, select

from migrations.bootstrap import bootstrap
from src.config.database import Session
from src.constants.workflow import Role
from src.domain.fixtures import demo_rows, range_rows
from src.domain.project_info import PROJECT
from src.domain.spec import RANGE_PROJECT
from src.models.account import Account
from src.models.dataset import Dataset
from src.models.range import RangeDataset
from src.services.catalog import add_dataset
from src.services.ranges import add_dataset as add_range_dataset
from src.utils.security import hash_password


def seed():
    with Session.begin() as session:
        owner = None
        for role in Role:
            email = f'{role.value}@demo.local'
            account = session.scalar(select(Account).where(Account.email == email))
            if account is None:
                account = Account(email=email, role=role, password_hash=hash_password('Demo-2611!'))
                session.add(account)
                session.flush()
            if role == Role.ADMIN:
                owner = account.id
        name = PROJECT['dataset_name']
        dataset = session.scalar(select(Dataset).where(Dataset.name == name))
        if not dataset:
            dataset = add_dataset(session, name, demo_rows(), owner)
        range_name = RANGE_PROJECT['dataset_name']
        range_dataset = session.scalar(select(RangeDataset).where(RangeDataset.name == range_name))
        if not range_dataset:
            range_dataset = add_range_dataset(session, range_name, range_rows(), owner)
        return {'accounts': session.scalar(select(func.count()).select_from(Account)),
                'datasets': session.scalar(select(func.count()).select_from(Dataset)),
                'range_datasets': session.scalar(select(func.count()).select_from(RangeDataset)),
                'demo_rows': len(dataset.rows), 'checksum': dataset.checksum,
                'range_rows': len(range_dataset.rows), 'range_checksum': range_dataset.checksum}


if __name__ == '__main__':
    bootstrap()
    print(json.dumps(seed(), ensure_ascii=False))
