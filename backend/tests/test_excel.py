from io import BytesIO
import zipfile

from openpyxl import load_workbook
import pytest

from finance_manager import excel
from conftest import post, tx


def upload(client, root, content, dry_run=True):
    return client.post(root + f'/excel/import?dry_run={str(dry_run).lower()}', files={'file': ('ledger.xlsx', content, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')})


def modify(content, callback):
    wb = load_workbook(BytesIO(content))
    callback(wb)
    result = BytesIO()
    wb.save(result)
    wb.close()
    return result.getvalue()


def test_example_dry_run_commit_repeat_round_trip(client):
    first = post(client, '/api/ledgers', {'name': '导入示例'})
    root = f"/api/ledgers/{first['id']}"
    content = client.get(root + '/excel/template?example=true').content
    response = upload(client, root, content)
    assert response.status_code == 200, response.text
    assert response.json()['committed'] is False
    assert response.json()['counts']['transactions']['inserted'] == 4
    assert client.get(root + '/accounts').json() == []
    assert client.get(root + '/audit').json()['total'] == 1
    response = upload(client, root, content, False)
    assert response.status_code == 200, response.text
    assert response.json()['committed'] is True
    repeated = upload(client, root, content, False).json()
    assert repeated['counts']['transactions'] == {'inserted': 0, 'skipped': 4}
    assert repeated['counts']['accounts'] == {'inserted': 0, 'skipped': 2}
    assert client.get(root + '/balances').json()['net_balance'] == '1260.00'
    assert client.get(root + '/statistics').json()['total']['net_expense'] == '40.00'
    exported = client.get(root + '/excel/export').content
    other = post(client, '/api/ledgers', {'name': '往返目标'})
    other_root = f"/api/ledgers/{other['id']}"
    response = upload(client, other_root, exported, False)
    assert response.status_code == 200, response.text
    assert client.get(other_root + '/balances').json()['net_balance'] == '1260.00'
    def metrics(root):
        stats = client.get(root + '/statistics').json()
        return stats['total'], stats['months'], [{k: v for k, v in r.items() if k != 'category_id'} for r in stats['categories']]
    assert metrics(root) == metrics(other_root)
    assert client.get(root + '/excel/export').content  # 数据可持续导出。
    # 空模板也是可导入的零记录批次，不生成模拟余额。
    empty = client.get(other_root + '/excel/template').content
    assert upload(client, other_root, empty, False).json()['counts']['transactions']['inserted'] == 0


def test_void_history_roundtrip_and_references_out_of_order(client, book):
    exp = tx(client, book, amount='50.00').json()['item']
    refund = tx(client, book, key='r1', kind='refund', amount='10.00', refund_of_id=exp['id']).json()['item']
    for row in (refund, exp):
        assert client.post(book['root'] + f"/transactions/{row['id']}/void", json={'reason': '更正'}).status_code == 200
    content = client.get(book['root'] + '/excel/export').content
    # 将退款移动到原支出前，导入仍应正确关联。
    def reverse(wb):
        sheet = wb['流水']
        rows = list(sheet.values)[1:]
        sheet.delete_rows(2, sheet.max_row)
        for row in reversed(rows):
            sheet.append(row)
    content = modify(content, reverse)
    other = post(client, '/api/ledgers', {'name': '含作废历史'})
    root = f"/api/ledgers/{other['id']}"
    result = upload(client, root, content, False)
    assert result.status_code == 200, result.text
    assert client.get(root + '/transactions').json()['total'] == 0
    assert client.get(root + '/transactions?status=all').json()['total'] == 2
    assert client.get(root + '/balances').json()['net_balance'] == '800.00'
    assert upload(client, root, content, False).json()['counts']['transactions']['skipped'] == 2


def test_semantic_error_atomic_rollback_with_sheet_and_row(client):
    root = '/api/ledgers/' + post(client, '/api/ledgers', {'name': '回滚测试'})['id']
    content = modify(excel.template(example=True), lambda wb: setattr(wb['流水']['D4'], 'value', 'bad-money'))
    response = upload(client, root, content, False)
    assert response.status_code == 422, response.text
    assert response.json()['issues'][0]['sheet'] == '流水'
    assert response.json()['issues'][0]['row'] == 4
    assert client.get(root + '/accounts').json() == []
    assert client.get(root + '/categories').json() == []
    assert client.get(root + '/transactions').json()['total'] == 0
    assert client.get(root + '/audit').json()['total'] == 1


def test_duplicate_conflict_rolls_back_prior_new_rows(client):
    root = '/api/ledgers/' + post(client, '/api/ledgers', {'name': '冲突测试'})['id']
    content = excel.template(example=True)
    assert upload(client, root, content, False).status_code == 200
    def conflicting(wb):
        wb['资金账户'].append(['new', '不得被提交', 'cash', '0.00'])
        wb['流水']['D2'] = '501.00'
    response = upload(client, root, modify(content, conflicting), False)
    assert response.status_code == 409, response.text
    assert response.json()['issues'][0]['row'] == 2
    assert len(client.get(root + '/accounts').json()) == 2
    assert client.get(root + '/statistics').json()['total']['income'] == '500.00'


@pytest.mark.parametrize('text', ['=1+1', '+cmd', '@SUM(A1)', '-cmd', '\tcmd', ' =1+1'])
def test_formulas_and_unsafe_cells_rejected(client, book, text):
    content = modify(excel.template(example=True), lambda wb: setattr(wb['资金账户']['B2'], 'value', text))
    response = upload(client, book['root'], content, False)
    assert response.status_code == 422
    assert response.json()['issues'][0]['sheet'] == '资金账户'
    assert response.json()['issues'][0]['row'] == 2


def test_formula_literal_export_defense():
    # 即便未来支持更宽松文本，导出层仍强制字符串，Excel 不可执行公式。
    content = excel.write_workbook({'账本': [['=1+1', '@SUM(A1)']]})
    wb = load_workbook(BytesIO(content), data_only=False)
    assert wb['账本']['A2'].data_type == 's'
    assert wb['账本']['A2'].quotePrefix is True
    wb.close()


@pytest.mark.parametrize('case', ['numeric', 'date', 'sheet', 'header', 'currency', 'status', 'reference', 'active_reason', 'void_reason', 'refund_limit'])
def test_invalid_workbook_errors(client, book, case):
    def change(wb):
        if case == 'numeric': wb['流水']['D2'] = 1.1
        if case == 'date': wb['流水']['C2'] = '2026-02-30'
        if case == 'sheet': wb.create_sheet('未知工作表')
        if case == 'header': wb['流水']['A1'] = '错误列名'
        if case == 'currency': wb['账本']['B2'] = 'USD'
        if case == 'status': wb['流水']['J2'] = 'wrong'
        if case == 'reference': wb['流水']['E3'] = 'missing'
        if case == 'active_reason': wb['流水']['K2'] = '错误原因'
        if case == 'void_reason': wb['流水']['J2'] = 'void'
        if case == 'refund_limit': wb['流水']['D5'] = '50.01'
    # 使用新账本，避免示例账户与 fixture 账户开账余额冲突。
    root = '/api/ledgers/' + post(client, '/api/ledgers', {'name': '错误输入'})['id']
    before = client.get(root + '/accounts').json()
    response = upload(client, root, modify(excel.template(example=True), change), False)
    assert response.status_code in (422, 409), response.text
    assert response.json().get('issues')
    assert client.get(root + '/accounts').json() == before


def test_limits_and_corrupt_files(client, book, monkeypatch):
    assert upload(client, book['root'], b'not a zip').status_code == 422
    assert upload(client, book['root'], b'x' * (excel.MAX_BYTES + 1)).status_code == 413
    assert upload(client, book['root'], b'x' * (excel.MAX_BYTES + 100_000)).status_code == 413
    response = client.post(book['root'] + '/excel/import', files={'file': ('bad.csv', b'a,b')})
    assert response.status_code == 422
    monkeypatch.setattr(excel, 'MAX_ROWS', 2)
    assert upload(client, book['root'], excel.template(example=True)).status_code == 413


def test_external_links_and_expansion_limit(client, book, monkeypatch):
    output = BytesIO()
    with zipfile.ZipFile(output, 'w') as z:
        z.writestr('xl/externalLinks/externalLink1.xml', '<xml/>')
    assert upload(client, book['root'], output.getvalue()).status_code == 422
    monkeypatch.setattr(excel, 'MAX_UNCOMPRESSED', 10)
    assert upload(client, book['root'], excel.template()).status_code == 413


def test_import_source_traceability(client):
    import hashlib
    import json
    root = '/api/ledgers/' + post(client, '/api/ledgers', {'name': '来源校验'})['id']
    content = excel.template(example=True)
    assert upload(client, root, content, False).status_code == 200
    event = next(a for a in client.get(root + '/audit').json()['items'] if a['action'] == 'excel.import')
    detail = json.loads(event['detail'])
    assert detail['source_sha256'] == hashlib.sha256(content).hexdigest()
    assert detail['source_rows']['流水'][0] == {'row': 2, 'external_key': 'salary-1'}


def test_import_active_refund_cannot_reference_void_expense(client):
    root = '/api/ledgers/' + post(client, '/api/ledgers', {'name': '作废依赖限制'})['id']
    def change(wb):
        wb['流水']['J3'] = 'void'
        wb['流水']['K3'] = '作废原始支出'
    response = upload(client, root, modify(excel.template(example=True), change), False)
    assert response.status_code == 422
    assert '已作废支出' in response.json()['issues'][0]['message']
    assert client.get(root + '/accounts').json() == []


def test_export_size_cannot_exceed_import_limit(client, book, monkeypatch):
    monkeypatch.setattr(excel, 'MAX_BYTES', 10)
    assert client.get(book['root'] + '/excel/export').status_code == 413


@pytest.mark.parametrize('icon', ['food', 'coffee'])
def test_category_icon_round_trip_and_legacy_template(client, book, icon):
    category = client.get(book['root'] + '/categories').json()[0]
    response = client.patch(book['root'] + '/categories/' + category['id'] + '/icon', json={'icon': icon})
    assert response.status_code == 200 and response.json()['icon'] == icon
    target = post(client, '/api/ledgers', {'name': '分类图标往返'})
    exported = client.get(book['root'] + '/excel/export').content
    root = '/api/ledgers/' + target['id']
    assert upload(client, root, exported, False).status_code == 200
    assert client.get(root + '/categories').json()[0]['icon'] == icon
    legacy = modify(exported, lambda workbook: workbook['分类'].delete_cols(4))
    assert upload(client, root, legacy, False).status_code == 200
    assert client.get(root + '/categories').json()[0]['icon'] == icon
