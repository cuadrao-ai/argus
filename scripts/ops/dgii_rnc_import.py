from __future__ import annotations

import argparse
import array
import csv
import io
import os
import re
import sys
import tempfile
import unicodedata
import zipfile
import zlib
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import NamedTuple

_IDENT_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_.")
_TIMEOUT = re.compile(r"^[0-9]+(ms|s|min|h)$")
_SIZE = re.compile(r"^[0-9]+(B|KB|MB|GB)$")
_SIZE_UNIT = {"B": 1, "KB": 1024, "MB": 1024 * 1024, "GB": 1024**3}
_KEPT_LENGTHS = frozenset({9, 11})
_ELEVEN_KEY_BASE = 10**10
_TXT_CHUNK = 1 << 20
_CSV_ENTRY = re.compile(r"RNC_Contribuyentes_Actualizado_.*\.csv", re.IGNORECASE)
_TXT_ENTRY = "DGII_RNC.TXT"
_TXT_PIPES = 10
_TXT_WRAP_LINES = 5
_HEADER_WORDS = ("RNC", "RAZON", "ACTIVIDAD", "FECHA", "ESTADO", "REGIMEN")
_OPTIONAL_FIELDS = ("trade_name", "activity", "start_date", "regime")
_LINE_BREAKS = re.compile(r"\s*[\r\n]+\s*")
_LINE_END = re.compile(r"\r?\n")
_NON_DIGITS = re.compile(r"[^0-9]")
_LETTER = re.compile(r"[^\W\d_]")
_DIGIT = re.compile(r"\d")
_SHAPE_CHARS = 24
_SHAPE_LINES = 5
_ZIP_ERRORS = (OSError, EOFError, RuntimeError, zipfile.BadZipFile, zlib.error)


class RncImportError(Exception):
    pass


@dataclass(frozen=True)
class RncRow:
    rnc: str
    name: str
    trade_name: str | None
    status: str
    file_date: date
    activity: str | None = None
    start_date: date | None = None
    regime: str | None = None


class _Columns(NamedTuple):
    rnc: int
    name: int
    activity: int
    start_date: int
    status: int
    regime: int


@dataclass(frozen=True)
class DroppedRecord:
    reason: str
    digits: int


class _TradeNames(NamedTuple):
    names: dict[str, str]
    failure: str | None


@dataclass(frozen=True)
class ParseResult:
    rows: tuple[RncRow, ...]
    file_date: date
    entry_name: str
    anomaly_count: int
    dropped_count: int = 0
    dropped_sample: tuple[DroppedRecord, ...] = ()
    duplicate_count: int = 0
    row_count: int | None = None
    parsed_bytes: int | None = None
    filled_counts: tuple[tuple[str, int], ...] | None = None
    status_counts: tuple[tuple[str, int], ...] | None = None
    length_counts: tuple[tuple[int, int], ...] | None = None
    spill_path: str | None = None
    header: tuple[str, ...] = ()
    date_shapes: tuple[tuple[str, int], ...] = ()
    activity_chars: int = 0
    trade_name_failure: str | None = None
    trade_name_facts: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class LoadConfig:
    live_table: str = "public.dgii_rnc"
    load_table: str = "public.dgii_rnc_load"
    swap_function: str = "public.dgii_rnc_swap"
    min_rows: int = 700_000
    anomaly_limit: int = 25
    loss_limit: int = 25
    statement_timeout: str = "5min"
    drop_sample_limit: int = 5
    load_headroom_floor_bytes: int = 170 * 1024 * 1024
    size_limit_bytes: int = 450 * 1024 * 1024


LOAD = LoadConfig()


def parse_zip(
    source: bytes | str | Path,
    config: LoadConfig = LOAD,
    *,
    trade_name_zip: bytes | str | Path | None = None,
    keep_rows: bool = True,
    previous_names: Callable[[], dict[str, str]] | None = None,
) -> ParseResult:
    try:
        with zipfile.ZipFile(_zip_source(source)) as archive:
            info = _registry_entry(archive)
            trade_names = _read_trade_names(trade_name_zip)
            if trade_names.failure is not None and previous_names is not None:
                trade_names = trade_names._replace(names=previous_names())
            with io.TextIOWrapper(
                archive.open(info, "r"), encoding="latin-1", newline=""
            ) as text:
                result = _scan_registry(
                    csv.reader(text),
                    trade_names=trade_names,
                    file_date=_file_date(info),
                    entry_name=info.filename,
                    sample_limit=config.drop_sample_limit,
                    keep_rows=keep_rows,
                )
    except (csv.Error, *_ZIP_ERRORS) as exc:
        raise RncImportError(f"csv is unreadable: {exc}") from None
    if keep_rows:
        _discard_spill(result.spill_path)
        return replace(result, spill_path=None)
    return result


def validate(result: ParseResult, config: LoadConfig) -> None:
    if result.anomaly_count > config.anomaly_limit:
        raise RncImportError(
            f"anomalies {result.anomaly_count} exceed limit {config.anomaly_limit}"
        )
    blank_status = _blank_status(result)
    lost = result.dropped_count + blank_status
    if lost > config.loss_limit:
        raise RncImportError(
            f"lost rows {lost} exceed limit {config.loss_limit}: "
            f"dropped {result.dropped_count}, blank estado {blank_status}"
        )
    seen: set[str] = set()
    for row in result.rows:
        if len(row.rnc) not in _KEPT_LENGTHS or not row.rnc.isdigit():
            raise RncImportError("a kept rnc is not 9 or 11 digits")
        if row.name.strip() == "":
            raise RncImportError("a kept row has a blank name")
        if row.rnc in seen:
            raise RncImportError("a kept rnc repeats")
        seen.add(row.rnc)
    count = _kept_count(result)
    if count < config.min_rows:
        raise RncImportError(f"rows {count} below minimum {config.min_rows}")


def summary_lines(result: ParseResult) -> list[str]:
    lines = [
        f"rows={_kept_count(result)}",
        f"file_date={result.file_date.isoformat()}",
        f"entry={result.entry_name}",
        f"anomalies={result.anomaly_count}",
        f"dropped={result.dropped_count}",
        f"blank_status={_blank_status(result)}",
        f"duplicates={result.duplicate_count}",
        f"parsed_bytes={_parsed_bytes(result)}",
    ]
    filled = _filled_counts(result)
    for field, count in filled:
        lines.append(f"{field}_filled={count}")
    activity_rows = dict(filled)["activity"]
    average = result.activity_chars / activity_rows if activity_rows else 0
    lines.append(f"activity_avg_length={average:.1f}")
    lines.append(_trade_names_line(result))
    for fact, count in result.trade_name_facts:
        lines.append(f"trade_name_{fact}={count}")
    lines.append(f"csv_header={ascii(list(result.header))}")
    for shape, count in result.date_shapes:
        lines.append(f"date_shape {shape}={count}")
    for drop in result.dropped_sample:
        lines.append(f"dropped_sample reason={drop.reason} digits={drop.digits}")
    for status, count in _status_counts(result):
        lines.append(f"status {status}={count}")
    for length, count in _length_counts(result):
        lines.append(f"rnc_length {length}={count}")
    return lines


def parsed_byte_estimate(rows: tuple[RncRow, ...]) -> int:
    return len(copy_text(rows).encode("utf-8"))


def copy_text(rows: tuple[RncRow, ...]) -> str:
    if not rows:
        return ""
    return "".join(_copy_line(row) for row in rows)


def require_swap_count(count: int, config: LoadConfig) -> None:
    minimum = _require_min_rows(config.min_rows)
    if count < minimum:
        raise RncImportError(f"swap returned {count}, below minimum {minimum}")


def _require_min_rows(min_rows: object) -> int:
    if isinstance(min_rows, bool) or not isinstance(min_rows, int) or min_rows < 1:
        raise RncImportError("min_rows must be at least 1")
    return min_rows


def require_load_headroom(
    database_size: int, relation_bytes: int, config: LoadConfig
) -> int:
    floor = config.load_headroom_floor_bytes
    if database_size < 0 or relation_bytes < 0 or floor < 0:
        raise RncImportError(
            f"refusing size database_size {database_size} "
            f"relation_bytes {relation_bytes} floor {floor}"
        )
    headroom = max(floor, relation_bytes)
    peak = database_size + headroom
    if peak > config.size_limit_bytes:
        raise RncImportError(
            f"peak {peak} limit {config.size_limit_bytes} "
            f"database_size {database_size} headroom {headroom} "
            f"relation_bytes {relation_bytes}"
        )
    return peak


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dgii_rnc_import")
    parser.add_argument("command", choices=["parse"])
    parser.add_argument("csv_zip")
    parser.add_argument("txt_zip")
    args = parser.parse_args(argv)
    try:
        with checked_registry(args.csv_zip, args.txt_zip, _config_from_env()):
            pass
    except RncImportError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


@contextmanager
def checked_registry(
    csv_zip: str | Path,
    txt_zip: str | Path,
    config: LoadConfig,
    *,
    previous_names: Callable[[], dict[str, str]] | None = None,
) -> Iterator[ParseResult]:
    result = parse_zip(
        csv_zip,
        config,
        trade_name_zip=txt_zip,
        keep_rows=False,
        previous_names=previous_names,
    )
    try:
        for line in summary_lines(result):
            print(line)
        validate(result, config)
        yield result
    finally:
        _discard_spill(result.spill_path)


def _config_from_env() -> LoadConfig:
    updates: dict[str, str | int] = {}
    timeout = os.environ.get("DGII_RNC_STATEMENT_TIMEOUT", "").strip()
    if timeout != "":
        updates["statement_timeout"] = _statement_timeout(timeout)
    floor = os.environ.get("DGII_RNC_LOAD_HEADROOM_FLOOR", "").strip()
    if floor != "":
        updates["load_headroom_floor_bytes"] = _size_bytes(floor)
    limit = os.environ.get("DGII_RNC_SIZE_LIMIT", "").strip()
    if limit != "":
        updates["size_limit_bytes"] = _size_bytes(limit)
    if updates == {}:
        return LOAD
    return replace(LOAD, **updates)


def _statement_timeout(value: str) -> str:
    if _TIMEOUT.fullmatch(value) is None:
        raise RncImportError(f"refusing statement_timeout {value!r}")
    return value


def _size_bytes(value: str) -> int:
    match = _SIZE.fullmatch(value)
    if match is None:
        raise RncImportError(f"refusing size {value!r}")
    unit = match.group(1)
    return int(value[: -len(unit)]) * _SIZE_UNIT[unit]


def _zip_source(source: bytes | str | Path) -> io.BytesIO | str | Path:
    return io.BytesIO(source) if isinstance(source, bytes) else source


def _registry_entry(archive: zipfile.ZipFile) -> zipfile.ZipInfo:
    entries = archive.infolist()
    matches = [
        info
        for info in entries
        if _CSV_ENTRY.fullmatch(PurePosixPath(info.filename).name)
    ]
    if len(matches) != 1:
        names = [info.filename for info in entries]
        raise RncImportError(
            f"zip must contain one RNC_Contribuyentes_Actualizado_<date>.csv: {names}"
        )
    return matches[0]


def _file_date(info: zipfile.ZipInfo) -> date:
    year, month, day = info.date_time[:3]
    return date(year, month, day)


def _text_chunks(archive: zipfile.ZipFile, info: zipfile.ZipInfo):
    with archive.open(info, "r") as raw:
        while True:
            block = raw.read(_TXT_CHUNK)
            if not block:
                break
            yield block.decode("latin-1")


def _physical_lines(chunks):
    # splitlines() also breaks on U+0085, which Latin-1 must keep inside a name.
    pending = ""
    for chunk in chunks:
        parts = _LINE_END.split(pending + chunk)
        pending = parts.pop()
        if len(pending) > _TXT_CHUNK:
            raise RncImportError(f"txt line is over {_TXT_CHUNK} characters")
        yield from parts
    if pending:
        yield pending


def _read_trade_names(source: bytes | str | Path | None) -> _TradeNames:
    """The TXT adds only trade names, so no failure here may stop the load."""
    if source is None:
        return _TradeNames({}, "no file given")
    try:
        with zipfile.ZipFile(_zip_source(source)) as archive:
            names = _trade_names(archive)
        return _TradeNames(names, None if names else "no trade names parsed")
    except RncImportError as exc:
        return _TradeNames({}, str(exc))
    except _ZIP_ERRORS as exc:
        return _TradeNames({}, type(exc).__name__)


def _trade_names(archive: zipfile.ZipFile) -> dict[str, str]:
    """Column 3 of the TXT by RNC. The CSV has no trade name. Blank stays out."""
    matches = [info for info in archive.infolist() if info.filename.endswith(_TXT_ENTRY)]
    if len(matches) != 1:
        raise RncImportError(f"zip holds {len(matches)} {_TXT_ENTRY} entries")
    names: dict[str, str] = {}
    record: list[str] = []
    pipes = 0
    for line in _physical_lines(_text_chunks(archive, matches[0])):
        if not record and line.strip() == "":
            continue
        record.append(line)
        pipes += line.count("|")
        if pipes < _TXT_PIPES and len(record) < _TXT_WRAP_LINES:
            continue
        if pipes == _TXT_PIPES:
            raw, _name, trade_name = " ".join(record).split("|", 3)[:3]
            if trade_name.strip() != "":
                names[_digits(raw)] = trade_name.strip()
        record = []
        pipes = 0
    return names


def _columns(header: list[str]) -> _Columns:
    folded = [
        unicodedata.normalize("NFKD", cell).encode("ascii", "ignore").decode().upper()
        for cell in header
    ]
    picks = []
    for word in _HEADER_WORDS:
        hits = [index for index, cell in enumerate(folded) if word in cell]
        if len(hits) != 1:
            found = [item for item in _HEADER_WORDS if any(item in cell for cell in folded)]
            raise RncImportError(
                f"csv header needs one {word} column: {len(header)} columns, found {found}"
            )
        picks.append(hits[0])
    return _Columns(*picks)


def _scan_registry(
    records,
    *,
    trade_names: _TradeNames,
    file_date: date,
    entry_name: str,
    sample_limit: int,
    keep_rows: bool,
) -> ParseResult:
    index = _RncIndex()
    spill = tempfile.NamedTemporaryFile(prefix="dgii-rnc-copy-", delete=False)
    offsets = array.array("I")
    lengths = array.array("I")
    status_ids = array.array("H")
    filled_bits = array.array("B")
    widths = array.array("B")
    activity_sizes = array.array("I")
    date_shapes: Counter[str] = Counter()
    same_as_name = 0
    kept: list[RncRow] | None = [] if keep_rows else None
    status_names: list[str] = []
    status_lookup: dict[str, int] = {}
    status_counts: dict[str, int] = {}
    length_counts = {9: 0, 11: 0}
    filled = [0] * len(_OPTIONAL_FIELDS)
    anomalies = 0
    dropped_count = 0
    sample: list[DroppedRecord] = []
    duplicates = 0
    parsed_bytes = 0
    spill_path = spill.name
    closed = False

    def close_spill() -> None:
        nonlocal closed
        if not closed:
            spill.close()
            closed = True

    try:
        header = next(records, [])
        columns = _columns(header)
        for fields in records:
            if not any(field.strip() for field in fields):
                continue
            if len(fields) != len(header):
                anomalies += 1
                continue
            outcome = _row_from_fields(fields, columns, trade_names.names, file_date)
            if isinstance(outcome, DroppedRecord):
                dropped_count += 1
                if len(sample) < sample_limit:
                    sample.append(outcome)
                continue
            date_shapes[_value_shape(_clean(fields[columns.start_date]))] += 1
            if _same_text(outcome.trade_name, outcome.name):
                same_as_name += 1
            payload = _copy_line(outcome).encode("utf-8")
            width = len(outcome.rnc)
            activity_size = len(outcome.activity or "")
            bits = _optional_bits(outcome)
            status_id = status_lookup.get(outcome.status)
            if status_id is None:
                status_id = len(status_names)
                status_names.append(outcome.status)
                status_lookup[outcome.status] = status_id
                status_counts[outcome.status] = 0
            key = _rnc_key(outcome.rnc)
            seq = index.find(key)
            offset = spill.tell()
            spill.write(payload)
            nbytes = len(payload)
            if seq is None:
                index.put_new(key, len(offsets))
                offsets.append(offset)
                lengths.append(nbytes)
                status_ids.append(status_id)
                filled_bits.append(bits)
                widths.append(width)
                activity_sizes.append(activity_size)
                if kept is not None:
                    kept.append(outcome)
            else:
                duplicates += 1
                parsed_bytes -= lengths[seq]
                _tally(filled, filled_bits[seq], -1)
                status_counts[status_names[status_ids[seq]]] -= 1
                length_counts[widths[seq]] -= 1
                offsets[seq] = offset
                lengths[seq] = nbytes
                status_ids[seq] = status_id
                filled_bits[seq] = bits
                widths[seq] = width
                activity_sizes[seq] = activity_size
                if kept is not None:
                    kept[seq] = outcome
            parsed_bytes += nbytes
            _tally(filled, bits, 1)
            status_counts[outcome.status] += 1
            length_counts[width] += 1
        close_spill()
        if duplicates:
            compacted = _compact_spill(spill_path, offsets, lengths)
            _discard_spill(spill_path)
            spill_path = compacted
        return ParseResult(
            rows=tuple(kept) if kept is not None else (),
            file_date=file_date,
            entry_name=entry_name,
            anomaly_count=anomalies,
            dropped_count=dropped_count,
            dropped_sample=tuple(sample),
            duplicate_count=duplicates,
            row_count=len(offsets),
            parsed_bytes=parsed_bytes,
            filled_counts=tuple(zip(_OPTIONAL_FIELDS, filled, strict=True)),
            status_counts=tuple(
                (name, status_counts[name])
                for name in sorted(status_counts)
                if status_counts[name]
            ),
            length_counts=tuple(
                (length, length_counts[length])
                for length in sorted(length_counts)
                if length_counts[length]
            ),
            spill_path=spill_path,
            header=tuple(header),
            date_shapes=tuple(date_shapes.most_common(_SHAPE_LINES)),
            activity_chars=sum(activity_sizes),
            trade_name_failure=trade_names.failure,
            trade_name_facts=_trade_name_facts(
                {} if trade_names.failure else trade_names.names, same_as_name
            ),
        )
    except Exception:
        close_spill()
        _discard_spill(spill_path)
        raise


class _RncIndex:
    def __init__(self) -> None:
        self._cap = 1024
        self._mask = self._cap - 1
        self._keys = array.array("Q", [0]) * self._cap
        self._seqs = array.array("I", [0]) * self._cap
        self._count = 0

    def find(self, key: int) -> int | None:
        mask = self._mask
        slot = _mix(key) & mask
        keys = self._keys
        seqs = self._seqs
        while True:
            found = keys[slot]
            if found == 0:
                return None
            if found == key:
                return seqs[slot] - 1
            slot = (slot + 1) & mask

    def put_new(self, key: int, seq: int, *, growing: bool = False) -> None:
        if not growing and (self._count + 1) * 5 > self._cap * 4:
            self._grow()
        mask = self._mask
        slot = _mix(key) & mask
        keys = self._keys
        while keys[slot] != 0:
            slot = (slot + 1) & mask
        keys[slot] = key
        self._seqs[slot] = seq + 1
        self._count += 1

    def _grow(self) -> None:
        old_keys = self._keys
        old_seqs = self._seqs
        self._cap *= 2
        self._mask = self._cap - 1
        self._keys = array.array("Q", [0]) * self._cap
        self._seqs = array.array("I", [0]) * self._cap
        self._count = 0
        for index, key in enumerate(old_keys):
            if key:
                self.put_new(key, old_seqs[index] - 1, growing=True)


def _row_from_fields(
    fields: list[str],
    columns: _Columns,
    trade_names: dict[str, str],
    file_date: date,
) -> RncRow | DroppedRecord:
    raw = _clean(fields[columns.rnc])
    name = _clean(fields[columns.name])
    digits = _digits(raw)
    if len(digits) not in _KEPT_LENGTHS:
        return DroppedRecord(reason="rnc_length", digits=len(digits))
    if name == "":
        return DroppedRecord(reason="blank_name", digits=len(digits))
    return RncRow(
        rnc=digits,
        name=name,
        trade_name=trade_names.get(digits),
        status=_clean(fields[columns.status]),
        file_date=file_date,
        activity=_clean(fields[columns.activity]) or None,
        start_date=_start_date(_clean(fields[columns.start_date])),
        regime=_clean(fields[columns.regime]) or None,
    )


def _clean(value: str) -> str:
    return _LINE_BREAKS.sub(" ", value).strip()


def _digits(value: str) -> str:
    return _NON_DIGITS.sub("", value)


def _start_date(value: str) -> date | None:
    try:
        return datetime.strptime(value, "%d/%m/%Y").date()
    except ValueError:
        return None


def _value_shape(value: str) -> str:
    """A value with its letters and digits masked, safe to log from a real file."""
    if value == "":
        return "blank"
    return _DIGIT.sub("d", _LETTER.sub("a", value[:_SHAPE_CHARS]))


def _same_text(trade_name: str | None, name: str) -> bool:
    return trade_name is not None and trade_name.casefold() == name.casefold()


def _trade_name_facts(
    names: dict[str, str], same_as_name: int
) -> tuple[tuple[str, int], ...]:
    values = names.values()
    return (
        ("txt_values", len(names)),
        ("txt_distinct", len(set(values))),
        ("txt_avg_length", sum(map(len, values)) // max(len(names), 1)),
        ("txt_no_letters", sum(_LETTER.search(value) is None for value in values)),
        ("same_as_name", same_as_name),
    )


def _trade_names_line(result: ParseResult) -> str:
    if result.trade_name_failure is None:
        return "trade_names=loaded"
    return (
        f"trade_names=unavailable reason={result.trade_name_failure}: previous names stay"
    )


def _optional_bits(row: RncRow) -> int:
    bits = 0
    for position, field in enumerate(_OPTIONAL_FIELDS):
        if getattr(row, field) is not None:
            bits |= 1 << position
    return bits


def _tally(filled: list[int], bits: int, step: int) -> None:
    for position in range(len(filled)):
        if bits >> position & 1:
            filled[position] += step


def _copy_line(row: RncRow) -> str:
    start_date = "\\N" if row.start_date is None else row.start_date.isoformat()
    return (
        f"{_escape_copy(row.rnc)}\t{_escape_copy(row.name)}\t"
        f"{_copy_optional(row.trade_name)}\t{_escape_copy(row.status)}\t"
        f"{row.file_date.isoformat()}\t{_copy_optional(row.activity)}\t"
        f"{start_date}\t{_copy_optional(row.regime)}\n"
    )


def _copy_optional(value: str | None) -> str:
    return "\\N" if value is None else _escape_copy(value)


def _rnc_key(digits: str) -> int:
    value = int(digits) + 1
    if len(digits) == 9:
        return value
    return value + _ELEVEN_KEY_BASE


def _mix(key: int) -> int:
    z = (key + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
    return z ^ (z >> 31)


def _compact_spill(source: str, offsets: array.array, lengths: array.array) -> str:
    compacted = tempfile.NamedTemporaryFile(prefix="dgii-rnc-copy-", delete=False)
    try:
        with open(source, "rb") as raw:
            for seq in range(len(offsets)):
                raw.seek(offsets[seq])
                compacted.write(raw.read(lengths[seq]))
        compacted.close()
    except Exception:
        compacted.close()
        _discard_spill(compacted.name)
        raise
    return compacted.name


def _discard_spill(path: str | None) -> None:
    if path is None:
        return
    try:
        os.unlink(path)
    except FileNotFoundError:
        return


def _kept_count(result: ParseResult) -> int:
    if result.row_count is None:
        return len(result.rows)
    return result.row_count


def _parsed_bytes(result: ParseResult) -> int:
    if result.parsed_bytes is None:
        return parsed_byte_estimate(result.rows)
    return result.parsed_bytes


def _blank_status(result: ParseResult) -> int:
    return dict(_status_counts(result)).get("", 0)


def _filled_counts(result: ParseResult) -> tuple[tuple[str, int], ...]:
    if result.filled_counts is not None:
        return result.filled_counts
    return tuple(
        (field, sum(getattr(row, field) is not None for row in result.rows))
        for field in _OPTIONAL_FIELDS
    )


def _status_counts(result: ParseResult) -> tuple[tuple[str, int], ...]:
    if result.status_counts is not None:
        return result.status_counts
    counts: dict[str, int] = {}
    for row in result.rows:
        counts[row.status] = counts.get(row.status, 0) + 1
    return tuple((status, counts[status]) for status in sorted(counts))


def _length_counts(result: ParseResult) -> tuple[tuple[int, int], ...]:
    if result.length_counts is not None:
        return result.length_counts
    counts: dict[int, int] = {}
    for row in result.rows:
        length = len(row.rnc)
        counts[length] = counts.get(length, 0) + 1
    return tuple((length, counts[length]) for length in sorted(counts))


def _escape_copy(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace("\t", "\\t")
        .replace("\r", "\\r")
        .replace("\n", "\\n")
    )


def _sql_ident(value: str) -> str:
    if not value or any(char not in _IDENT_CHARS for char in value):
        raise RncImportError("refusing SQL identifier")
    return value


if __name__ == "__main__":
    raise SystemExit(main())
