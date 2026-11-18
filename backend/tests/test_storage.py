from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from finance_manager import db
from finance_manager.admin import restore, validate
from conftest import post, sign_in


def test_backup_restore_preserves_audit_and_money(client, book, tmp_path):
    saved = tmp_path / 'backup.sqlite3'
    assert db.backup(client.database_path, str(saved)) == str(saved)
    validate(saved)
    with pytest.raises(FileExistsError):
        db.backup(client.database_path, str(saved))
    post(client, '/api/ledgers', {'name': '备份后新增'})
    assert len(client.get('/api/ledgers').json()) == 2
    # TestClient 各请求之间均关闭 DB 连接，模拟维护停机窗口。
    safety = restore(client.database_path, str(saved))
    assert safety and Path(safety).exists()
    assert client.get('/api/ledgers').status_code == 401
    sign_in(client, 'fixture-user', client.test_password)
    assert len(client.get('/api/ledgers').json()) == 1
    assert client.get(book['root'] + '/balances').json()['net_balance'] == '800.00'
    with db.reading(client.database_path) as c:
        assert c.execute('PRAGMA foreign_keys').fetchone()[0] == 1
        assert c.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
        assert c.execute('PRAGMA busy_timeout').fetchone()[0] == 10000
        assert c.execute('PRAGMA user_version').fetchone()[0] == db.SCHEMA_VERSION
        assert c.execute('PRAGMA foreign_key_check').fetchall() == []


def test_migration_backup_and_refuse_newer_database(tmp_path):
    path = tmp_path / 'legacy.db'
    with sqlite3.connect(path) as c:
        c.execute('CREATE TABLE legacy_note(value TEXT)')
        c.execute("INSERT INTO legacy_note VALUES('保留资料')")
    db.initialize(str(path))
    backups = list(tmp_path.glob('pre-migrate-*.sqlite3'))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as c:
        assert c.execute('SELECT value FROM legacy_note').fetchone()[0] == '保留资料'
    with sqlite3.connect(path) as c:
        c.execute('PRAGMA user_version=99')
    with pytest.raises(RuntimeError, match='比程序新'):
        db.initialize(str(path))


def test_restore_rejects_corrupt_or_wrong_version_before_touching_target(tmp_path):
    target, broken = tmp_path / 'target.db', tmp_path / 'broken.db'
    db.initialize(str(target))
    original = target.read_bytes()
    broken.write_bytes(b'broken')
    with pytest.raises(sqlite3.DatabaseError):
        restore(str(target), str(broken))
    assert target.read_bytes() == original
    db.initialize(str(broken.with_name('future.db')))
    with sqlite3.connect(broken.with_name('future.db')) as c:
        c.execute('PRAGMA user_version=99')
    with pytest.raises(ValueError):
        restore(str(target), str(broken.with_name('future.db')))


def test_admin_cli(tmp_path):
    path = tmp_path / 'cli.db'
    result = subprocess.run([sys.executable, '-m', 'finance_manager.admin', '--database', str(path), 'init'], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    saved = tmp_path / 'saved.db'
    result = subprocess.run([sys.executable, '-m', 'finance_manager.admin', '--database', str(path), 'backup', str(saved)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    result = subprocess.run([sys.executable, '-m', 'finance_manager.admin', '--database', str(path), 'restore', str(saved), '--confirm-stopped'], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
