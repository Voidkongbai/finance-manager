-- v7 模式参考。既有库请用管理命令 init 迁移。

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

ALTER TABLE shared_accounts ADD COLUMN archived_at TEXT;
INSERT INTO schema_migrations VALUES(7,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
PRAGMA user_version=7;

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
