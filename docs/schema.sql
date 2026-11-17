-- 由 finance_manager/db.py SCHEMA 生成；修改模式请修改版本化迁移源。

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
