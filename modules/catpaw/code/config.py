import re
from typing import TypeAliasType, Union

from pydantic import ConfigDict, field_validator, model_validator

from suil.sdk import Config as Base, Secret

VERSION = re.compile(r'^v[0-9]+\.[0-9]+\.[0-9]+$')
SHA256 = re.compile(r'^([0-9a-f]{64})?$')
DURATION = re.compile(r'^([0-9]+(ns|us|ms|s|m|h))+$')
LABEL = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')

# Every conf.d/p.<name> the v0.24.0 release ships.
PLUGINS = ('cert', 'conntrack', 'cpu', 'disk', 'diskio', 'dns', 'docker', 'exec', 'filecheck', 'filefd',
           'hostident', 'http', 'journaltail', 'logfile', 'mem', 'mount', 'neigh', 'net', 'netif', 'ntp',
           'ping', 'procfd', 'procnum', 'redis', 'redis_sentinel', 'scriptfilter', 'secmod', 'sockstat',
           'sysctl', 'systemd', 'tcpstate', 'uptime', 'zombie')

NOTIFIERS = ('console', 'flashduty', 'pagerduty', 'webapi')
LOG_LEVELS = ('debug', 'info', 'warn', 'error')

# A Secret stays a Secret anywhere in notify and plugins, so it digests itself in the public view.
Value = TypeAliasType('Value', Union[Secret, bool, int, float, str, list['Value'], dict[str, 'Value']])


class Config(Base):

    # pydantic prints input_value in every error, and notify carries keys.
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)

    version: str = 'v0.24.0'
    sha256:  str = ''

    release_base: str = 'https://github.com/cprobe/catpaw/releases/download'

    manage_service: bool = True
    purge:          bool = True

    install_dir: str = '/opt/catpaw'
    unit_dir:    str = '/etc/systemd/system'

    interval:  str = '30s'
    log_level: str = 'info'
    labels:    dict[str, str] = {}
    notify:    dict[str, dict[str, Value]] = {}
    plugins:   dict[str, dict[str, Value] | None] = {}

    # From the OS layer, data/os/<family>/<release>.yaml.
    asset: str

    @field_validator('version')
    @classmethod
    def check_version(cls, value: str) -> str:
        if not VERSION.match(value):
            raise ValueError(f'version is an upstream release tag like v0.24.0, not {value!r}')

        return value

    @field_validator('sha256')
    @classmethod
    def check_sha256(cls, value: str) -> str:
        if not SHA256.match(value):
            raise ValueError('sha256 is empty or 64 lowercase hex digits')

        return value

    @field_validator('interval')
    @classmethod
    def check_interval(cls, value: str) -> str:
        if not DURATION.match(value):
            raise ValueError(f'interval is a Go duration like 30s, not {value!r}')

        return value

    @field_validator('log_level')
    @classmethod
    def check_log_level(cls, value: str) -> str:
        if value not in LOG_LEVELS:
            raise ValueError(f'log_level is one of {", ".join(LOG_LEVELS)}, not {value!r}')

        return value

    @field_validator('labels')
    @classmethod
    def check_labels(cls, value: dict) -> dict:
        for key in value:
            if not LABEL.match(key):
                raise ValueError(f'label {key!r} is not a label name')

        return value

    @field_validator('notify')
    @classmethod
    def check_notify(cls, value: dict) -> dict:
        for key in value:
            if key not in NOTIFIERS:
                raise ValueError(f'notify {key!r} is none of {", ".join(NOTIFIERS)}')

        return value

    @model_validator(mode='after')
    def check_plugins(self) -> 'Config':
        for name, plugin in self.plugins.items():
            if name not in PLUGINS:
                raise ValueError(f'plugin {name!r} is not one of the v0.24.0 release, which the module '
                                 'knows; a newer plugin needs PLUGINS extended')

            if plugin is None:
                continue

            instances = plugin.get('instances')
            tables = isinstance(instances, list) and all(isinstance(item, dict) for item in instances)

            if not instances or not tables:
                raise ValueError(f'plugin {name} needs instances: a list of tables')

            if found := next(_diagnose(plugin, f'plugins.{name}'), None):
                raise ValueError(f'{found} is AI diagnosis, which the module never turns on')

        return self

    @property
    def binary(self) -> str:
        return f'{self.install_dir}/catpaw'

    @property
    def conf_dir(self) -> str:
        return f'{self.install_dir}/conf.d'

    @property
    def main_file(self) -> str:
        return f'{self.conf_dir}/config.toml'

    @property
    def stamp_file(self) -> str:
        return f'{self.install_dir}/version'

    @property
    def unit(self) -> str:
        return 'catpaw.service'

    @property
    def unit_file(self) -> str:
        return f'{self.unit_dir}/{self.unit}'

    @property
    def asset_name(self) -> str:
        return self.asset.format(version=self.version)

    @property
    def member(self) -> str:
        """The binary inside the archive, under a directory named as the archive."""
        return f'{self.asset_name.removesuffix(".tar.gz")}/catpaw'

    @property
    def url(self) -> str:
        return f'{self.release_base}/{self.version}/{self.asset_name}'

    def plugin_dir(self, name: str) -> str:
        return f'{self.conf_dir}/p.{name}'

    def plugin_file(self, name: str) -> str:
        return f'{self.plugin_dir(name)}/suil.toml'


def _diagnose(data, path: str):
    if isinstance(data, dict):
        for key, value in data.items():
            if key == 'diagnose':
                yield f'{path}.{key}'

            yield from _diagnose(value, f'{path}.{key}')

    elif isinstance(data, list):
        for index, value in enumerate(data):
            yield from _diagnose(value, f'{path}[{index}]')
