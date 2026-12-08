"""Reports whether the binary is there, what else sits in conf.d, and the state
of the service.

The digests of the binary's version stamp, the unit, config.toml and every
plugin file are recorded by the runner from files(); config.toml may carry
keys, so only its digest ever leaves the host."""

import os

from suil.sdk import Facter


def systemctl(verb, service):
    return Facter.run(['systemctl', verb, service])[1] in ('active', 'enabled', 'enabled-runtime')


def unmanaged(conf_dir, plugins):
    """Every entry of conf_dir catpaw would read that no layer declares; a
    directory is reported with a trailing slash."""
    if not os.path.isdir(conf_dir):
        return []

    found = []

    for entry in sorted(os.listdir(conf_dir)):
        path = os.path.join(conf_dir, entry)
        name = entry[len('p.'):] if entry.startswith('p.') else None

        # A plugin set to null is the module's to remove, through its files().
        if name in plugins and os.path.isdir(path):
            found += [os.path.join(path, item) + ('/' if os.path.isdir(os.path.join(path, item)) else '')
                      for item in sorted(os.listdir(path)) if item != 'suil.toml']
        elif entry != 'config.toml':
            found.append(path + ('/' if os.path.isdir(path) else ''))

    return found


class CatpawFacter(Facter):

    def collect(self) -> dict:
        install_dir = self.config.get('install_dir') or '/opt/catpaw'

        return {
            'binary':    os.path.isfile(os.path.join(install_dir, 'catpaw')),
            'unmanaged': (unmanaged(os.path.join(install_dir, 'conf.d'), self.config.get('plugins') or {})
                          if self.config.get('purge', True) else None),
            'service': {
                'running': systemctl('is-active', 'catpaw.service'),
                'enabled': systemctl('is-enabled', 'catpaw.service'),
            },
        }
