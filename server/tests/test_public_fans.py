import db
from fastapi.testclient import TestClient
from app import app


def test_anonymous_catalog_has_no_personal_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'fans.sqlite3')
    with TestClient(app) as client:
        response = client.get('/api/fans')
        assert response.status_code == 200
        data = response.json()
        assert data['personal_stats'] is False and data['fans']
        assert 'level_stats' not in data and 'player_count' not in data
        assert all(not ({'count','regular_count','overtime_count','players'} & set(fan)) for fan in data['fans'])
        assert all({'value','name_c','name_e','desc_c','desc_e','example'} <= set(fan) for fan in data['fans'])


def test_signed_in_catalog_keeps_personal_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'fans.sqlite3')
    with TestClient(app) as client:
        user = db.create_user('fan_viewer', 'long enough password')
        client.cookies.set('imr_session', db.create_session(user['id']))
        data = client.get('/api/fans').json()
        assert data['personal_stats'] is True
        assert 'level_stats' in data and all('count' in fan for fan in data['fans'])
