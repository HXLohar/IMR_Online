import asyncio
import hashlib

import db
import fairness
import pytest
from multiplayer import Lobby


def test_kms_rotation_commitment_and_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'keys.sqlite3')
    db.init_db()
    previous, proof = fairness.begin_match('old', [])
    fairness.finish_match('old')
    monkeypatch.setenv('IMR_WALL_KMS_ARN', 'test-key')
    vault = {}

    class KMS:
        def encrypt(self, *, KeyId, EncryptionContext, Plaintext):
            assert KeyId == 'test-key' and EncryptionContext == {'purpose': 'imr-wall-v1'}
            token = str(len(vault)).encode()
            vault[token] = Plaintext
            return {'CiphertextBlob': token}

        def decrypt(self, *, KeyId, EncryptionContext, CiphertextBlob):
            return {'Plaintext': vault[CiphertextBlob]}

    monkeypatch.setattr(fairness, '_kms', lambda arn: KMS())
    result = fairness.rotate_key(expected_hash=proof['server_key_hash'])
    fairness._decrypt.cache_clear()
    secret, context = fairness.begin_match('new', [])
    assert context['server_key_hash'] == result['current_hash'] == hashlib.sha256(bytes.fromhex(secret)).hexdigest()
    assert fairness.public_keys()['history'][0]['secret'] == previous
    with db._connect() as conn:
        stored = conn.execute('SELECT secret FROM fairness_keys WHERE retired_at IS NULL').fetchone()[0]
        assert stored.startswith('kms:v1:') and secret not in stored
    fairness.finish_match('new')
    with pytest.raises(fairness.StaleKeyError):
        fairness.rotate_key(expected_hash=result['previous_hash'])
    monkeypatch.setattr(KMS, 'decrypt', lambda *a, **kw: {'Plaintext': bytes(32)})
    with pytest.raises(RuntimeError, match='fingerprint'):
        fairness.rotate_key()
    assert fairness.public_keys()['current']['hash'] == result['current_hash']
    fairness._decrypt.cache_clear()
    monkeypatch.delenv('IMR_WALL_KMS_ARN')
    with pytest.raises(RuntimeError, match='IMR_WALL_KMS_ARN'):
        fairness.public_keys()


def test_queue_counts_and_restrictions():
    updates = []

    async def record(_, msg):
        updates.append(msg)

    async def run():
        lobby = Lobby(record, record)
        await lobby.queue(1, 'one', 4)
        assert updates[-1]['match_counts']['4'] == {'waiting': 1, 'playing': 0}
        with pytest.raises(ValueError):
            await lobby.queue(1, 'one', 1)
        with pytest.raises(ValueError):
            await lobby.queue(2, 'two', 8)
        await lobby.leave_queue(1, 4)
        assert updates[-1]['match_counts']['4']['waiting'] == 0
        from types import SimpleNamespace
        for mode in ['room', 'matchmaking', 'practice']:
            lobby.matches[mode] = SimpleNamespace(mode=mode, length=1, finished=False, user_ids=lambda: [1,2,3,4])
        assert lobby.snapshot()['match_counts']['1']['playing'] == 4
        await lobby._match_finished('matchmaking', [])
        assert updates[-1]['match_counts']['1']['playing'] == 0

    asyncio.run(run())
