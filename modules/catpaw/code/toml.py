"""A TOML writer for the subset catpaw reads: scalars, arrays, tables and
arrays of tables. tomli_w is not in suil's environment."""

import json
import re

BARE = re.compile(r'^[A-Za-z0-9_-]+$')


def dumps(document: dict) -> str:
    return '\n'.join(_table(document, ())).strip('\n') + '\n'


def _table(table: dict, path: tuple) -> list[str]:
    lines = [f'{_key(key)} = {_value(value)}' for key, value in table.items()
             if not _is_table(value) and not _is_table_array(value)]

    for key, value in table.items():
        if _is_table(value):
            lines += ['', f'[{_path(path + (key,))}]', *_table(value, path + (key,))]

        elif _is_table_array(value):
            for item in value:
                lines += ['', f'[[{_path(path + (key,))}]]', *_table(item, path + (key,))]

    return lines


def _is_table(value) -> bool:
    return isinstance(value, dict)


def _is_table_array(value) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(item, dict) for item in value)


def _key(key: str) -> str:
    return key if BARE.match(key) else _string(key)


def _path(path: tuple) -> str:
    return '.'.join(_key(key) for key in path)


def _string(value: str) -> str:
    # A JSON string is a valid TOML basic string for every character but DEL.
    return json.dumps(value, ensure_ascii=False).replace('\x7f', '\\u007f')


def _value(value) -> str:
    if isinstance(value, bool):
        return 'true' if value else 'false'

    if isinstance(value, (int, float)):
        return repr(value)

    if isinstance(value, str):
        return _string(value)

    if isinstance(value, list):
        if any(isinstance(item, dict) for item in value):
            raise ValueError('an array mixes tables with other values, which TOML cannot write')

        return '[' + ', '.join(_value(item) for item in value) + ']'

    raise ValueError(f'{type(value).__name__} has no TOML form')
