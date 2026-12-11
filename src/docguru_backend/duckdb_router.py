from __future__ import annotations

import csv
from dataclasses import dataclass
import json
import tempfile
from pathlib import Path
from typing import Protocol, runtime_checkable

import duckdb


@dataclass(frozen=True)
class TabularQueryResult:
    answer_text: str
    a2ui_blocks: list[dict] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.answer_text, str):
            raise ValueError("answer_text must be text")
        if self.a2ui_blocks is not None:
            if not isinstance(self.a2ui_blocks, list):
                raise ValueError("a2ui_blocks must be a JSON list")
            try:
                json.dumps(self.a2ui_blocks, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError) as error:
                raise ValueError("a2ui_blocks must contain pure JSON values") from error


@runtime_checkable
class TabularQueryAdapter(Protocol):
    def is_tabular(self, question: str, sources: list[dict]) -> bool: ...

    def answer(self, question: str, sources: list[dict]) -> str | dict | TabularQueryResult: ...


class DuckDBRouter:
    """Answer tabular questions over already-authorized retrieved chunks."""

    @staticmethod
    def is_tabular(question: str, sources: list[dict]) -> bool:
        return any(source.get("file_path", "").lower().endswith(".csv") for source in sources)

    def answer(self, question: str, sources: list[dict]) -> str:
        csv_sources = [
            source for source in sources
            if source.get("file_path", "").lower().endswith(".csv")
        ]
        terms = [term.strip(" ,.!?;:").casefold() for term in question.split()]
        terms = [term for term in terms if term]
        result_rows = []
        for source in csv_sources:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="", suffix=".csv", delete=False
            ) as temporary:
                temporary.write(source.get("chunk_text", ""))
                path = Path(temporary.name)
            try:
                with duckdb.connect(database=":memory:") as connection:
                    cursor = connection.execute(
                        "SELECT * FROM read_csv_auto(?, header=true, all_varchar=true)",
                        [str(path)],
                    )
                    columns = [description[0] for description in cursor.description]
                    if not columns:
                        continue
                    quoted_columns = ", ".join('"' + name.replace('"', '""') + '"' for name in columns)
                    query = f"SELECT {quoted_columns} FROM read_csv_auto(?, header=true, all_varchar=true)"
                    parameters = [str(path)]
                    if terms:
                        searchable = "lower(concat_ws(' ', " + quoted_columns + "))"
                        query += " WHERE " + " AND ".join(f"{searchable} LIKE ?" for _ in terms)
                        parameters.extend(f"%{term}%" for term in terms)
                    query += " LIMIT 5"
                    result_rows.extend(connection.execute(query, parameters).fetchall())
            finally:
                path.unlink(missing_ok=True)
        return "\n".join(",".join(value or "" for value in row) for row in result_rows)
