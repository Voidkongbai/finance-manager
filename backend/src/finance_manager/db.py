"""SQLite 连接、事务、版本化模式及在线一致性备份。"""
import sqlite3
from contextlib import contextmanager, closing
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

SCHEMA_VERSION = 13
audit_actor = ContextVar("audit_actor", default=None)
SCHEMA_V1 = """
CREATE TABLE ledgers (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, currency TEXT NOT NULL,
 created_at TEXT NOT NULL
);
CREATE TABLE accounts (
 id TEXT PRIMARY KEY, ledger_id TEXT NOT NULL REFERENCES ledgers(id),
 external_key TEXT NOT NULL, name TEXT NOT NULL,
 type TEXT NOT NULL CHECK(type IN ('cash','bank','credit','other')),
 opening_cents INTEGER NOT NULL CHECK(abs(opening_cents)<=99999999999999),
 UNIQUE(ledger_id,external_key), UNIQUE(ledger_id,id)
);
CREATE TABLE categories (
 id TEXT PRIMARY KEY, ledger_id TEXT NOT NULL REFERENCES ledgers(id),
 external_key TEXT NOT NULL, name TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('income','expense')),
 UNIQUE(ledger_id,external_key), UNIQUE(ledger_id,id)
);
CREATE TABLE transactions (
 id TEXT PRIMARY KEY, ledger_id TEXT NOT NULL REFERENCES ledgers(id),
 external_key TEXT NOT NULL, kind TEXT NOT NULL
 CHECK(kind IN ('income','expense','transfer','repayment','refund')),
 date TEXT NOT NULL, amount_cents INTEGER NOT NULL
 CHECK(amount_cents>0 AND amount_cents<=99999999999999),
 source_account_id TEXT, destination_account_id TEXT, category_id TEXT,
 refund_of_id TEXT, memo TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL CHECK(status IN ('active','void')) DEFAULT 'active',
 void_reason TEXT NOT NULL DEFAULT '', fingerprint TEXT NOT NULL,
 created_at TEXT NOT NULL, voided_at TEXT,
 UNIQUE(ledger_id,external_key), UNIQUE(ledger_id,id),
 FOREIGN KEY(ledger_id,source_account_id) REFERENCES accounts(ledger_id,id),
 FOREIGN KEY(ledger_id,destination_account_id) REFERENCES accounts(ledger_id,id),
 FOREIGN KEY(ledger_id,category_id) REFERENCES categories(ledger_id,id),
 FOREIGN KEY(ledger_id,refund_of_id) REFERENCES transactions(ledger_id,id),
 CHECK(source_account_id IS NULL OR destination_account_id IS NULL
       OR source_account_id<>destination_account_id)
);
CREATE INDEX tx_ledger_date ON transactions(ledger_id,status,date,id);
CREATE INDEX tx_refund ON transactions(ledger_id,refund_of_id,status);
CREATE INDEX tx_source ON transactions(ledger_id,source_account_id);
CREATE INDEX tx_destination ON transactions(ledger_id,destination_account_id);
CREATE INDEX tx_category ON transactions(ledger_id,category_id);
CREATE TABLE audit_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 ledger_id TEXT NOT NULL REFERENCES ledgers(id),
 entity_id TEXT NOT NULL, action TEXT NOT NULL,
 detail TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX audit_ledger ON audit_events(ledger_id,id);
PRAGMA user_version=1;
"""


MIGRATION_2 = """
CREATE TABLE users (
 id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
 password_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
 credential_version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL
);
ALTER TABLE ledgers ADD COLUMN owner_user_id TEXT REFERENCES users(id);
CREATE INDEX ledger_owner ON ledgers(owner_user_id);
ALTER TABLE audit_events ADD COLUMN actor_user_id TEXT REFERENCES users(id);
CREATE TABLE auth_sessions (
 token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
 credential_version INTEGER NOT NULL, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL
);
CREATE INDEX session_user ON auth_sessions(user_id);
CREATE INDEX session_expiry ON auth_sessions(expires_at);
CREATE TABLE login_challenges (token_hash TEXT PRIMARY KEY, expires_at INTEGER NOT NULL);
CREATE TABLE login_attempts (
 id INTEGER PRIMARY KEY AUTOINCREMENT, ip TEXT NOT NULL, username_key TEXT NOT NULL, occurred_at INTEGER NOT NULL
);
CREATE INDEX login_attempt_time ON login_attempts(occurred_at);
CREATE INDEX login_attempt_pair ON login_attempts(username_key,ip,occurred_at);
CREATE TABLE security_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT REFERENCES users(id), action TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
INSERT INTO schema_migrations VALUES(1,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
INSERT INTO schema_migrations VALUES(2,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
PRAGMA user_version=2;
"""
MIGRATION_3 = """
ALTER TABLE categories ADD COLUMN icon TEXT NOT NULL DEFAULT 'tag';
CREATE TABLE recurring_bills (
 id TEXT PRIMARY KEY, ledger_id TEXT NOT NULL REFERENCES ledgers(id),
 external_key TEXT NOT NULL, name TEXT NOT NULL,
 first_due_date TEXT NOT NULL, amount_cents INTEGER NOT NULL CHECK(amount_cents BETWEEN 1 AND 99999999999999),
 account_id TEXT NOT NULL, category_id TEXT NOT NULL,
 active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
 UNIQUE(ledger_id,id), UNIQUE(ledger_id,external_key),
 FOREIGN KEY(ledger_id,account_id) REFERENCES accounts(ledger_id,id),
 FOREIGN KEY(ledger_id,category_id) REFERENCES categories(ledger_id,id)
);
CREATE TABLE recurring_entries (
 ledger_id TEXT NOT NULL, bill_id TEXT NOT NULL, month TEXT NOT NULL, due_date TEXT NOT NULL,
 transaction_id TEXT NOT NULL UNIQUE,
 PRIMARY KEY(bill_id,month),
 FOREIGN KEY(ledger_id,bill_id) REFERENCES recurring_bills(ledger_id,id),
 FOREIGN KEY(ledger_id,transaction_id) REFERENCES transactions(ledger_id,id)
);
INSERT INTO schema_migrations VALUES(3,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
PRAGMA user_version=3;
"""
MIGRATION_4 = """
ALTER TABLE recurring_bills ADD COLUMN interval_unit TEXT NOT NULL DEFAULT 'month'
 CHECK(interval_unit IN ('day','week','month','year'));
ALTER TABLE recurring_bills ADD COLUMN interval_count INTEGER NOT NULL DEFAULT 1
 CHECK(typeof(interval_count)='integer' AND interval_count BETWEEN 1 AND 999);
CREATE TABLE recurring_entries_v4 (
 ledger_id TEXT NOT NULL, bill_id TEXT NOT NULL, due_date TEXT NOT NULL,
 transaction_id TEXT NOT NULL UNIQUE,
 PRIMARY KEY(ledger_id,bill_id,due_date),
 FOREIGN KEY(ledger_id,bill_id) REFERENCES recurring_bills(ledger_id,id),
 FOREIGN KEY(ledger_id,transaction_id) REFERENCES transactions(ledger_id,id)
);
INSERT INTO recurring_entries_v4(ledger_id,bill_id,due_date,transaction_id)
 SELECT ledger_id,bill_id,due_date,transaction_id FROM recurring_entries;
DROP TABLE recurring_entries;
ALTER TABLE recurring_entries_v4 RENAME TO recurring_entries;
CREATE INDEX recurring_entries_month ON recurring_entries(ledger_id,due_date);
INSERT INTO schema_migrations VALUES(4,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
PRAGMA user_version=4;
"""
MIGRATION_5 = """
CREATE TABLE read_tokens (
 id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
 user_id TEXT NOT NULL REFERENCES users(id),
 credential_version INTEGER NOT NULL, expires_at INTEGER NOT NULL,
 revoked_at INTEGER
);
CREATE INDEX read_token_user ON read_tokens(user_id);
CREATE TABLE read_token_ledgers (
 token_id TEXT NOT NULL REFERENCES read_tokens(id) ON DELETE CASCADE,
 ledger_id TEXT NOT NULL REFERENCES ledgers(id) ON DELETE CASCADE,
 PRIMARY KEY(token_id,ledger_id)
);
INSERT INTO schema_migrations VALUES(5,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
PRAGMA user_version=5;
"""
MIGRATION_6 = """
CREATE TABLE shared_accounts (
 id TEXT PRIMARY KEY,
 origin_ledger_id TEXT NOT NULL REFERENCES ledgers(id),
 export_key TEXT NOT NULL,
 name TEXT NOT NULL,
 type TEXT NOT NULL CHECK(type IN ('cash','bank','credit','other')),
 opening_cents INTEGER NOT NULL CHECK(abs(opening_cents)<=99999999999999),
 merged_into_id TEXT REFERENCES shared_accounts(id),
 CHECK(merged_into_id IS NULL OR merged_into_id<>id)
);
CREATE INDEX shared_account_origin ON shared_accounts(origin_ledger_id);
CREATE INDEX shared_account_export ON shared_accounts(export_key);
CREATE INDEX shared_account_merge ON shared_accounts(merged_into_id);
CREATE TABLE account_links (
 account_id TEXT PRIMARY KEY REFERENCES accounts(id),
 shared_account_id TEXT NOT NULL REFERENCES shared_accounts(id)
);
CREATE INDEX account_link_shared ON account_links(shared_account_id);
INSERT INTO shared_accounts(id,origin_ledger_id,export_key,name,type,opening_cents)
 SELECT id,ledger_id,lower(hex(randomblob(16))),name,type,opening_cents FROM accounts;
INSERT INTO account_links(account_id,shared_account_id) SELECT id,id FROM accounts;
INSERT INTO schema_migrations VALUES(6,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
PRAGMA user_version=6;
"""
MIGRATION_7 = """
ALTER TABLE shared_accounts ADD COLUMN archived_at TEXT;
INSERT INTO schema_migrations VALUES(7,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
PRAGMA user_version=7;
"""
MIGRATION_8 = """
CREATE TABLE asset_categories (
 owner_id TEXT NOT NULL REFERENCES users(id), id TEXT NOT NULL,
 name TEXT NOT NULL COLLATE NOCASE, icon TEXT NOT NULL,
 PRIMARY KEY(owner_id,id), UNIQUE(owner_id,name)
);
CREATE TABLE physical_assets (
 owner_id TEXT NOT NULL REFERENCES users(id), id TEXT NOT NULL, category_id TEXT NOT NULL,
 name TEXT NOT NULL, location TEXT NOT NULL, emoji TEXT NOT NULL,
 unit_cents INTEGER NOT NULL CHECK(unit_cents BETWEEN 0 AND 99999999999999),
 quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 1000000),
 purchase_date TEXT NOT NULL, tags TEXT NOT NULL, note TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('holding','archived','disposed')),
 status_date TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 revision INTEGER NOT NULL CHECK(revision>=1),
 PRIMARY KEY(owner_id,id),
 FOREIGN KEY(owner_id,category_id) REFERENCES asset_categories(owner_id,id),
 CHECK(unit_cents * quantity <= 99999999999999),
 CHECK((status='holding' AND status_date IS NULL) OR
       (status<>'holding' AND status_date IS NOT NULL AND status_date>=purchase_date))
);
CREATE INDEX physical_asset_category ON physical_assets(owner_id,category_id);
CREATE TABLE asset_valuations (
 owner_id TEXT NOT NULL, asset_id TEXT NOT NULL, id TEXT NOT NULL,
 date TEXT NOT NULL, amount_cents INTEGER NOT NULL CHECK(amount_cents BETWEEN 0 AND 99999999999999),
 note TEXT NOT NULL, created_at TEXT NOT NULL,
 PRIMARY KEY(owner_id,asset_id,id),
 FOREIGN KEY(owner_id,asset_id) REFERENCES physical_assets(owner_id,id)
);
CREATE INDEX asset_valuation_date ON asset_valuations(owner_id,asset_id,date DESC,created_at DESC,id DESC);
CREATE TABLE asset_audit_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id TEXT NOT NULL REFERENCES users(id),
 entity_type TEXT NOT NULL CHECK(entity_type IN ('item','category')),
 entity_id TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX asset_audit_entity ON asset_audit_events(owner_id,entity_type,entity_id,id);
INSERT INTO schema_migrations VALUES(8,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
PRAGMA user_version=8;
"""
MIGRATION_9 = """
CREATE TABLE agent_configs (
 user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
 base_url TEXT NOT NULL DEFAULT '',
 api_format TEXT NOT NULL CHECK(api_format IN ('auto','openai','anthropic')) DEFAULT 'auto',
 model TEXT NOT NULL DEFAULT '',
 key_nonce BLOB,
 key_ciphertext BLOB,
 key_hint TEXT NOT NULL DEFAULT '',
 use_proxy INTEGER NOT NULL DEFAULT 0 CHECK(use_proxy IN (0,1)),
 write_mode TEXT NOT NULL CHECK(write_mode IN ('smart','confirm_all','auto_all')) DEFAULT 'smart',
 updated_at TEXT NOT NULL
);
CREATE TABLE agent_sessions (
 user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
 summary TEXT NOT NULL DEFAULT '',
 summary_tokens INTEGER NOT NULL DEFAULT 0,
 last_prompt_tokens INTEGER NOT NULL DEFAULT 0,
 compaction_count INTEGER NOT NULL DEFAULT 0,
 updated_at TEXT NOT NULL
);
CREATE TABLE agent_messages (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 role TEXT NOT NULL CHECK(role IN ('user','assistant','tool','system_notice')),
 content TEXT NOT NULL DEFAULT '',
 tool_calls_json TEXT,
 tool_call_id TEXT,
 tool_name TEXT,
 cards_json TEXT,
 token_estimate INTEGER NOT NULL DEFAULT 0,
 compacted INTEGER NOT NULL DEFAULT 0 CHECK(compacted IN (0,1)),
 created_at TEXT NOT NULL
);
CREATE INDEX agent_message_user ON agent_messages(user_id,compacted,id);
CREATE TABLE agent_pending_actions (
 id TEXT PRIMARY KEY,
 user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 message_id INTEGER REFERENCES agent_messages(id) ON DELETE SET NULL,
 action_type TEXT NOT NULL,
 payload_json TEXT NOT NULL,
 summary_json TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','executed','cancelled','expired')) DEFAULT 'pending',
 result_json TEXT,
 created_at TEXT NOT NULL,
 resolved_at TEXT
);
CREATE INDEX agent_pending_user ON agent_pending_actions(user_id,status,created_at);
CREATE TABLE agent_memories (
 id TEXT PRIMARY KEY,
 user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 category TEXT NOT NULL CHECK(category IN ('habit','mapping','budget','note')) DEFAULT 'habit',
 content TEXT NOT NULL,
 created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL
);
CREATE INDEX agent_memory_user ON agent_memories(user_id,updated_at);
CREATE TABLE agent_custom_skills (
 id TEXT PRIMARY KEY,
 user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 name TEXT NOT NULL COLLATE NOCASE,
 description TEXT NOT NULL,
 instructions TEXT NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
 updated_at TEXT NOT NULL,
 UNIQUE(user_id,name)
);
INSERT INTO schema_migrations VALUES(9,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
PRAGMA user_version=9;
"""
MIGRATION_10 = """
ALTER TABLE agent_configs ADD COLUMN context_limit INTEGER NOT NULL DEFAULT 200000
 CHECK(typeof(context_limit)='integer' AND context_limit BETWEEN 16000 AND 1000000);
INSERT INTO schema_migrations VALUES(10,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
PRAGMA user_version=10;
"""
MIGRATION_11 = """
CREATE TABLE shortcut_tokens (
 id TEXT PRIMARY KEY,
 token_hash TEXT NOT NULL UNIQUE,
 user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 credential_version INTEGER NOT NULL,
 name TEXT NOT NULL,
 default_ledger_id TEXT REFERENCES ledgers(id) ON DELETE SET NULL,
 created_at TEXT NOT NULL,
 last_used_at TEXT,
 revoked_at INTEGER
);
CREATE INDEX shortcut_token_user ON shortcut_tokens(user_id,revoked_at,created_at);
CREATE TABLE shortcut_runs (
 id TEXT PRIMARY KEY,
 token_id TEXT NOT NULL REFERENCES shortcut_tokens(id) ON DELETE CASCADE,
 user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 image_sha256 TEXT NOT NULL,
 status TEXT NOT NULL,
 response_json TEXT NOT NULL,
 transaction_id TEXT,
 ledger_id TEXT,
 created_at INTEGER NOT NULL
);
CREATE INDEX shortcut_run_dedupe ON shortcut_runs(user_id,image_sha256,created_at);
CREATE INDEX shortcut_run_rate ON shortcut_runs(token_id,created_at);
INSERT INTO schema_migrations VALUES(11,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
PRAGMA user_version=11;
"""
MIGRATION_12 = """
CREATE TABLE transaction_times (
 transaction_id TEXT PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
 occurred_time TEXT NOT NULL
  CHECK(length(occurred_time)=5 AND substr(occurred_time,3,1)=':')
);
INSERT INTO schema_migrations VALUES(12,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
PRAGMA user_version=12;
"""
MIGRATION_13 = """
ALTER TABLE agent_configs ADD COLUMN reasoning_effort TEXT NOT NULL DEFAULT ''
 CHECK(reasoning_effort IN ('','none','low','medium','high'));
INSERT INTO schema_migrations VALUES(13,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
PRAGMA user_version=13;
"""
MIGRATIONS = (SCHEMA_V1, MIGRATION_2, MIGRATION_3, MIGRATION_4, MIGRATION_5, MIGRATION_6, MIGRATION_7, MIGRATION_8, MIGRATION_9, MIGRATION_10, MIGRATION_11, MIGRATION_12, MIGRATION_13)
SCHEMA = "".join(MIGRATIONS)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect(path: str) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=10000")
    return connection


def backup(path: str, destination: str) -> str:
    src = Path(path).resolve()
    dst = Path(destination).resolve()
    if not src.is_file() or src == dst:
        raise ValueError("源数据库必须存在，备份路径须与源不同")
    dst.parent.mkdir(parents=True, exist_ok=True)
    # O_EXCL 避免意外覆盖；备份文件默认仅拥有者可读写。
    import os
    fd = os.open(dst, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(dst)) as target:
                source.backup(target)
                if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("备份完整性验证失败")
    except Exception:
        dst.unlink(missing_ok=True)
        raise
    return str(dst)


def initialize(path: str):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = connect(path)
    target.chmod(0o600)
    try:
        with connection:
            # 在备份前锁定写入，保证并发启动只迁移一次，备份覆盖迁移前的全部提交。
            connection.execute("BEGIN IMMEDIATE")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError("数据库模式比程序新，拒绝降级打开")
            if version < SCHEMA_VERSION:
                if target.stat().st_size:
                    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                    backup(path, str(target.parent / f"pre-migrate-{stamp}-{uuid4().hex[:8]}.sqlite3"))
                statement = ""
                # 逐条执行，以免 executescript 隐式提交并提前释放写锁。
                for line in "".join(MIGRATIONS[version:]).splitlines(keepends=True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        connection.execute(statement)
                        statement = ""
                if statement.strip():
                    raise RuntimeError("数据库迁移包含未完成的 SQL 语句")
        connection.execute("PRAGMA journal_mode=WAL")
    finally:
        connection.close()


@contextmanager
def transaction(path: str, *, rollback: bool = False):
    connection = connect(path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.rollback() if rollback else connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


@contextmanager
def reading(path: str):
    connection = connect(path)
    try:
        connection.execute("BEGIN")
        yield connection
    finally:
        connection.rollback()
        connection.close()
