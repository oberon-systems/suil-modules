from io import BytesIO, StringIO
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from pyinfra import logger
from pyinfra.operations import files, systemd

from suil.sdk import Module

from . import toml
from .config import Config
from .release import fetch_binary

TEMPLATES = Path(__file__).resolve().parent.parent / 'templates'


def render(config: Config, template: str) -> str:
    environment = Environment(loader=FileSystemLoader(TEMPLATES),
                              trim_blocks=True, keep_trailing_newline=True)

    return environment.get_template(template).render(config=config)


def header(config: Config) -> str:
    return f'# Managed by suil, module `catpaw`, on {config.suil.node}.\n\n'


def main_text(config: Config) -> str:
    # Built from these keys alone, so [ai] and [server] can never be rendered.
    return header(config) + toml.dumps({
        'global': {'interval': config.interval, 'labels': config.labels},
        'log':    {'level': config.log_level},
        'notify': config.notify,
    })


def plugin_text(config: Config, name: str) -> str | None:
    plugin = config.plugins[name]

    return None if plugin is None else header(config) + toml.dumps(plugin)


def stamp_text(config: Config) -> str:
    return config.version + '\n'


class Catpaw(Module[Config]):

    def files(self) -> dict[str, str | bytes | None]:
        found = {
            self.config.stamp_file: stamp_text(self.config),
            self.config.unit_file:  render(self.config, 'catpaw.service.j2'),
            self.config.main_file:  main_text(self.config),
        }

        found.update({self.config.plugin_file(name): plugin_text(self.config, name) for name in self.config.plugins})

        return found

    def deploy(self, facts: dict, force: bool) -> None:
        scope = None if force else self.diff_configs(self.expected(), facts)

        if scope == {}:
            return

        stamp = stamp_text(self.config)
        missing = facts.get('binary') is not True
        fresh = missing or self.file_needs_write(facts, self.config.stamp_file, stamp)

        files.directory(name=f'Ensure {self.config.install_dir} exists', path=self.config.install_dir,
                        user='root', group='root', mode='755')
        files.directory(name=f'Ensure {self.config.conf_dir} exists', path=self.config.conf_dir,
                        user='root', group='root', mode='700')

        if missing or self.file_needs_write(facts, self.config.stamp_file, stamp, force):
            _install(self.config)

        restart = fresh
        restart |= self._unit(facts, force)
        restart |= self._put(self.config.main_file, main_text(self.config), 'Write config.toml', facts, force)

        reload, removed = self._plugins(facts, force)

        if self.config.purge:
            removed |= _purge(facts.get('unmanaged') or [])

        restart |= removed

        if self.config.manage_service and (restart or reload or self.diff_touches(scope, 'service')):
            systemd.service(
                name=f'Ensure {self.config.unit} is up',
                service=self.config.unit,
                running=True,
                enabled=True,
                restarted=restart,
                reloaded=reload and not restart,
            )

    def check(self, facts: dict) -> list[str]:
        if self.config.manage_service and (facts.get('service') or {}).get('running') is not True:
            return [f'{self.config.unit} is not running']

        return []

    def expected(self) -> dict:
        return {
            'binary':    True,
            'files':     {path: self.file_digest(content) for path, content in self.files().items()},
            'unmanaged': [] if self.config.purge else None,
            'service': {
                'running': self.config.manage_service,
                'enabled': self.config.manage_service,
            },
        }

    def _plugins(self, facts: dict, force: bool) -> tuple[bool, bool]:
        """A written plugin is reloaded with SIGHUP; a removed one restarts catpaw,
        since a reload is only documented to pick up changed and new plugins."""
        written = removed = False

        for name in sorted(self.config.plugins):
            path = self.config.plugin_file(name)
            content = plugin_text(self.config, name)

            if content is None:
                if self.file_needs_write(facts, path, None):
                    files.directory(name=f'Remove plugin {name}', path=self.config.plugin_dir(name), present=False)
                    removed = True

                continue

            if self.file_needs_write(facts, path, content, force):
                files.directory(name=f'Ensure {self.config.plugin_dir(name)} exists',
                                path=self.config.plugin_dir(name), user='root', group='root', mode='700')

            written |= self._put(path, content, f'Write plugin {name}', facts, force)

        return written, removed

    def _unit(self, facts: dict, force: bool) -> bool:
        unit = render(self.config, 'catpaw.service.j2')
        changed = self.file_needs_write(facts, self.config.unit_file, unit)

        if self.file_needs_write(facts, self.config.unit_file, unit, force):
            files.put(name='Write catpaw.service', src=StringIO(unit), dest=self.config.unit_file,
                      user='root', group='root', mode='644')

        if changed:
            systemd.daemon_reload(name='Reload systemd')

        return changed

    def _put(self, path: str, content: str, name: str, facts: dict, force: bool) -> bool:
        changed = self.file_needs_write(facts, path, content)

        # 600: notify and plugins may carry keys and passwords.
        if self.file_needs_write(facts, path, content, force):
            files.put(name=name, src=StringIO(content), dest=path, user='root', group='root', mode='600')

        return changed


def _install(config: Config) -> None:
    if not config.sha256:
        logger.warning(f'{config.suil.node}: catpaw sha256 is empty, {config.url} is not pinned')

    binary = fetch_binary(config.url, config.member, config.sha256)

    files.put(name=f'Install catpaw {config.version}', src=BytesIO(binary), dest=config.binary,
              user='root', group='root', mode='755')

    files.put(name='Record the installed version', src=StringIO(stamp_text(config)), dest=config.stamp_file,
              user='root', group='root', mode='644')


def _purge(unmanaged: list) -> bool:
    for path in sorted(unmanaged):
        if path.endswith('/'):
            files.directory(name=f'Remove unmanaged {path}', path=path.rstrip('/'), present=False)
        else:
            files.file(name=f'Remove unmanaged {path}', path=path, present=False)

    return bool(unmanaged)
