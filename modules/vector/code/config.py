import re
from typing import Any

from pydantic import ConfigDict, field_validator, model_validator

from suil.sdk import Config as Base, Secret

VERSION = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._+:~-]*$')

# A component's id is its file name under config_dir/<kind>/.
NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]*$')
ENV_KEY = re.compile(r'^[A-Z_][A-Z0-9_]*$')
CPU_QUOTA = re.compile(r'^[0-9]+%$')
MAX_MEMORY = re.compile(r'^([0-9]+[KMGT]?|infinity)$')

KINDS = ('sources', 'transforms', 'sinks')
LOG_LEVELS = ('trace', 'debug', 'info', 'warn', 'error', 'off')

# The module writes the first two; the third would let ${VAR} bypass secrets and the validation.
FIXED_ENV = ('VECTOR_CONFIG_DIR', 'VECTOR_LOG', 'VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION')

# The name of the directory secret backend vector.yaml declares: SECRET[suil.<name>].
BACKEND = 'suil'

FORBIDDEN_HOSTS = ('', '0.0.0.0', '::', '[::]', '*')


class Config(Base):

    # pydantic prints input_value in every error, and env carries tokens.
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)

    ensure:         str = 'present'
    manage_service: bool = True
    purge:          bool = True

    cpu_quota:  str | None = '5%'
    max_memory: str | None = '2G'

    log_level:   str = 'error'
    api_address: str | None = '127.0.0.1:8686'
    data_dir:    str = '/var/lib/vector'

    env:        dict[str, Secret | str] = {}
    secrets:    dict[str, Secret | None] = {}
    sources:    dict[str, dict[str, Any] | None] = {}
    transforms: dict[str, dict[str, Any] | None] = {}
    sinks:      dict[str, dict[str, Any] | None] = {}

    # From the OS layer, data/os/<family>/<release>.yaml.
    package:    str
    service:    str
    user:       str
    group:      str
    binary:     str
    config_dir: str
    env_file:   str
    unit_dir:   str

    @field_validator('ensure')
    @classmethod
    def check_ensure(cls, value: str) -> str:
        if value not in ('present', 'absent') and not VERSION.match(value):
            raise ValueError(f'ensure is present, absent or a version, not {value!r}')

        return value

    @field_validator('cpu_quota')
    @classmethod
    def check_cpu_quota(cls, value: str | None) -> str | None:
        if value is not None and not CPU_QUOTA.match(value):
            raise ValueError(f'cpu_quota is a systemd CPUQuota like 5%, not {value!r}')

        return value

    @field_validator('max_memory')
    @classmethod
    def check_max_memory(cls, value: str | None) -> str | None:
        if value is not None and not MAX_MEMORY.match(value):
            raise ValueError(f'max_memory is a systemd MemoryMax like 2G, not {value!r}')

        return value

    @field_validator('log_level')
    @classmethod
    def check_log_level(cls, value: str) -> str:
        if value not in LOG_LEVELS:
            raise ValueError(f'log_level is one of {", ".join(LOG_LEVELS)}, not {value!r}')

        return value

    @field_validator('api_address')
    @classmethod
    def check_api_address(cls, value: str | None) -> str | None:
        if value is None:
            return value

        address, _, port = value.rpartition(':')

        if not port.isdigit() or not 0 < int(port) < 65536:
            raise ValueError(f'api_address is host:port, not {value!r}')

        if address in FORBIDDEN_HOSTS:
            raise ValueError(f'api_address {value!r} listens on every address; the API shows the whole '
                             'topology, bind it to loopback or one address')

        return value

    @field_validator('env')
    @classmethod
    def check_env(cls, value: dict) -> dict:
        for key, item in value.items():
            if not ENV_KEY.match(key):
                raise ValueError(f'env key {key!r} is not an upper-case variable name')

            if key in FIXED_ENV:
                raise ValueError(f'env cannot set {key}: the module writes it')

            # Never echo the value: it may be a token.
            if '\n' in item or '\r' in item:
                raise ValueError(f'env {key} holds a line break, which an EnvironmentFile cannot carry')

        return value

    @field_validator('secrets')
    @classmethod
    def check_secrets(cls, value: dict) -> dict:
        for name, item in value.items():
            if not NAME.match(name):
                raise ValueError(f'secret {name!r} is not a usable file name: [A-Za-z0-9_-]')

            # vector refuses an empty secret file at start.
            if item is not None and not item:
                raise ValueError(f'secret {name} is empty')

        return value

    @model_validator(mode='after')
    def check_components(self) -> 'Config':
        seen = {}

        for kind in KINDS:
            for name, component in getattr(self, kind).items():
                if not NAME.match(name):
                    raise ValueError(f'{kind} {name!r} is not a usable component id: [A-Za-z0-9_-], '
                                     'not starting with - or _')

                if name in seen:
                    raise ValueError(f'{name!r} is both in {seen[name]} and {kind}; vector needs ids '
                                     'unique across kinds')

                seen[name] = kind

                if component is None:
                    continue

                if not isinstance(component.get('type'), str):
                    raise ValueError(f'{kind} {name} has no type')

                if secret := next(_secrets(component, f'{kind}.{name}'), None):
                    raise ValueError(f'{secret} is an !ENC value; put it into secrets and write '
                                     f'SECRET[{BACKEND}.<name>] in its place')

        if self.ensure != 'absent':
            if not _declared(self.sources):
                raise ValueError('no source is declared; vector refuses to start without one')

            if not _declared(self.sinks):
                raise ValueError('no sink is declared; vector refuses to start without one')

        return self

    @property
    def main_file(self) -> str:
        return f'{self.config_dir}/vector.yaml'

    @property
    def examples_dir(self) -> str:
        return f'{self.config_dir}/examples'

    @property
    def secrets_dir(self) -> str:
        return f'{self.config_dir}/secrets'

    @property
    def dropin_dir(self) -> str:
        return f'{self.unit_dir}/{self.service}.service.d'

    @property
    def dropin_file(self) -> str:
        return f'{self.dropin_dir}/override.conf'

    @property
    def package_spec(self) -> str:
        return self.package if self.ensure in ('present', 'absent') else f'{self.package}-{self.ensure}'

    def kind_dir(self, kind: str) -> str:
        return f'{self.config_dir}/{kind}'

    def component_file(self, kind: str, name: str) -> str:
        return f'{self.kind_dir(kind)}/{name}.yaml'

    def secret_file(self, name: str) -> str:
        return f'{self.secrets_dir}/{name}'

    def inputs(self, kind: str) -> list[str]:
        """The puppet module's wiring: transforms read every source, sinks every
        transform, or every source when there is none."""
        if kind == 'transforms' or (kind == 'sinks' and not _declared(self.transforms)):
            return _declared(self.sources)

        if kind == 'sinks':
            return _declared(self.transforms)

        return []


def _declared(components: dict) -> list[str]:
    return sorted(name for name, component in components.items() if component is not None)


def _secrets(data, path: str):
    if isinstance(data, Secret):
        yield path

    elif isinstance(data, dict):
        for key, value in data.items():
            yield from _secrets(value, f'{path}.{key}')

    elif isinstance(data, list):
        for index, value in enumerate(data):
            yield from _secrets(value, f'{path}[{index}]')
