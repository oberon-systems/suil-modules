# sysctl

Sets kernel parameters at runtime and keeps them across a reboot: every
declared key goes into one `sysctl.d` file, and that file is applied with
`sysctl -p` whenever it or a live value differs.

- [Why the module exists](#why-the-module-exists)
- [Config](#config)
- [Runtime and reboot](#runtime-and-reboot)
- [A key the kernel may lack](#a-key-the-kernel-may-lack)
- [Facts and checks](#facts-and-checks)

## Why the module exists

A host tuned for its role needs its kernel parameters set now and after the
next boot, from data. The module is a port of the puppet `sysctl` module: a
hash of `key: value` merged across the layers, applied at runtime and saved.
Puppet edits `/etc/sysctl.conf` key by key with augeas; here the module owns
one file of its own, so nothing else in `/etc/sysctl.conf` or `sysctl.d` is
touched.

## Config

```yaml
sysctl:
  params:
    net.core.somaxconn:               4096
    net.ipv4.ip_local_port_range:     1024 65000
    net.ipv4.tcp_rmem:                [4096, 131072, 6291456]
    net/ipv4/conf/eth0.100/rp_filter: 2
    -net.mptcp.enabled:               0
    vm.swappiness:                    null
```

| Key | Default | What it does |
| --- | ------- | ------------ |
| `file` | `/etc/sysctl.d/95-suil.conf` | The module's own file; it is removed when no key is left |
| `params` | `{}` | `key: value`, one line of the file each; `null` drops a key a lower layer set |

A key is dotted, or slashed when one of its parts holds a dot, as an interface
`eth0.100` does. A value is a number, a string, or a list that becomes one
space-separated line. Write it as `/proc/sys` prints it: the module compares
the live value with the declared one, whitespace collapsed, so `BBR` for a
kernel that prints `bbr` is reported as drift on every run.

## Runtime and reboot

```text
data -> /etc/sysctl.d/95-suil.conf -> sysctl -q -p <file>   (now)
                                   -> systemd-sysctl         (every boot)
```

The file is written first and then applied in one pass, so runtime and the
next boot read the same lines. It is applied when the file changed, or when a
key holds another value at runtime than the file says.

systemd-sysctl applies every `sysctl.d` file in the order of its name, so a
later file wins a key both set. `95-suil.conf` comes after `90-docker.conf` and
`90-amneziawg.conf`, which turn `net.ipv4.ip_forward` on for their modules,
and before `99-sysctl.conf`, the link to `/etc/sysctl.conf`. Declaring a key
another module needs, with another value, makes the two fight: this module
wins at the next boot, the other one on its next run.

## A key the kernel may lack

A key written with a leading `-` is optional, in the syntax both
[procps-ng](https://gitlab.com/procps-ng/procps) `sysctl -p` (`sysctl.conf(5)`)
and systemd-sysctl (`sysctl.d(5)`) read: a failure to set it is ignored. It stays in the
file and is applied, but is never held at runtime. It is the general form of
the puppet module's `mptcp_enabled`, which touched `net.mptcp.enabled` only on a
kernel that has it.

A key without the `-` that is missing from `/proc/sys` stops the run before
anything is written, with the keys named.

## Facts and checks

The collector reports the live value of every declared key, read from
`/proc/sys` (`null` for a key the kernel lacks), and every declared key that a
`sysctl.d` file applied after the module's own sets again, searched the way
systemd-sysctl does: `/etc`, `/run`, `/usr/local/lib`, `/usr/lib`, a name in an
earlier directory hiding the same name in a later one. The runner records the
digest of the module's file.

`check` names a required key that is missing or holds another value, and every
key a later file overrides.
