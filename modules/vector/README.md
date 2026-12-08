# vector

Installs [vector](https://vector.dev/) from its rpm repository, owns
`/etc/vector`, and writes one file per declared source, transform and sink.
The module manages vector itself; what flows through it is site data.

- [Why the module exists](#why-the-module-exists)
- [Install](#install)
- [Config](#config)
- [Components and their inputs](#components-and-their-inputs)
- [Secrets](#secrets)
- [Validation and facts](#validation-and-facts)

## Why the module exists

A host that ships logs, events or metrics somewhere needs one router with a
checked config. The module is a port of the puppet `vector` module: the same
directory layout, the same service limits and the same default wiring of
inputs. The difference is where a component lives: puppet ships each one as a
file inside the module, here the site data carries it whole, as `nginx`
carries its servers.

## Install

vector comes out of its own repository, which the `repos` module declares;
`requires.yaml` names `repos`, so it runs first:

```yaml
repos:
  list:
    vector:
      baseurl: https://yum.vector.dev/stable/vector-0/$basearch/
      gpgkey:
        - https://keys.datadoghq.com/DATADOG_RPM_KEY_CURRENT.public
        - https://keys.datadoghq.com/DATADOG_RPM_KEY_B01082D3.public
```

What the package brings, read from `vector-0.63.0-1.x86_64.rpm`:

- the unit `vector.service` runs as `vector`, reads `EnvironmentFile=-/etc/default/vector`,
  validates before every start and reload, and reloads with `SIGHUP`;
- its scriptlet creates the `vector` user and adds it to `systemd-journal`, so a
  `journald` source works as is;
- `/etc/vector/vector.yaml` and `/etc/vector/examples/` are its config files.
  The module replaces the first and removes the second, so the directory holds
  only what the layers declare.

## Config

```yaml
vector:
  ensure: 0.63.0

  secrets:
    tg_token: !ENC[...]

  sources:
    journal:
      type:          journald
      include_units: [sshd.service]

  sinks:
    alerts:
      type: http
      uri:  https://api.example.com/botSECRET[suil.tg_token]/sendMessage
      encoding:
        codec: json
```

| Key | Default | What it does |
| --- | ------- | ------------ |
| `ensure` | `present` | `present`, `absent`, or a version; a version pins `vector-<version>`, any release |
| `manage_service` | `true` | Start and enable vector, reload it on a changed component |
| `purge` | `true` | Remove every file in `/etc/vector` no layer declares |
| `cpu_quota` | `5%` | `CPUQuota=` of the drop-in; `null` leaves it out |
| `max_memory` | `2G` | `MemoryMax=` of the drop-in; `null` leaves it out |
| `log_level` | `error` | `VECTOR_LOG` |
| `api_address` | `127.0.0.1:8686` | The API listener in `vector.yaml`; `null` turns the API off |
| `data_dir` | `/var/lib/vector` | `data_dir` in `vector.yaml`, created for `vector` |
| `secrets` | `{}` | `<name>: <value>` becomes `secrets/<name>`, read as `SECRET[suil.<name>]`; `null` removes it |
| `env` | `{}` | Extra lines of `/etc/default/vector`, for what a component reads from its environment |
| `sources` | `{}` | `<name>: <mapping>` becomes `sources/<name>.yaml`; `null` removes the file |
| `transforms` | `{}` | The same, under `transforms/` |
| `sinks` | `{}` | The same, under `sinks/` |

`package`, `service`, `user`, `group`, `binary`, `config_dir`, `env_file` and
`unit_dir` come from the OS layer, `data/os/<family>/<release>.yaml`.

Nothing flows by default: a host with the module declares at least one source
and one sink, or the config is refused, because vector will not start without
them. `api_address` refuses a wildcard: the API shows the whole topology.

## Components and their inputs

A component is the mapping vector documents for its `type`, written as YAML
into `<kind>/<name>.yaml`. vector reads `/etc/vector` as a directory
(`VECTOR_CONFIG_DIR`), so the file name is the component id. An id is
`[A-Za-z0-9_-]` and unique across the three kinds.

A component that does not set `inputs` gets the puppet module's wiring:

```text
sources ---> every transform ---> every sink
sources ------------------------> every sink    (when there is no transform)
```

A chain, a fan-out or a route is written with explicit `inputs`, and those win.

## Secrets

vector 0.63 does not fill `${VAR}` into its config: interpolation is off unless
`VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION` is set (`src/cli.rs` at
`v0.63.0`). A secret therefore goes through vector's own `directory` secret
backend:

```yaml
# vector.yaml, written by the module once a secret is declared
secret:
  suil:
    type: directory
    path: /etc/vector/secrets
```

Each entry of `secrets` is the file `/etc/vector/secrets/<name>`, `root:vector`
with mode `640`, in a directory with mode `750`. A component refers to it as
`SECRET[suil.<name>]`, and vector reads it when it loads the config, so a
changed secret only reloads vector. vector reads the root of `/etc/vector`
without descending, so `secrets/` is never taken for config.

An `!ENC` value anywhere inside a component is refused, with its path and
without its value, because component files are world-readable. `env` is
written to `/etc/default/vector` with mode `600`, each value in double quotes;
it may hold a secret too, for a component that reads one from its environment,
such as `AWS_SECRET_ACCESS_KEY`.

The module writes `VECTOR_CONFIG_DIR` and `VECTOR_LOG` itself, and refuses
`VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION`: it would bring `${VAR}` back
past both the secrets and the validation.

## Validation and facts

Before anything is written, the module joins `vector.yaml` and every component
into one candidate and lets the host judge it:

```text
/usr/bin/vector validate --no-environment --config-yaml <candidate>
```

The staged file has no extension, so its format is named. `--no-environment`
skips health checks, so nothing is contacted, and without `--resolve-secrets`
`SECRET[...]` stays a placeholder, so no secret is read. A host without the
binary, or a run that changes the package, skips the check: the old binary
cannot judge a config for the new one, and the unit validates on the restart.

The collector reports the installed version, the entries of `/etc/vector` no
layer declares (a directory with a trailing slash), and the service state. The
runner records the digests of the files from `files()`; the env file leaves the
host only as a digest.

A changed component, secret or `vector.yaml` reloads vector. A changed env file, a
changed drop-in, or a package that was missing or off its pin restarts it.
