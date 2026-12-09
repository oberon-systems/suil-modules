import re

from pydantic import ConfigDict, field_validator

from suil.sdk import Config as Base

# A leading - is sysctl.d's own mark for a key the kernel may lack; / names a
# key whose part holds a dot, as net/ipv4/conf/eth0.100/rp_filter.
KEY = re.compile(r'^-?[a-z][a-z0-9_]*[./][A-Za-z0-9_@:./-]*[A-Za-z0-9_]$')


def name(key: str) -> str:
    return key.removeprefix('-')


def normalize(value: int | str | list[int | str]) -> str:
    """The value as /proc/sys prints it, whitespace collapsed."""
    if isinstance(value, list):
        return ' '.join(str(item) for item in value)

    return ' '.join(str(value).split())


class Config(Base):

    model_config = ConfigDict(extra='forbid')

    file:   str = '/etc/sysctl.d/95-suil.conf'
    params: dict[str, int | str | list[int | str] | None] = {}

    @field_validator('params')
    @classmethod
    def check_params(cls, value: dict) -> dict:
        seen = set()

        for key, item in value.items():
            if not KEY.match(key):
                raise ValueError(f'{key!r} is not a sysctl key like net.core.somaxconn')

            if name(key) in seen:
                raise ValueError(f'{name(key)} is declared both with and without the leading -')

            seen.add(name(key))

            if item is None:
                continue

            if not normalize(item):
                raise ValueError(f'{key} has an empty value; null drops the key')

            if any(char in str(item) for char in '\n\r'):
                raise ValueError(f'{key} holds a line break, which a sysctl.d file cannot carry')

        return value

    @property
    def declared(self) -> dict[str, str]:
        """Every key that is written, as it appears in the file, with its value."""
        return {key: normalize(item) for key, item in sorted(self.params.items()) if item is not None}

    @property
    def required(self) -> dict[str, str]:
        """The keys without the leading -, which have to hold their value at runtime."""
        return {key: item for key, item in self.declared.items() if not key.startswith('-')}
