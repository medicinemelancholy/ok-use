"""Token usage of an Antigravity conversation, from its local SQLite store
(~/.gemini/antigravity/conversations/<id>.db, table gen_metadata: one protobuf row per model call).

No schema is published, so the rows are decoded as raw protobuf. `dump` prints the field tree of a row so
the usage fields can be identified; `usage` sums the identified fields.

    python agy_usage.py dump <conversation-id> [row]
    python agy_usage.py usage <conversation-id>
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

CONV = Path.home() / '.gemini' / 'antigravity' / 'conversations'


def varint(b: bytes, i: int) -> tuple[int, int]:
    n = shift = 0
    while True:
        c = b[i]
        i += 1
        n |= (c & 0x7F) << shift
        if not c & 0x80:
            return n, i
        shift += 7


def parse(b: bytes, depth: int = 0):
    """[(field, wire, value)] or None when b is not a well-formed message."""
    out, i = [], 0
    try:
        while i < len(b):
            key, i = varint(b, i)
            field, wire = key >> 3, key & 7
            if field == 0:
                return None
            if wire == 0:
                v, i = varint(b, i)
            elif wire == 1:
                v, i = int.from_bytes(b[i:i + 8], 'little'), i + 8
            elif wire == 5:
                v, i = int.from_bytes(b[i:i + 4], 'little'), i + 4
            elif wire == 2:
                ln, i = varint(b, i)
                v, i = b[i:i + ln], i + ln
                if i > len(b):
                    return None
                sub = parse(v, depth + 1) if depth < 8 and v else None
                if sub is not None and not _texty(v):
                    v = sub
            else:
                return None
            out.append((field, wire, v))
    except IndexError:
        return None
    return out


def _texty(b: bytes) -> bool:
    try:
        s = b.decode('utf-8')
    except UnicodeDecodeError:
        return False
    return sum(ch.isprintable() for ch in s) >= 0.9 * len(s)


def show(msg, indent=0, path=''):
    for field, wire, v in msg:
        p = f'{path}.{field}' if path else str(field)
        if isinstance(v, list):
            print('  ' * indent + f'{p}: {{')
            show(v, indent + 1, p)
            print('  ' * indent + '}')
        elif isinstance(v, bytes):
            s = v.decode('utf-8', 'replace')
            print('  ' * indent + f'{p}: {s[:80]!r}' + (f' (+{len(s) - 80})' if len(s) > 80 else ''))
        else:
            print('  ' * indent + f'{p}: {v}')


def rows(conv_id: str) -> list[bytes]:
    db = CONV / f'{conv_id}.db'
    c = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    return [r[0] for r in c.execute('select data from gen_metadata order by idx')]


def flat(msg, path='') -> dict[str, list]:
    out: dict[str, list] = {}
    for field, wire, v in msg:
        p = f'{path}.{field}' if path else str(field)
        if isinstance(v, list):
            for k, vals in flat(v, p).items():
                out.setdefault(k, []).extend(vals)
        else:
            out.setdefault(p, []).append(v)
    return out


if __name__ == '__main__':
    cmd, conv = sys.argv[1], sys.argv[2]
    data = rows(conv)
    if cmd == 'dump':
        row = int(sys.argv[3]) if len(sys.argv) > 3 else len(data) - 1
        print(f'{len(data)} rows; row {row}:')
        show(parse(data[row]) or [])
