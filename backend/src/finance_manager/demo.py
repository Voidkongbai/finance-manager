"""只操作当前项目固定 .demo 的合成演示工具；金融记录均走正式业务层。"""
import argparse
import json
import os
from pathlib import Path
import secrets
import sqlite3
import tomllib
from uuid import uuid4

from . import db, security, service
from .models import AccountIn, CategoryIn, LedgerIn, TransactionIn

MARKER = 'finance-manager-demo-v2'


def workspace(root):
    root = Path(root).resolve()
    config = root / 'backend' / 'pyproject.toml'
    if not config.is_file(): config = root / 'pyproject.toml'
    if not config.is_file() or tomllib.loads(config.read_text()).get('project', {}).get('name') != 'finance-manager':
        raise ValueError('必须在 finance-manager 项目根目录运行；不会接受数据库路径参数')
    directory = root / '.demo'
    if directory.is_symlink():
        raise ValueError('演示目录不可为符号链接')
    return directory


def private_json(path, data, *, replace=False):
    target = Path(path)
    temp = target.with_name(target.name + '.' + uuid4().hex + '.tmp') if replace else target
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
    if replace:
        os.replace(temp, target)


def mark(path, nonce):
    with db.transaction(str(path)) as c:
        c.execute('CREATE TABLE demo_marker(kind TEXT PRIMARY KEY,nonce TEXT NOT NULL)')
        c.execute('INSERT INTO demo_marker VALUES(?,?)', (MARKER, nonce))


def validate(directory):
    directory = Path(directory)
    for name in ('demo.sqlite3', 'marker.json', 'credentials.json'):
        if (directory / name).is_symlink() or not (directory / name).is_file():
            raise ValueError('不是可验证的演示库，拒绝清空或重建')
    marker = json.loads((directory / 'marker.json').read_text())
    if marker.get('kind') != MARKER:
        raise ValueError('演示标记不匹配，拒绝操作')
    with sqlite3.connect((directory / 'demo.sqlite3').resolve().as_uri()+'?mode=ro', uri=True) as c:
        row = c.execute('SELECT kind,nonce FROM demo_marker').fetchone()
        if row != (MARKER, marker.get('nonce')) or not 2 <= c.execute('PRAGMA user_version').fetchone()[0] <= db.SCHEMA_VERSION:
            raise ValueError('库内外演示标记或模式不匹配，拒绝操作')
    return marker


def populate(path, user_id):
    token = db.audit_actor.set(user_id)
    try:
        with db.transaction(str(path)) as c:
            def create_book(name, openings, operations):
                book = service.create_ledger(c, LedgerIn(name=name), user_id)
                accounts = {}
                for external, label, kind, opening in openings:
                    account, _ = service.create_account(c, book['id'], AccountIn(external_key=external,name=label,type=kind,opening_balance=opening))
                    accounts[external] = account['id']
                categories = {}
                for external,label,kind in [('income','合成演示·收入','income'),('living','合成演示·日常','expense'),('rent','合成演示·房租','expense'),('learning','合成演示·学习','expense')]:
                    category, _ = service.create_category(c,book['id'],CategoryIn(external_key=external,name=label,kind=kind))
                    categories[external] = category['id']
                txs = {}
                for external,kind,date,amount,src,dst,cat,ref,memo,void in operations:
                    values = dict(external_key=external,kind=kind,date=date,amount=amount,
                                  source_account_id=accounts.get(src),destination_account_id=accounts.get(dst),category_id=categories.get(cat),refund_of_id=txs.get(ref),memo='合成演示·'+memo)
                    record, _ = service.create_transaction(c,book['id'],TransactionIn(**values))
                    txs[external]=record['id']
                    if void:
                        service.void_transaction(c,book['id'],record['id'],'合成演示：录入错误，已作废，另记正确金额')
                return {'name': name, 'currency':'CNY', 'balances':service.balances(c,book['id']), 'statistics':service.statistics(c,book['id'])}
            family = create_book('合成演示·家庭日常',[
                ('bank','合成演示·家庭银行卡','bank','10000.00'),('cash','合成演示·现金','cash','500.00'),('card','合成演示·信用卡','credit','-1500.00')],[
                ('salary-jan','income','2026-01-05','20000.00',None,'bank','income',None,'一月工资',False),
                ('food-jan','expense','2026-01-10','600.00','card',None,'living',None,'一月餐饮',False),
                ('rent-jan','expense','2026-01-12','3000.00','bank',None,'rent',None,'一月房租',False),
                ('cash-transfer','transfer','2026-01-15','500.00','bank','cash',None,None,'取现转账',False),
                ('repayment','repayment','2026-01-20','1500.00','bank','card',None,None,'信用卡还款',False),
                ('salary-feb','income','2026-02-05','20000.00',None,'bank','income',None,'二月工资',False),
                ('food-refund','refund','2026-02-08','120.00',None,'bank',None,'food-jan','部分餐饮退款',False),
                ('grocery-feb','expense','2026-02-10','800.00','bank',None,'living',None,'二月购物',False),
                ('salary-mar','income','2026-03-05','20000.00',None,'bank','income',None,'三月工资',False),
                ('food-mar','expense','2026-03-10','450.00','card',None,'living',None,'三月餐饮',False),
                ('mistake-void','expense','2026-03-11','999.00','bank',None,'living',None,'错误金额（随后作废）',True),
                ('corrected','expense','2026-03-11','150.00','bank',None,'living',None,'更正记录，替代mistake-void',False),
            ])
            project = create_book('合成演示·学习项目',[
                ('bank','合成演示·项目银行卡','bank','2000.00'),('cash','合成演示·项目现金','cash','0.00'),('card','合成演示·项目信用卡','credit','0.00')],[
                ('project-income','income','2026-01-08','3000.00',None,'bank','income',None,'项目收入',False),
                ('books','expense','2026-01-10','240.00','card',None,'learning',None,'购书',False),
                ('cash','transfer','2026-01-11','200.00','bank','cash',None,None,'项目取现',False),
                ('card-payment','repayment','2026-01-20','240.00','bank','card',None,None,'项目卡还款',False),
                ('course','expense','2026-02-12','600.00','bank',None,'learning',None,'课程费用',False),
                ('march-income','income','2026-03-05','1500.00',None,'bank','income',None,'三月项目收入',False),
                ('books-refund','refund','2026-03-10','40.00',None,'bank',None,'books','购书部分退款',False),
                ('stationery','expense','2026-03-11','60.00','cash',None,'learning',None,'文具',False),
            ])
            assert family['balances']['net_balance']=='64120.00'
            assert project['balances']['net_balance']=='5640.00'
            return [family, project]
    finally:
        db.audit_actor.reset(token)


def init(root):
    directory=workspace(root)
    if directory.exists() and any(directory.iterdir()):
        raise ValueError('演示目录已有内容，初始化拒绝覆盖；请使用有备份的rebuild命令')
    directory.mkdir(mode=0o700, exist_ok=True); directory.chmod(0o700)
    path=directory/'demo.sqlite3'; db.initialize(str(path))
    password=secrets.token_urlsafe(24); user_id=security.create_user(str(path),'demo',password)
    nonce=uuid4().hex; mark(path,nonce)
    summaries=populate(path,user_id)
    private_json(directory/'credentials.json',{'username':'demo','password':password})
    private_json(directory/'marker.json',{'kind':MARKER,'nonce':nonce})
    private_json(directory/'summary.json',summaries)
    return directory


def clear(root, *, rebuild=False):
    directory=workspace(root); validate(directory)
    path=directory/'demo.sqlite3'; backups=directory/'backups'
    if backups.is_symlink(): raise ValueError('演示备份目录不可为符号链接')
    backups.mkdir(mode=0o700,exist_ok=True); backups.chmod(0o700)
    safety=db.backup(str(path),str(backups/f'before-clear-{uuid4().hex}.sqlite3'))
    credentials=json.loads((directory/'credentials.json').read_text())
    credentials['password']=secrets.token_urlsafe(24)
    staged=directory/f'new-{uuid4().hex}.sqlite3'
    db.initialize(str(staged)); user_id=security.create_user(str(staged),credentials['username'],credentials['password'])
    nonce=uuid4().hex; mark(staged,nonce)
    summaries=populate(staged,user_id) if rebuild else []
    for suffix in ('-wal','-shm'):
        Path(str(path)+suffix).unlink(missing_ok=True)
    os.replace(staged,path)
    private_json(directory/'credentials.json',credentials,replace=True)
    private_json(directory/'marker.json',{'kind':MARKER,'nonce':nonce},replace=True)
    private_json(directory/'summary.json',summaries,replace=True)
    return safety


def main():
    parser=argparse.ArgumentParser(description='仅操作项目固定.demo的合成演示；清空/重建前必须停演示服务')
    parser.add_argument('action',choices=['init','clear','rebuild'])
    parser.add_argument('--confirm-stopped',action='store_true')
    args=parser.parse_args()
    try:
        if args.action=='init':
            directory=init(Path.cwd())
            print(f'演示库已生成：{directory}/demo.sqlite3；账号demo；秘密仅在{directory}/credentials.json')
            print('合成家庭日常净额64120.00 CNY；学习项目净额5640.00 CNY')
        else:
            if not args.confirm_stopped: raise ValueError('先停止演示服务，再明确加--confirm-stopped')
            safety=clear(Path.cwd(),rebuild=args.action=='rebuild')
            print(f'演示库已{"重建" if args.action=="rebuild" else "清空"}，账号保留、随机密码已轮换至私密文件，旧会话无效；一致性备份：{safety}')
    except (ValueError,OSError,sqlite3.Error) as exc:
        parser.exit(1,f'操作拒绝或失败：{exc}\n')


if __name__=='__main__':
    main()
