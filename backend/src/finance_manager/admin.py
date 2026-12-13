"""离线维护命令。恢复必须先停止所有应用连接。"""
import argparse
import json
import getpass
import sys
import os
from pathlib import Path
from contextlib import closing
import sqlite3
from datetime import datetime, timezone
from uuid import uuid4

from . import account_migration, db, read_access, security


def validate(path):
    source = Path(path).resolve()
    if not source.is_file():
        raise ValueError("备份文件不存在")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as c:
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("SQLite 完整性校验失败")
        if c.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("外键校验失败")
        if c.execute("PRAGMA user_version").fetchone()[0] != db.SCHEMA_VERSION:
            raise ValueError("备份模式版本与当前程序不一致，请使用配套版本")
        for table in ("ledgers", "accounts", "categories", "transactions", "audit_events", "users", "auth_sessions", "login_challenges", "login_attempts", "security_events", "schema_migrations", "recurring_bills", "recurring_entries", "read_tokens", "read_token_ledgers", "shared_accounts", "account_links", "asset_categories", "physical_assets", "asset_valuations", "asset_audit_events", "agent_configs", "agent_sessions", "agent_messages", "agent_pending_actions", "agent_memories", "agent_custom_skills"):
            c.execute(f"SELECT 1 FROM {table} LIMIT 1")


def restore(path, source):
    target = Path(path).resolve()
    source = Path(source).resolve()
    if source == target:
        raise ValueError("备份源不可与恢复目标相同")
    validate(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    safety = None
    if target.exists():
        safety = db.backup(str(target), str(target.parent / f"pre-restore-{stamp}.sqlite3"))
    staged = target.parent / f"restore-{stamp}.sqlite3"
    try:
        db.backup(str(source), str(staged))
        validate(staged)
        # 恢复不复活备份时仍有效、后来可能已经撤销的会话。
        with closing(sqlite3.connect(staged)) as c:
            c.execute('PRAGMA foreign_keys=ON')
            c.execute('DELETE FROM read_tokens')
            c.execute('DELETE FROM auth_sessions')
            c.execute('DELETE FROM login_challenges')
            c.execute("UPDATE agent_configs SET key_nonce=NULL, key_ciphertext=NULL, key_hint=''")
            c.execute("INSERT INTO security_events(user_id,action,created_at) VALUES(NULL,'restore.revoke_all',?)", (db.now(),))
            c.commit()
            c.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        validate(staged)
        # 用户确认停机后才可清除旧数据库的 WAL/SHM。
        for suffix in ("-wal", "-shm"):
            Path(str(target) + suffix).unlink(missing_ok=True)
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)
    return safety


def main():
    parser = argparse.ArgumentParser(description="财务库维护：备份可在线，恢复必须离线")
    parser.add_argument("--database", default=os.environ.get("DATABASE_PATH", "data/finance.sqlite3"))
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("init", help="初始化/迁移；旧库变更前自动备份")
    command = commands.add_parser("backup", help="SQLite 一致性备份（包含 WAL 中已提交数据）")
    command.add_argument("destination")
    command = commands.add_parser("restore", help="恢复匹配模式版本备份，先保存当前数据库")
    command.add_argument("source")
    command.add_argument("--confirm-stopped", action="store_true", required=True, help="确认已停止所有数据库使用者")
    for action in ('user-create', 'user-reset', 'user-disable', 'user-enable'):
        command = commands.add_parser(action, help='离线用户管理；密码仅在交互终端输入')
        command.add_argument('username')
    commands.add_parser('user-list', help='仅显示账号及启用状态，不显示哈希或会话')
    commands.add_parser('unclaimed-ledgers', help='列出迁移后尚无归属的历史账本')
    command = commands.add_parser('claim-ledger', help='将未认领旧账本明确分配给已有有效用户')
    command.add_argument('ledger_id')
    command.add_argument('username')
    command = commands.add_parser('shared-accounts-plan', help='盘点已认领用户的历史资金账户并列出待核实候选组')
    command.add_argument('username')
    command = commands.add_parser('shared-accounts-merge', help='预检或应用明确的共享账户 ID 映射')
    command.add_argument('username')
    command.add_argument('mapping', type=Path, help='JSON 二维数组，每组首项为保留的账户 ID')
    command.add_argument('--dry-run', action='store_true')
    command.add_argument('--backup', help='可选的新备份路径，默认在数据库同目录创建')
    command = commands.add_parser('shared-accounts-archive', help='预检或停用明确指定的共享账户，保留历史流水')
    command.add_argument('username')
    command.add_argument('--account-id', action='append', required=True, help='共享账户 ID，可重复指定多个')
    command.add_argument('--dry-run', action='store_true')
    command.add_argument('--backup', help='可选的新备份路径，默认在数据库同目录创建')
    command = commands.add_parser('read-token-issue', help='签发指定账本的 v1 只读令牌')
    command.add_argument('username')
    command.add_argument('--ledger-id', action='append', required=True)
    command.add_argument('--hours', type=int, default=24)
    command.add_argument('--output', required=True, help='新建仅当前系统用户可读写的令牌文件')
    command = commands.add_parser('read-token-list', help='列出只读令牌元数据')
    command.add_argument('username')
    command = commands.add_parser('read-token-revoke', help='按 ID 吊销只读令牌')
    command.add_argument('token_id')
    args = parser.parse_args()
    try:
        if args.action in {"shared-accounts-plan", "shared-accounts-merge", "shared-accounts-archive"} and not Path(args.database).is_file():
            raise ValueError("数据库不存在，请检查 --database 路径")
        if args.action == "init":
            db.initialize(args.database)
            print(f"数据库初始化成功，模式版本 {db.SCHEMA_VERSION}")
        elif args.action == "backup":
            print("备份已验证：" + db.backup(args.database, args.destination))
        elif args.action == 'shared-accounts-plan':
            with db.reading(args.database) as c:
                print(json.dumps(account_migration.plan(c, args.username), ensure_ascii=False, indent=2))
        elif args.action == 'shared-accounts-merge':
            result = account_migration.merge(
                args.database, args.username, json.loads(args.mapping.read_text(encoding="utf-8")),
                dry_run=args.dry_run, destination=args.backup,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
        elif args.action == 'shared-accounts-archive':
            result = account_migration.archive(
                args.database, args.username, args.account_id, dry_run=args.dry_run, destination=args.backup,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
        elif args.action == 'read-token-issue':
            result = read_access.issue(args.database, args.username, args.ledger_id, args.hours, args.output)
            print(json.dumps(result, ensure_ascii=False))
        elif args.action == 'read-token-list':
            print(json.dumps(read_access.list_tokens(args.database, args.username), ensure_ascii=False))
        elif args.action == 'read-token-revoke':
            read_access.revoke(args.database, args.token_id)
            print('只读令牌已吊销')
        elif args.action == 'user-list':
            with db.reading(args.database) as c:
                for row in c.execute('SELECT username,active FROM users ORDER BY username'):
                    print(row['username'] + (' · 启用' if row['active'] else ' · 禁用'))
        elif args.action == 'unclaimed-ledgers':
            with db.reading(args.database) as c:
                for row in c.execute('SELECT id,name,currency FROM ledgers WHERE owner_user_id IS NULL'):
                    print(f"{row['id']} · {row['name']} · {row['currency']}")
        elif args.action == 'claim-ledger':
            security.claim_ledger(args.database, args.ledger_id, args.username)
            print('历史账本已明确分配')
        elif args.action.startswith('user-'):
            if args.action in ('user-create', 'user-reset'):
                if not sys.stdin.isatty():
                    raise ValueError('创建或重设密码须在交互终端使用隐藏输入，不接受命令参数或管道密码')
                first = getpass.getpass('密码（12–128字符，不回显）：')
                second = getpass.getpass('再次输入密码：')
                if first != second:
                    raise ValueError('两次密码输入不一致')
                function = security.create_user if args.action == 'user-create' else security.reset_password
                function(args.database, args.username, first)
                print('账号已创建' if args.action == 'user-create' else '密码已重设，旧会话全部撤销')
            else:
                security.set_active(args.database, args.username, args.action == 'user-enable')
                print('账号已启用' if args.action == 'user-enable' else '账号已禁用，旧会话全部撤销')
        else:
            safety = restore(args.database, args.source)
            print("恢复完成；恢复前安全备份：" + (safety or "目标原先不存在"))
    except (ValueError, sqlite3.Error, OSError, RuntimeError) as exc:
        parser.exit(1, f"操作失败：{exc}\n")


if __name__ == "__main__":
    main()
