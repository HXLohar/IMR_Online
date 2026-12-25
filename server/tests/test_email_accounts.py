import re

import pytest
from fastapi.testclient import TestClient

import app
from tests.registration import answer_question
import db
import email_accounts


@pytest.fixture
def flow(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'email.sqlite3')
    monkeypatch.setenv('IMR_EMAIL_CODE_KEY', 'test-only')
    monkeypatch.setattr(email_accounts, 'enabled', lambda: True)
    sent = []
    monkeypatch.setattr(email_accounts, 'send_mail', lambda *args: sent.append(args))
    with TestClient(app.app) as client:
        yield client, sent


def test_email_verification_and_recovery(flow):
    client, sent = flow
    login = {'username':'email_player', 'password':'old-password'}
    email = {'email':'Player@example.com'}
    response = client.post('/api/auth/register',json={**answer_question(client),**login,**email,'language':'zh-Hant'})
    assert response.status_code == 200 and 'email' not in response.json()['user']
    assert client.get('/api/account/email').json()['email'] == 'player@example.com'
    recovery = {'username':login['username'],**email}
    assert client.post('/api/account/recovery/send',json=recovery).status_code == 200
    assert sent == []
    assert client.post('/api/account/email/send',json=email).status_code == 200
    assert '15 分鐘' in sent[-1][2]
    code = re.search(r'[0-9A-F]{8}',sent[-1][2]).group()
    assert client.post('/api/account/email/verify',json={**email,'code':f' {code.lower()} '}).status_code == 200
    assert client.post('/api/account/email/send',json={'email':'another@example.com'}).status_code == 409
    assert client.post('/api/account/language',json={'language':'en'}).status_code == 200
    assert client.post('/api/account/recovery/send',json=recovery).status_code == 200
    assert sent[-1][1] == 'IMR Online verification code'
    code = re.search(r'[0-9A-F]{8}',sent[-1][2]).group()
    assert client.post('/api/account/recovery/reset',json={**recovery,'code':code}).status_code == 200
    assert client.get('/api/me').status_code == 401
    assert client.post('/api/account/recovery/reset',json={**recovery,'code':code}).status_code == 400
    assert client.post('/api/auth/login',json=login).status_code == 401
    password = re.search(r'Your new password is (.{8})\.',sent[-1][2]).group(1)
    for pattern in ('[A-Z]','[a-z]','[0-9]','[^a-zA-Z0-9]'):
        assert len(re.findall(pattern,password)) == 2
    assert client.post('/api/auth/login',json={**login,'password':password}).status_code == 200


def test_code_lifetime_and_failed_delivery(flow,monkeypatch):
    client,sent = flow
    email = {'email':'test@example.com'}
    login = {'username':'mail_failure','password':'old-password'}
    assert client.post('/api/auth/register',json={**answer_question(client),**login,'language':'zh-Hans'}).status_code == 200
    assert client.post('/api/account/email/send',json=email).status_code == 200
    assert '15 分钟' in sent[-1][2]
    code = re.search(r'[0-9A-F]{8}',sent[-1][2]).group()
    with db._connect() as conn:
        conn.execute('UPDATE email_challenges SET issued=issued-901')
    assert client.post('/api/account/email/verify',json={**email,'code':code}).status_code == 400
    with db._connect() as conn:
        conn.execute('UPDATE email_challenges SET issued=issued+201')
    assert client.post('/api/account/email/verify',json={**email,'code':code}).status_code == 200
    recovery = {'username':login['username'],**email}
    assert client.post('/api/account/recovery/send',json=recovery).status_code == 200
    code = re.search(r'[0-9A-F]{8}',sent[-1][2]).group()
    def fail(*args):
        raise OSError('mail unavailable')
    monkeypatch.setattr(email_accounts,'send_mail',fail)
    assert client.post('/api/account/recovery/reset',json={**recovery,'code':code}).status_code == 503
    assert client.get('/api/me').status_code == 200
    assert client.post('/api/auth/login',json=login).status_code == 200
