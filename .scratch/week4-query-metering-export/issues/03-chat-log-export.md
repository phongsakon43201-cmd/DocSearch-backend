# 03: Safe streaming chat-log export

Type: task
Status: resolved
Blocked by: 02

**What to build:** A tenant administrator can stream a filtered, paginated CSV audit of chat answers and abstentions that opens safely in spreadsheet software.

- [x] Export is tenant-scoped and streams `text/csv; charset=utf-8` with UTF-8 BOM.
- [x] Columns are exactly Date,Dislike,Question,Answer.
- [x] Optional start/end date and dislike filters plus limit/offset pagination work.
- [x] Thai text is preserved; question and answer cells beginning with `=`, `+`, `-`, or `@` are prefixed with a single quote.

## Answer

Implemented a PostgreSQL cursor-backed CSV stream with UTF-8 BOM, exact header order, tenant scope, date/dislike filters, limit/offset pagination, Thai text preservation, and formula neutralization. Live integration coverage passes.
