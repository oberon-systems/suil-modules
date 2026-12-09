"""Reports the live value of every declared key, and which of them a sysctl.d
file applied after the module's own sets again.

The digest of the module's file is recorded by the runner from files()."""

import glob
import os

from suil.sdk import Facter

# systemd-sysctl's search path: a name in an earlier directory hides the same name in a later one.
DIRS = ('/etc/sysctl.d', '/run/sysctl.d', '/usr/local/lib/sysctl.d', '/usr/lib/sysctl.d')


def canonical(key):
    return key.lstrip('-').replace('/', '.')


def live(key, root='/proc/sys'):
    """The value as sysctl prints it, whitespace collapsed; None when the kernel has no such key."""
    path = os.path.join(root, key if '/' in key else key.replace('.', '/'))

    try:
        with open(path) as stream:
            return ' '.join(stream.read().split())
    except (OSError, UnicodeDecodeError):
        return None


def overridden(own, keys, dirs=DIRS):
    """The keys a file applied after `own` sets again, each with that file."""
    found = {}

    for directory in dirs:
        for path in glob.glob(os.path.join(directory, '*.conf')):
            found.setdefault(os.path.basename(path), path)

    wanted = {canonical(key): key for key in keys}
    later = {}

    for base in sorted(found):
        if base <= os.path.basename(own) or found[base] == own:
            continue

        try:
            with open(found[base]) as stream:
                lines = stream.read().splitlines()
        except OSError:
            continue

        for line in lines:
            key = canonical(line.split('=', 1)[0].strip()) if '=' in line else None

            if key in wanted and not line.lstrip().startswith(('#', ';')):
                later[wanted[key]] = found[base]

    return later


class SysctlFacter(Facter):

    def collect(self) -> dict:
        params = self.config.get('params') or {}
        own = self.config.get('file') or '/etc/sysctl.d/95-suil.conf'
        keys = [key.lstrip('-') for key, value in params.items() if value is not None]

        return {
            'values':     {key: live(key) for key in keys},
            'overridden': overridden(own, keys),
        }
