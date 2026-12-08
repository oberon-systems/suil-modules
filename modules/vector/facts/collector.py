"""Reports the installed vector, what else sits in its config directory, and
the state of the service.

The digests of the files the module writes are recorded by the runner from
files(); the env file carries tokens, so only its digest ever leaves the host."""

import os

from suil.sdk import Facter

# secrets/ holds a bare file per name, the others <name>.yaml.
OWNED = {'sources': '{}.yaml', 'transforms': '{}.yaml', 'sinks': '{}.yaml', 'secrets': '{}'}


def systemctl(verb, service):
    return Facter.run(['systemctl', verb, service])[1] in ('active', 'enabled', 'enabled-runtime')


def installed(package, ensure):
    status, version = Facter.run(['rpm', '-q', '--qf', '%{VERSION}-%{RELEASE}', package])

    if status != 0:
        return 'absent'

    if ensure in ('present', 'absent'):
        return 'present'

    # A pin without a release matches any release, so only the version is reported.
    return version if '-' in ensure else version.split('-', 1)[0]


def unmanaged(config_dir, config):
    """Every entry of config_dir vector would read that no layer declares; a
    directory is reported with a trailing slash."""
    if not os.path.isdir(config_dir):
        return []

    found = []

    for entry in sorted(os.listdir(config_dir)):
        path = os.path.join(config_dir, entry)

        if entry in OWNED and os.path.isdir(path):
            # A component set to null is the module's to remove, through its files().
            keep = {OWNED[entry].format(name) for name in (config.get(entry) or {})}
            found += [os.path.join(path, name) + ('/' if os.path.isdir(os.path.join(path, name)) else '')
                      for name in sorted(os.listdir(path)) if name not in keep]
        elif entry != 'vector.yaml':
            found.append(path + ('/' if os.path.isdir(path) else ''))

    return found


class VectorFacter(Facter):

    def collect(self) -> dict:
        package = self.config.get('package') or 'vector'
        ensure = self.config.get('ensure') or 'present'

        if ensure == 'absent':
            return {'package': installed(package, ensure)}

        config_dir = self.config.get('config_dir') or '/etc/vector'
        binary = self.config.get('binary') or '/usr/bin/vector'
        service = self.config.get('service') or 'vector'

        return {
            'package':   installed(package, ensure),
            'unmanaged': unmanaged(config_dir, self.config) if self.config.get('purge', True) else None,
            'binary':    os.path.isfile(binary),
            'service': {
                'running': systemctl('is-active', service),
                'enabled': systemctl('is-enabled', service),
            },
        }
