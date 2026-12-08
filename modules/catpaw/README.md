# catpaw

Installs [catpaw](https://github.com/cprobe/catpaw), a probe agent that raises
events about the host it runs on, writes its `config.toml` and one file per
declared plugin, and keeps it running under systemd.

- [Why the module exists](#why-the-module-exists)
- [Install](#install)
- [Config](#config)
- [Plugins](#plugins)
- [What is never rendered](#what-is-never-rendered)
- [Facts and service](#facts-and-service)

## Why the module exists

A host needs to say when its load, memory, disks or services go wrong. catpaw
does the checking and sends each event to a notifier. Where the events go
(a `webapi` endpoint such as a local [vector](../vector/README.md), PagerDuty,
FlashDuty) is site data; the module only manages catpaw.

## Install

catpaw has no package. The release archive is downloaded and checked against
`sha256` on the control machine, as the `xray` module does, and only the binary
is put on the host:

```text
/opt/catpaw/catpaw            the binary, 755
/opt/catpaw/version           the installed release tag
/opt/catpaw/conf.d/           700, every file 600
/opt/catpaw/state.d/          catpaw's own, next to conf.d
/etc/systemd/system/catpaw.service
```

The unit follows the upstream `docs/deployment.md`: it runs as root, because the
probes read every mount, the journal and `/proc`, and starts
`catpaw -configs /opt/catpaw/conf.d run`. The archive's own `conf.d` samples are
not installed: 12 of them turn AI diagnosis on.

Only the `linux-amd64` archive is wired: `asset` in the OS layer and the default
`sha256` both name it. An arm64 host needs both overridden.

What release `v0.24.0` holds, read from `catpaw-v0.24.0-linux-amd64.tar.gz`:
the binary, `LICENSE`, `README.md` and `conf.d/` with 33 plugin samples. Its
`checksums.txt` has the `sha256sum` format.

## Config

```yaml
catpaw:
  labels:
    env: production

  notify:
    webapi:
      url:     http://127.0.0.1:9601/catpaw
      headers:
        Authorization: !ENC[...]

  plugins:
    systemd:
      instances:
        - units: [sshd, nginx]
          state: {severity: Critical}
    mem: null
```

| Key | Default | What it does |
| --- | ------- | ------------ |
| `version` | `v0.24.0` | The release tag |
| `sha256` | the `v0.24.0` amd64 archive | Checked before the binary is used; empty only warns |
| `manage_service` | `true` | Start and enable catpaw, reload or restart it on a change |
| `purge` | `true` | Remove every file and `p.*` in `conf.d` no layer declares |
| `interval` | `30s` | `[global] interval`, a Go duration |
| `log_level` | `info` | `[log] level` |
| `labels` | `from_hostname`, `from_hostip` | `[global.labels]`; catpaw fills in `${HOSTNAME}` and `${IP}` itself |
| `notify` | console off | `[notify.<name>]`, one of `console`, `flashduty`, `pagerduty`, `webapi` |
| `plugins` | `cpu`, `mem`, `disk`, `systemd` | `<name>: <table>` becomes `p.<name>/suil.toml`; `null` removes the plugin |

`asset`, the archive name with `{version}`, comes from the OS layer,
`data/os/<family>/<release>.yaml`.

An `!ENC` value may sit anywhere in `notify` and `plugins`. It stays a secret in
the config and the facts, and on the host it lands only in `conf.d`, whose files
are mode `600`.

## Plugins

A plugin is the table catpaw documents in its sample `conf.d/p.<name>/<name>.toml`,
written as YAML: `instances` is a list of tables, and `partials` is allowed where
the plugin has them. The module writes it with its own TOML writer,
`code/toml.py`, because `tomli_w` is not in the suil environment.

The defaults, from the upstream samples with lower disk thresholds:

| Plugin | Checks |
| ------ | ------ |
| `cpu` | load average per core, warn 3, critical 5, for 120 s; CPU usage is off |
| `mem` | memory 85 / 90 %, swap 10 / 30 %, for 60 s |
| `disk` | space 85 / 95 %, inodes 90 / 99 %, without pseudo filesystems |
| `systemd` | `sshd` is active |

A layer replaces `instances` of a plugin as a whole, and `null` drops the plugin.

## What is never rendered

- `[ai]`: `config.toml` is built from `global`, `log` and `notify` alone.
- `[server]`: the remote control of catpaw, for the same reason.
- `diagnose` anywhere in a plugin: the config is refused with its path.

## Facts and service

The collector reports whether the binary is there, the entries of `conf.d` no
layer declares (a directory with a trailing slash) and the service state. A
missing binary is installed again, even when the version stamp is current. The runner records the digests of
the version stamp, the unit, `config.toml` and every plugin file.

A written plugin reloads catpaw with `SIGHUP`, which picks up changed and new
plugins. A removed plugin, a purge, a changed `config.toml`, a changed unit or a
new release restarts it. catpaw has no config check of its own (`selftest`
tests the diagnosis tools), so a bad table shows up as a failed start.
