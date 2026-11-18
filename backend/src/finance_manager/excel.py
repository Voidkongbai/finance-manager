"""受限的 XLSX 数据交换格式，使用外部键与可携带的账户身份。"""
from io import BytesIO
import re
import zipfile

from openpyxl import Workbook, load_workbook
from pydantic import ValidationError

from .models import AccountIn, CategoryIn, DomainError, TransactionIn, VoidIn, display, safe_text
from . import accounts, service

MAX_BYTES = 5 * 1024 * 1024
MAX_UNCOMPRESSED = 40 * 1024 * 1024
MAX_ROWS = 10_000
HEADERS = {
    "账本": ["format_version", "currency"],
    "资金账户": ["external_key", "name", "type", "opening_balance"],
    "分类": ["external_key", "name", "kind", "icon"],
    "流水": ["external_key", "kind", "date", "amount", "source_account", "destination_account", "category", "refund_of", "memo", "status", "void_reason"],
}


class ExcelError(DomainError):
    def __init__(self, issues, status=422):
        self.issues = issues
        super().__init__("Excel 导入失败，未写入任何数据", status)


def issue(sheet, row, message):
    return {"sheet": sheet, "row": row, "message": message}


def write_workbook(data, *, account_columns=()):
    wb = Workbook()
    wb.remove(wb.active)
    for name, headers in HEADERS.items():
        if name == "资金账户":
            headers = [*headers, *account_columns]
        sheet = wb.create_sheet(name)
        sheet.freeze_panes = "A2"
        sheet.append(headers)
        for row in data.get(name, []):
            sheet.append(row)
        for row in sheet:
            for cell in row:
                if isinstance(cell.value, str):
                    # 强制为文字单元格，避免 Excel 将文本解释为公式。
                    cell.data_type = "s"
                    cell.number_format = "@"
                    cell.quotePrefix = True
        sheet.auto_filter.ref = sheet.dimensions
        for column in sheet.columns:
            sheet.column_dimensions[column[0].column_letter].width = 24
    output = BytesIO()
    wb.save(output)
    return output.getvalue()


def template(currency="CNY", example=False):
    data = {"账本": [["1", currency]]}
    if example:
        data.update({
            "资金账户": [["bank", "示例银行卡", "bank", "1000.00"], ["card", "示例信用卡", "credit", "-200.00"]],
            "分类": [["salary", "工资", "income", "salary"], ["food", "餐饮", "expense", "food"]],
            "流水": [
                ["salary-1", "income", "2026-01-01", "500.00", "", "bank", "salary", "", "合成示例收入", "active", ""],
                ["food-1", "expense", "2026-01-02", "50.00", "card", "", "food", "", "合成示例支出", "active", ""],
                ["repay-1", "repayment", "2026-01-03", "100.00", "bank", "card", "", "", "合成示例还款", "active", ""],
                ["refund-1", "refund", "2026-01-04", "10.00", "", "bank", "food", "food-1", "合成示例退款", "active", ""],
            ],
        })
    return write_workbook(data)


def export_workbook(c, ledger_id):
    book = service.ledger(c, ledger_id)
    aliases = list(accounts.export_aliases(c, ledger_id))
    categories = [dict(r) for r in c.execute("SELECT * FROM categories WHERE ledger_id=? ORDER BY external_key", (ledger_id,))]
    transactions = [dict(r) for r in c.execute("SELECT * FROM transactions WHERE ledger_id=? ORDER BY date,external_key", (ledger_id,))]
    if len(aliases) + len(categories) + len(transactions) > MAX_ROWS:
        raise DomainError("导出超过 10000 条总记录限制，请分账本或使用数据库备份", 413)
    account_keys = {a["id"]: a["external_key"] for a in aliases}
    category_keys = {a["id"]: a["external_key"] for a in categories}
    tx_keys = {a["id"]: a["external_key"] for a in transactions}
    has_archived = any(a["archived_at"] for a in aliases)
    account_rows = []
    for a in aliases:
        row = [a["external_key"], a["name"], a["type"], display(a["opening_cents"]), a["export_key"]]
        if has_archived:
            row.append("archived" if a["archived_at"] else "active")
        account_rows.append(row)
    content = write_workbook({
        "账本": [["3" if has_archived else "2", book["currency"]]],
        "资金账户": account_rows,
        "分类": [[a["external_key"], a["name"], a["kind"], a["icon"]] for a in categories],
        "流水": [[a["external_key"], a["kind"], a["date"], display(a["amount_cents"]),
                   account_keys.get(a["source_account_id"], ""), account_keys.get(a["destination_account_id"], ""),
                   category_keys.get(a["category_id"], ""), tx_keys.get(a["refund_of_id"], ""), a["memo"], a["status"], a["void_reason"]] for a in transactions],
    }, account_columns=("shared_account_key", "account_status") if has_archived else ("shared_account_key",))
    with zipfile.ZipFile(BytesIO(content)) as archive:
        expanded = sum(entry.file_size for entry in archive.infolist())
    if len(content) > MAX_BYTES or expanded > MAX_UNCOMPRESSED:
        raise DomainError("导出超过可往返的 Excel 大小限制，请使用数据库备份", 413)
    return content


def parse_workbook(content):
    if len(content) > MAX_BYTES:
        raise DomainError("文件超过 5 MiB 限制", 413)
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > 2000 or sum(e.file_size for e in entries) > MAX_UNCOMPRESSED:
                raise DomainError("XLSX 解压大小或文件数量超过限制", 413)
            if any("vbaproject" in e.filename.lower() or "externallinks/" in e.filename.lower() for e in entries):
                raise DomainError("不支持宏或外部链接")
        wb = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
    except DomainError:
        raise
    except Exception as exc:
        raise DomainError("不是有效的 XLSX 文件") from exc
    issues, parsed, count = [], {}, 0
    account_version = "1"
    try:
        if set(wb.sheetnames) != set(HEADERS):
            raise ExcelError([issue("工作簿", 1, "工作表必须恰为：账本、资金账户、分类、流水")])
        for name, headers in HEADERS.items():
            rows = wb[name].iter_rows()
            first = next(rows, ())
            actual = [cell.value for cell in first]
            if name == "分类" and actual == headers[:-1]:
                headers = headers[:-1]
            if name == "资金账户":
                if actual == [*headers, "shared_account_key"]:
                    account_version, headers = "2", actual
                elif actual == [*headers, "shared_account_key", "account_status"]:
                    account_version, headers = "3", actual
            if actual != headers:
                issues.append(issue(name, 1, "列名或列顺序错误，请使用模板"))
                continue
            parsed[name] = []
            for row_number, cells in enumerate(rows, 2):
                count += 1
                if count > MAX_ROWS + 1:
                    raise DomainError("Excel 总数据行超过 10000（另允许一行账本元信息）", 413)
                values = [cell.value for cell in cells]
                if all(v is None for v in values):
                    continue
                if len(values) != len(headers):
                    issues.append(issue(name, row_number, "列数错误"))
                    continue
                invalid = False
                for col, cell in zip(headers, cells):
                    if cell.data_type == "f" or cell.data_type == "e":
                        issues.append(issue(name, row_number, f"{col} 不允许公式或错误单元格"))
                        invalid = True
                    elif cell.value is not None and not isinstance(cell.value, str):
                        issues.append(issue(name, row_number, f"{col} 必须为文本（金额和日期也请设为文本）"))
                        invalid = True
                    elif isinstance(cell.value, str):
                        if len(cell.value) > 2000:
                            issues.append(issue(name, row_number, f"{col} 超过长度限制"))
                            invalid = True
                        elif col not in {"amount", "opening_balance"}:
                            try:
                                safe_text(cell.value)
                            except ValueError as exc:
                                issues.append(issue(name, row_number, f"{col}: {exc}"))
                                invalid = True
                if not invalid:
                    parsed[name].append((row_number, dict(zip(headers, [v or "" for v in values]))))
    except (DomainError, ExcelError):
        raise
    except Exception as exc:
        raise DomainError("XLSX 内容损坏或格式无法读取") from exc
    finally:
        wb.close()
    if issues:
        raise ExcelError(issues[:100])
    if len(parsed["账本"]) != 1 or parsed["账本"][0][1]["format_version"] not in {"1", "2", "3"}:
        raise ExcelError([issue("账本", 2, "必须包含一条 format_version 为 1、2 或 3 的账本元信息")])
    if account_version != parsed["账本"][0][1]["format_version"]:
        raise ExcelError([issue("资金账户", 1, "账户列与账本声明的格式版本不一致")])
    return parsed


def import_workbook(c, ledger_id, parsed, source_sha256=None):
    book = service.ledger(c, ledger_id)
    if parsed["账本"][0][1]["currency"] != book["currency"]:
        raise ExcelError([issue("账本", 2, "文件币种与目标账本不同")])
    counts = {key: {"inserted": 0, "skipped": 0} for key in ("accounts", "categories", "transactions")}
    existing_shared_ids = {row["shared_account_id"] for row in accounts.export_aliases(c, ledger_id)}
    imported_archive_ids = set()
    sheet, row_number = "账本", 2
    try:
        sheet = "资金账户"
        for row_number, values in parsed[sheet]:
            values = dict(values)
            export_key = values.pop("shared_account_key", None)
            archive_status = values.pop("account_status", None)
            if export_key is not None and not re.fullmatch(r"[0-9a-f]{32}", export_key):
                raise ValueError("shared_account_key 必须是 32 位小写十六进制字符")
            if archive_status not in {None, "active", "archived"}:
                raise ValueError("account_status 必须为 active 或 archived")
            account, created = service.create_account(
                c, ledger_id, AccountIn.model_validate(values), export_key=export_key, archive_status=archive_status,
            )
            if created and archive_status == "archived" and account["shared_account_id"] not in existing_shared_ids:
                imported_archive_ids.add(account["id"])
            counts["accounts"]["inserted" if created else "skipped"] += 1
        sheet = "分类"
        for row_number, values in parsed[sheet]:
            if not values.get("icon"):
                values = {key: value for key, value in values.items() if key != "icon"}
            _, created = service.create_category(c, ledger_id, CategoryIn.model_validate(values))
            counts["categories"]["inserted" if created else "skipped"] += 1
        account_keys = {row["external_key"]: row["id"] for row in accounts.export_aliases(c, ledger_id)}
        categories = {r["external_key"]: r["id"] for r in c.execute("SELECT * FROM categories WHERE ledger_id=?", (ledger_id,))}
        txs = {r["external_key"]: r["id"] for r in c.execute("SELECT * FROM transactions WHERE ledger_id=?", (ledger_id,))}
        sheet = "流水"
        # 原支出可在任意行，退款统一在第二遍处理。
        ordered = sorted(parsed[sheet], key=lambda item: item[1]["kind"] == "refund")
        for row_number, values in ordered:
            values = dict(values)
            status, reason = values.pop("status"), values.pop("void_reason")
            if status not in {"active", "void"}:
                raise ValueError("status 必须为 active 或 void")
            if status == "void":
                VoidIn(reason=reason)
            elif reason:
                raise ValueError("有效流水不可有作废原因")
            for field, mapping, new_field in [
                ("source_account", account_keys, "source_account_id"),
                ("destination_account", account_keys, "destination_account_id"),
                ("category", categories, "category_id"), ("refund_of", txs, "refund_of_id"),
            ]:
                key = values.pop(field)
                if key and key not in mapping:
                    raise ValueError(f"{field} 外部键 {key!r} 不存在于当前账本或本批导入")
                values[new_field] = mapping.get(key)
            created_row, created = service.create_transaction(
                c, ledger_id, TransactionIn.model_validate(values), imported_status=status, void_reason=reason,
                exact_state=True, imported_archive_ids=imported_archive_ids,
            )
            txs[values["external_key"]] = created_row["id"]
            counts["transactions"]["inserted" if created else "skipped"] += 1
        service.audit(c, ledger_id, ledger_id, "excel.import", {
            "counts": counts, "source_sha256": source_sha256, "format_version": parsed["账本"][0][1]["format_version"],
            "source_rows": {sheet_name: [{"row": number, "external_key": values["external_key"]}
                                       for number, values in parsed[sheet_name]]
                            for sheet_name in ("资金账户", "分类", "流水")},
        })
    except (DomainError, ValueError, ValidationError) as exc:
        if isinstance(exc, ValidationError):
            message = "; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors())
        else:
            message = str(exc)
        raise ExcelError([issue(sheet, row_number, message)], getattr(exc, "status", 422)) from exc
    return counts
