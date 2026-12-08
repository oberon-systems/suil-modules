import shlex
from io import StringIO

import yaml

from pyinfra import host
from pyinfra.operations import dnf, files, systemd

from suil.sdk import Module

from .config import BACKEND, KINDS, Config


def header(config: Config) -> str:
    return f'# Managed by suil, module `vector`, on {config.suil.node}.\n'


class Dumper(yaml.SafeDumper):
    pass


def _string(dumper: yaml.SafeDumper, value: str) -> yaml.Node:
    # A VRL program stays readable on the host as a | block instead of one escaped line.
    return dumper.represent_scalar('tag:yaml.org,2002:str', value, style='|' if '\n' in value else None)


Dumper.add_representer(str, _string)


def dump(data: dict) -> str:
    return yaml.dump(data, Dumper=Dumper, sort_keys=False, default_flow_style=False, allow_unicode=True)


def main_data(config: Config) -> dict:
    data = {'data_dir': config.data_dir}

    if config.api_address:
        data['api'] = {'enabled': True, 'address': config.api_address}

    if any(value is not None for value in config.secrets.values()):
        data['secret'] = {BACKEND: {'type': 'directory', 'path': config.secrets_dir}}

    return data


def component_data(config: Config, kind: str, name: str) -> dict:
    component = dict(getattr(config, kind)[name])

    if kind != 'sources' and 'inputs' not in component:
        component['inputs'] = config.inputs(kind)

    return component


def main_text(config: Config) -> str:
    return header(config) + dump(main_data(config))


def component_text(config: Config, kind: str, name: str) -> str | None:
    if getattr(config, kind)[name] is None:
        return None

    return header(config) + dump(component_data(config, kind, name))


def env_text(config: Config) -> str:
    lines = [f'VECTOR_CONFIG_DIR={config.config_dir}', f'VECTOR_LOG={config.log_level}']
    lines += [f'{key}={_quote(value)}' for key, value in sorted(config.env.items())]

    return header(config) + '\n'.join(lines) + '\n'


def dropin_text(config: Config) -> str | None:
    lines = []

    if config.cpu_quota:
        lines.append(f'CPUQuota={config.cpu_quota}')

    if config.max_memory:
        lines.append(f'MemoryMax={config.max_memory}')

    return header(config) + '[Service]\n' + '\n'.join(lines) + '\n' if lines else None


def candidate(config: Config) -> str:
    """Every file of config_dir in one, as vector reads the directory, so one
    `vector validate` judges the whole set."""
    data = main_data(config)

    for kind in KINDS:
        components = {name: component_data(config, kind, name)
                      for name, component in sorted(getattr(config, kind).items()) if component is not None}

        if components:
            data[kind] = components

    return dump(data)


def checker(config: Config) -> str:
    """The staged file has no extension, so its format is named; without
    --resolve-secrets SECRET[...] stays a placeholder and no value is needed."""
    return f'{shlex.quote(config.binary)} validate --no-environment --config-yaml %s'


class Vector(Module[Config]):

    def files(self) -> dict[str, str | bytes | None]:
        if self.config.ensure == 'absent':
            return {}

        found = {
            self.config.main_file:   main_text(self.config),
            self.config.env_file:    env_text(self.config),
            self.config.dropin_file: dropin_text(self.config),
        }

        for kind in KINDS:
            found.update({self.config.component_file(kind, name): component_text(self.config, kind, name)
                          for name in getattr(self.config, kind)})

        found.update({self.config.secret_file(name): value for name, value in self.config.secrets.items()})

        return found

    def deploy(self, facts: dict, force: bool) -> None:
        scope = None if force else self.diff_configs(self.expected(), facts)

        if scope == {}:
            return

        if self.config.ensure == 'absent':
            dnf.packages(name=f'Remove {self.config.package}', packages=[self.config.package], present=False)
            return

        fresh = _stale(self.config, facts.get('package'))

        if self.diff_touches(scope, 'package'):
            dnf.packages(
                name=f'Install {self.config.package_spec}',
                packages=[self.config.package_spec],
                present=True,
                # Cached metadata does not know a freshly published pin until it expires.
                clean=fresh,
            )

        touched = any(self.diff_touches(scope, key) for key in ('files', 'unmanaged'))

        # No binary, or one about to be replaced, cannot judge the new set: ExecStartPre does on the restart.
        if touched and facts.get('binary') and not fresh:
            self.validate_file(host, candidate(self.config), checker(self.config))

        files.directory(name=f'Ensure {self.config.data_dir} exists', path=self.config.data_dir,
                        user=self.config.user, group=self.config.group)

        restart = fresh
        restart |= self._put(self.config.env_file, env_text(self.config), 'Write the environment', facts,
                             force, mode='600')
        restart |= self._dropin(facts, force)

        reload = self._secrets(facts, force)
        reload |= self._put(self.config.main_file, main_text(self.config), 'Write vector.yaml', facts, force)
        reload |= self._components(facts, force)

        # The package that was just installed brought examples/, which vector would read as config.
        if fresh:
            files.directory(name='Remove the packaged examples', path=self.config.examples_dir, present=False)

        if self.config.purge:
            reload |= _purge(facts.get('unmanaged') or [])

        if self.config.manage_service and (restart or reload or self.diff_touches(scope, 'service')):
            systemd.service(
                name=f'Ensure {self.config.service} is up',
                service=self.config.service,
                running=True,
                enabled=True,
                restarted=restart,
                reloaded=reload and not restart,
            )

    def check(self, facts: dict) -> list[str]:
        if self.config.ensure == 'absent':
            return []

        if self.config.manage_service and (facts.get('service') or {}).get('running') is not True:
            return [f'{self.config.service} is not running']

        return []

    def expected(self) -> dict:
        if self.config.ensure == 'absent':
            return {'package': 'absent'}

        return {
            'package':   self.config.ensure,
            'files':     {path: self.file_digest(content) for path, content in self.files().items()},
            'unmanaged': [] if self.config.purge else None,
            'service': {
                'running': self.config.manage_service,
                'enabled': self.config.manage_service,
            },
        }

    def _components(self, facts: dict, force: bool) -> bool:
        changed = False

        for kind in KINDS:
            components = getattr(self.config, kind)

            if any(component is not None for component in components.values()):
                files.directory(name=f'Ensure {self.config.kind_dir(kind)} exists', path=self.config.kind_dir(kind),
                                user='root', group='root', mode='755')

            for name in sorted(components):
                path = self.config.component_file(kind, name)
                content = component_text(self.config, kind, name)

                if content is not None:
                    changed |= self._put(path, content, f'Write {kind} {name}', facts, force)
                elif self.file_needs_write(facts, path, None):
                    files.file(name=f'Remove {kind} {name}', path=path, present=False)
                    changed = True

        return changed

    def _secrets(self, facts: dict, force: bool) -> bool:
        """Read by vector through its group; a reload resolves SECRET[...] again."""
        changed = False

        if any(value is not None for value in self.config.secrets.values()):
            files.directory(name=f'Ensure {self.config.secrets_dir} exists', path=self.config.secrets_dir,
                            user='root', group=self.config.group, mode='750')

        for name, value in sorted(self.config.secrets.items()):
            path = self.config.secret_file(name)

            if value is not None:
                changed |= self._put(path, value, f'Write secret {name}', facts, force, mode='640',
                                     group=self.config.group)
            elif self.file_needs_write(facts, path, None):
                files.file(name=f'Remove secret {name}', path=path, present=False)
                changed = True

        return changed

    def _dropin(self, facts: dict, force: bool) -> bool:
        content = dropin_text(self.config)
        changed = self.file_needs_write(facts, self.config.dropin_file, content)

        if not self.file_needs_write(facts, self.config.dropin_file, content, force):
            return False

        if content is None:
            files.directory(name='Remove the vector drop-in', path=self.config.dropin_dir, present=False)
        else:
            files.directory(name='Ensure the vector drop-in directory', path=self.config.dropin_dir,
                            user='root', group='root', mode='755')
            files.put(name='Write the vector drop-in', src=StringIO(content), dest=self.config.dropin_file,
                      user='root', group='root', mode='644')

        if changed:
            systemd.daemon_reload(name='Reload systemd')

        return changed

    def _put(self, path: str, content: str, name: str, facts: dict, force: bool, mode: str = '644',
             group: str = 'root') -> bool:
        changed = self.file_needs_write(facts, path, content)

        if self.file_needs_write(facts, path, content, force):
            files.put(name=name, src=StringIO(content), dest=path, user='root', group=group, mode=mode)

        return changed


def _quote(value: str) -> str:
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _stale(config: Config, reported: str | None) -> bool:
    return reported != config.ensure


def _purge(unmanaged: list) -> bool:
    for path in sorted(unmanaged):
        if path.endswith('/'):
            files.directory(name=f'Remove unmanaged {path}', path=path.rstrip('/'), present=False)
        else:
            files.file(name=f'Remove unmanaged {path}', path=path, present=False)

    return bool(unmanaged)
