import shlex
from io import StringIO

from pyinfra.operations import files, server

from suil.sdk import Module, ModuleError

from .config import Config


def file_text(config: Config) -> str | None:
    if not config.declared:
        return None

    lines = [f'{key} = {value}' for key, value in config.declared.items()]

    return (f'# Managed by suil, module `sysctl`, on {config.suil.node}.\n'
            '# Local edits are lost on the next run.\n' + '\n'.join(lines) + '\n')


class Sysctl(Module[Config]):

    def files(self) -> dict[str, str | bytes | None]:
        return {self.config.file: file_text(self.config)}

    def deploy(self, facts: dict, force: bool) -> None:
        scope = None if force else self.diff_configs(self.expected(), facts)

        if scope == {}:
            return

        live = facts.get('values') or {}

        if missing := sorted(key for key in self.config.required if live.get(key) is None):
            raise ModuleError(f'{self.config.suil.node}: {", ".join(missing)} not in /proc/sys on this kernel; '
                              'a key it may lack is written with a leading -')

        content = file_text(self.config)
        written = self.file_needs_write(facts, self.config.file, content)

        if self.file_needs_write(facts, self.config.file, content, force):
            if content is None:
                files.file(name=f'Remove {self.config.file}', path=self.config.file, present=False)
            else:
                files.put(name=f'Write {self.config.file}', src=StringIO(content), dest=self.config.file,
                          user='root', group='root', mode='644')

        # One pass over the whole file: a - line that fails is skipped, any other failure fails the run.
        if content is not None and (force or written or self.diff_touches(scope, 'values')):
            server.shell(name=f'Apply {self.config.file}',
                         commands=[f'sysctl -q -p {shlex.quote(self.config.file)}'])

    def check(self, facts: dict) -> list[str]:
        live = facts.get('values') or {}
        problems = [f'{key} is not in /proc/sys' if live.get(key) is None
                    else f'{key} is {live[key]!r} at runtime, not {value!r}'
                    for key, value in self.config.required.items() if live.get(key) != value]

        problems += [f'{key} is set again by {path}, which is applied after {self.config.file}'
                     for key, path in sorted((facts.get('overridden') or {}).items())]

        return problems

    def expected(self) -> dict:
        return {
            'files':  {self.config.file: self.file_digest(file_text(self.config))},
            'values': self.config.required,
        }
