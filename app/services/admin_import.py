"""Validate controlled CSV/XLSX templates before opening the write transaction."""
import asyncio
import csv
import hashlib
import io
from datetime import datetime
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError

from pydantic import ValidationError

from app.core import Fault, settings, uid
from app.entities import Employee, ImportBatch
from app.repositories.admin import OrganizationRepo
from app.repositories.common import audit, recall, remember
from app.schemas.admin import EmployeeCreate
from app.services.admin_common import AdminContext, check

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 5000
REQUIRED_COLUMNS = {"emp_id", "name", "dept_code", "job_rank"}
ALLOWED_COLUMNS = REQUIRED_COLUMNS | {"ent_date", "status"}


def csv_rows(data):
    if b"\0" in data or data.startswith(b"PK\x03\x04"):
        raise Fault(415, "UNSUPPORTED_FILE", "请选择 UTF-8 CSV 文件")
    try:
        reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
        line = 1
        for row in reader:
            yield line, row
            line = reader.line_num + 1
    except (UnicodeDecodeError, csv.Error):
        raise Fault(415, "UNSUPPORTED_FILE", "无法解析 CSV，请确认编码为 UTF-8") from None


def excel_rows(data):
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException
    try:
        check(data.startswith(b"PK\x03\x04"), "UNSUPPORTED_FILE", "文件内容不是 XLSX", 415)
        with ZipFile(io.BytesIO(data)) as package:
            entries = package.infolist()
            check(len(entries) <= 2000 and sum(x.file_size for x in entries) <= MAX_BYTES * 5,
                  "FILE_TOO_LARGE", "解压后文件过大", 413)
            for item in entries:
                name = item.filename.lower()
                check(not item.flag_bits & 1 and not name.endswith(".bin")
                      and not any(x in name for x in ("externallinks/", "embeddings/", "activex/", "../")),
                      "UNSUPPORTED_FILE", "不支持加密、宏、外链或嵌入对象", 415)
                if name.endswith((".rels", ".xml")):
                    content = package.read(item).lower()
                    check(b"<!doctype" not in content and b"<!entity" not in content and
                          b"macroenabled" not in content and not (name.endswith(".rels") and b"external" in content),
                          "UNSUPPORTED_FILE", "模板中包含外部链接或不支持的内容", 415)
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
        try:
            check(len(book.worksheets) == 1, "UNSUPPORTED_FILE", "模板应含单个工作表", 415)
            sheet = book.worksheets[0]
            check((sheet.max_row or 0) <= MAX_ROWS + 1 and (sheet.max_column or 0) <= 100,
                  "FILE_TOO_LARGE", "模板最多允许 5000 行、100 列", 413)
            sheet.reset_dimensions()
            for index, cells in enumerate(sheet.iter_rows(), start=1):
                check(not any(c.data_type in ("f", "e") for c in cells),
                      "UNSUPPORTED_FILE", "不支持含公式或错误值的模板", 415)
                yield index, [c.value for c in cells]
        finally:
            book.close()
    except (BadZipFile, KeyError, ValueError, IndexError, TypeError, OSError, ParseError, InvalidFileException,
            RuntimeError, SyntaxError):
        raise Fault(415, "UNSUPPORTED_FILE", "无法解析 XLSX 文件") from None


def parse_rows(filename, data):
    check(len(data) <= MAX_BYTES, "FILE_TOO_LARGE", "文件大小不能超过 10 MiB", 413)
    ext = Path(filename or "").suffix.lower()
    check(ext in (".xlsx", ".csv"), "UNSUPPORTED_FILE", "仅支持 CSV 和 XLSX", 415)
    reader = csv_rows(data) if ext == ".csv" else excel_rows(data)
    _, header = next(reader, (0, []))
    header = [str(value or "").strip() for value in header]
    check(REQUIRED_COLUMNS <= set(header) <= ALLOWED_COLUMNS and len(header) == len(set(header)),
          "INVALID_TEMPLATE", "缺少必填列或模板含有重复、未知列")
    records = []
    for line, values in reader:
        check(line <= MAX_ROWS + 1 and len(values) <= 100,
              "FILE_TOO_LARGE", "模板最多允许 5000 行、100 列", 413)
        check(len(values) <= len(header), "INVALID_TEMPLATE", f"第 {line} 行列数超过表头")
        row = {}
        for key, value in zip(header, values):
            if isinstance(value, str):
                value = value.strip()
                check(not value.startswith(("=", "+", "-", "@")), "UNSUPPORTED_FILE",
                      f"第 {line} 行包含不受支持的公式前缀", 415)
            if value is None or value == "":
                continue
            if key in ("status", "job_rank") and isinstance(value, str) and value.isascii() and value.isdigit():
                value = int(value) if len(value) <= 3 else value
            if key == "ent_date" and isinstance(value, datetime):
                value = value.date()
            row[key] = value
        if row:
            records.append((line, row))
    check(bool(records), "EMPTY_IMPORT", "文件中没有数据")
    return records


def issue(line, field, code):
    return {"row": line, "field": field, "code": code}


class ImportService(AdminContext):
    def __init__(self, db, user, key=None):
        super().__init__(db, user, key)
        self.repo = OrganizationRepo(db)

    async def import_employees(self, upload):
        check(settings.employee_source == "local", "HR_MANAGED", "员工资料由人事系统同步", 403)
        payload = await upload.read(MAX_BYTES + 1)
        records = await asyncio.to_thread(parse_rows, upload.filename, payload)
        operation = "employee.import"
        fingerprint = {"template": 2, "mode": "create", "file": hashlib.sha256(payload).hexdigest(),
                       "scope": "*" if self.user.global_access else sorted(self.user.allowed_depts)}
        for attempt in range(2):
            cached = await recall(self.db, self.user, operation, self.key, fingerprint)
            if cached is not None:
                return cached
            employees, unchanged, errors = await self._employees(records)
            if await self.repo.try_import_employees(employees):
                created = len(employees)
                break
            await self.db.rollback()
            if attempt:
                raise Fault(409, "IMPORT_CONFLICT", "员工数据已变更，请核对后重试")
        failed = len(records) - created - unchanged
        result = dict(batch_id=uid("B"), total=len(records), created=created, updated=0, unchanged=unchanged,
                      failed=failed, errors=errors[:100], error_count=len(errors))
        status = "FAILED" if failed == len(records) else ("PARTIAL" if errors else "SUCCEEDED")
        self.repo.add(ImportBatch(id=result["batch_id"], actor_id=self.user.subject_id, kind="employee",
                                  file_digest=fingerprint["file"], status=status, total=len(records),
                                  created_count=created, unchanged_count=unchanged, failed_count=failed,
                                  errors=errors))
        audit(self.db, self.user, operation, result["batch_id"], {"created": created, "failed": failed})
        await self.repo.flush()
        await remember(self.db, self.user, operation, self.key, fingerprint, result)
        return result

    async def _employees(self, records):
        ranks = set(await self.repo.job_ranks())
        codes = {x["dept_code"] for _, x in records if isinstance(x.get("dept_code"), str)}
        depts = {d.code: d.id for d in await self.repo.departments(codes=codes, lock=True)
                 if d.status and d.id in self.user.allowed_depts}
        ids = {x["emp_id"] for _, x in records if isinstance(x.get("emp_id"), str)}
        existing, visible = await self.repo.existing(ids, self.user.allowed_depts)
        new, seen, errors, unchanged = [], set(), [], 0
        for line, item in records:
            values = item.copy()
            dept = depts.get(values.pop("dept_code", None))
            if dept is None:
                errors.append(issue(line, "dept_code", "UNKNOWN_DEPT"))
                continue
            try:
                body = EmployeeCreate(dept_id=dept, **values)
            except ValidationError as exc:
                field = exc.errors()[0]["loc"][0]
                errors.append(issue(line, field, "TEXT_ID_REQUIRED" if field == "emp_id" else "INVALID_VALUE"))
                continue
            if body.job_rank not in ranks:
                errors.append(issue(line, "job_rank", "RANK_INVALID"))
                continue
            if body.emp_id in seen:
                errors.append(issue(line, "emp_id", "DUPLICATE_ROW"))
                continue
            seen.add(body.emp_id)
            details = body.model_dump()
            if body.emp_id in existing:
                previous = visible.get(body.emp_id)
                if previous and all(getattr(previous, k) == v for k, v in details.items()):
                    unchanged += 1
                else:
                    errors.append(issue(line, "emp_id", "EMPLOYEE_EXISTS"))
                continue
            new.append(Employee(**details))
        return new, unchanged, errors
