#!/usr/bin/env python3
"""Merge the two aligned Youdao TXT exports, keeping one source group per word."""

from __future__ import annotations

import argparse
import re
import unicodedata
from collections import OrderedDict
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_YOUDAO1 = SCRIPT_DIR.parent / "youdao1" / "youdao1_wordbook_export.txt"
DEFAULT_YOUDAO2 = SCRIPT_DIR.parent / "youdao2" / "youdao_wordbook_export.txt"
DEFAULT_OUTPUT = SCRIPT_DIR / "youdao_merged_wordbook.txt"
HEADERS = ["No.", "Word", "IPA", "POS", "Meaning / Translation"]
COLUMN_GAP = 2
IPA_RE = re.compile(r"^\s*((?:/[^/]+/)(?:\s*;\s*/[^/]+/)*)")
POS_LABELS = (
    "abbr.", "adj.", "adv.", "conj.", "int.", "num.", "pref.", "prep.",
    "pron.", "art.", "vi.", "vt.", "v.", "n.",
)
POS_RE = re.compile(
    r"(?<![A-Za-z])(" + "|".join(re.escape(pos) for pos in POS_LABELS) + r")(?![A-Za-z])"
)


def display_width(value: str) -> int:
    total = 0
    for char in value:
        if unicodedata.category(char) in {"Mn", "Me", "Cf"}:
            continue
        total += 2 if unicodedata.east_asian_width(char) in {"F", "W"} else 1
    return total


def char_width(char: str) -> int:
    if unicodedata.category(char) in {"Mn", "Me", "Cf"}:
        return 0
    return 2 if unicodedata.east_asian_width(char) in {"F", "W"} else 1


def index_at_display_column(value: str, column: int) -> int:
    width = 0
    for index, char in enumerate(value):
        if width >= column and char_width(char) > 0:
            return index
        width += char_width(char)
    return len(value)


def parse_export(path: Path) -> list[list[str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines:
        raise ValueError(f"导出文件为空：{path}")

    header = lines[0]
    starts = [header.find(label) for label in HEADERS]
    if any(start < 0 for start in starts) or starts != sorted(starts):
        raise ValueError(f"无法识别 TXT 表头：{path}")

    rows: list[list[str]] = []
    for line in lines[1:]:
        number = line[index_at_display_column(line, starts[0]) : index_at_display_column(line, starts[1])].strip()
        if not number.isdigit():
            continue

        word = line[
            index_at_display_column(line, starts[1]) : index_at_display_column(line, starts[2])
        ].strip()
        tail_index = index_at_display_column(line, starts[2])
        tail = line[tail_index:]
        ipa_match = IPA_RE.match(tail)
        ipa = ipa_match.group(1).strip() if ipa_match else ""

        pos_start = starts[3]
        pos_match = None
        for match in POS_RE.finditer(line):
            display_column = display_width(line[: match.start()])
            if pos_start - 4 <= display_column <= pos_start + 3:
                pos_match = match
                break

        if pos_match:
            pos = pos_match.group(1)
            meaning = line[pos_match.end() :].strip()
        else:
            pos = ""
            meaning_start = index_at_display_column(line, starts[4] - 5)
            meaning_end = len(line)
            while meaning_start < meaning_end and line[meaning_start].isspace():
                meaning_start += 1
            meaning = line[meaning_start:meaning_end].strip()

        rows.append([number, word, ipa, pos, meaning])
    return rows


def format_row(fields: list[str], widths: list[int]) -> str:
    starts = [0]
    for width in widths[:-1]:
        starts.append(starts[-1] + width + COLUMN_GAP)

    parts: list[str] = []
    cursor = 0
    for index, field in enumerate(fields):
        if not field:
            continue
        target = max(starts[index], cursor + COLUMN_GAP if parts else starts[index])
        parts.append(" " * max(0, target - cursor))
        parts.append(field)
        cursor = target + display_width(field)
    return "".join(parts)


def collapse_same_pos(rows: list[list[str]]) -> list[list[str]]:
    """Combine repeated database rows for a headword under the same POS."""
    collapsed: OrderedDict[str, list[str]] = OrderedDict()
    meanings: dict[str, list[str]] = {}
    for word, ipa, pos, meaning in rows:
        key = pos.casefold()
        if key not in collapsed:
            collapsed[key] = [word, ipa, pos, meaning]
            meanings[key] = [meaning] if meaning else []
            continue

        row = collapsed[key]
        if ipa and ipa not in row[1].split("; "):
            row[1] = "; ".join(filter(None, [row[1], ipa]))
        if meaning and meaning not in meanings[key]:
            row[3] = "；".join(filter(None, [row[3], meaning]))
            meanings[key].append(meaning)
    return list(collapsed.values())


def meaning_is_covered(candidate: str, rows: list[list[str]]) -> bool:
    candidate = candidate.strip().casefold()
    if not candidate:
        return False
    candidate_parts = {part.strip().casefold() for part in candidate.split("；") if part.strip()}
    for row in rows:
        current = row[3].strip().casefold()
        if not current:
            continue
        if candidate in current:
            return True
        current_parts = {part.strip() for part in current.split("；") if part.strip()}
        if candidate_parts and candidate_parts.issubset(current_parts):
            return True
    return False


def merge_exports(youdao1: Path, youdao2: Path, output: Path) -> tuple[int, int, int]:
    # Prefer youdao2 for duplicate POS rows; add POS rows found only in youdao1.
    # This avoids duplicate headwords while retaining the combined POS coverage.
    groups_by_source: list[OrderedDict[str, list[list[str]]]] = []
    source_rows = 0
    for source in (youdao2, youdao1):
        grouped: OrderedDict[str, list[list[str]]] = OrderedDict()
        for row in parse_export(source):
            source_rows += 1
            grouped.setdefault(row[1].casefold(), []).append(row[1:])
        groups_by_source.append(grouped)

    preferred, supplemental = groups_by_source
    selected: OrderedDict[str, list[list[str]]] = OrderedDict()
    for word_key, rows in preferred.items():
        selected[word_key] = collapse_same_pos(rows)
    for word_key, rows in supplemental.items():
        if word_key not in selected:
            selected[word_key] = collapse_same_pos(rows)
            continue

        existing = selected[word_key]
        existing_pos = {row[2].casefold() for row in existing if row[2]}
        for row in collapse_same_pos(rows):
            pos_key = row[2].casefold()
            if meaning_is_covered(row[3], existing):
                continue
            if pos_key and pos_key in existing_pos:
                continue
            existing.append(row)
            if pos_key:
                existing_pos.add(pos_key)

    word_rows: list[list[str]] = []
    phrase_rows: list[list[str]] = []
    chinese_rows: list[list[str]] = []
    for rows in selected.values():
        for row in rows:
            if any("\u3400" <= char <= "\u9fff" for char in row[0]):
                chinese_rows.append(row)
            elif any(char.isspace() for char in row[0]):
                phrase_rows.append(row)
            else:
                word_rows.append(row)

    output_rows = word_rows + phrase_rows + chinese_rows
    numbered = [[str(number), *row] for number, row in enumerate(output_rows, 1)]
    all_rows = [HEADERS, *numbered]
    widths = [max(display_width(row[index]) for row in all_rows) for index in range(len(HEADERS))]
    single_words = [HEADERS[1]] + [
        row[1] for row in numbered if not any(char.isspace() for char in row[1])
    ]
    widths[1] = max(display_width(word) for word in single_words)
    lines = [format_row(HEADERS, widths)]
    lines.extend(format_row(row, widths) for row in numbered)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(selected), len(output_rows), source_rows


def main() -> None:
    parser = argparse.ArgumentParser(description="合并两个有道词本导出，重合词目保留一组。")
    parser.add_argument("--youdao1", type=Path, default=DEFAULT_YOUDAO1)
    parser.add_argument("--youdao2", type=Path, default=DEFAULT_YOUDAO2)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    words, rows, source_rows = merge_exports(args.youdao1, args.youdao2, args.output)
    print(f"输入行数（不含表头）：{source_rows}")
    print(f"合并后唯一词目数（含短语）：{words}")
    print(f"合并后数据行数（按词性展开）：{rows}")
    print(f"输出文件：{args.output.resolve()}")


if __name__ == "__main__":
    main()
