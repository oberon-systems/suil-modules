import importlib.util

from pathlib import Path

import pytest

from suil.sdk.libs.module import file_digest

MODULES_DIR = Path(__file__).resolve().parents[2]

PARAMS = {
    'net.core.somaxconn':           4096,
    'net.ipv4.ip_local_port_range': '1024   65000',
    '-net.mptcp.enabled':           0,
    'vm.swappiness':                None,
}


def config(load, suil_context, **kwargs):
    return load('sysctl', 'config').Config(suil=suil_context, **{'params': PARAMS, **kwargs})


def collector():
    spec = importlib.util.spec_from_file_location('sysctl_collector', MODULES_DIR / 'sysctl' / 'facts' / 'collector.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    return module


def test_the_file_carries_every_key_but_the_dropped_ones(load, suil_context):
    text = load('sysctl').file_text(config(load, suil_context))

    assert text.splitlines()[2:] == [
        '-net.mptcp.enabled = 0',
        'net.core.somaxconn = 4096',
        'net.ipv4.ip_local_port_range = 1024 65000',
    ]


def test_without_keys_the_file_goes(load, suil_context):
    main = load('sysctl')
    entry = config(load, suil_context, params={'vm.swappiness': None})

    assert main.Sysctl(entry).files() == {'/etc/sysctl.d/95-suil.conf': None}


def test_only_keys_without_the_dash_are_held_at_runtime(load, suil_context):
    main = load('sysctl')
    entry = config(load, suil_context)

    assert main.Sysctl(entry).expected() == {
        'files':  {'/etc/sysctl.d/95-suil.conf': file_digest(main.file_text(entry))},
        'values': {'net.core.somaxconn': '4096', 'net.ipv4.ip_local_port_range': '1024 65000'},
    }


def test_a_list_value_is_one_line(load, suil_context):
    entry = config(load, suil_context, params={'net.ipv4.tcp_rmem': [4096, 131072, 6291456]})

    assert entry.required == {'net.ipv4.tcp_rmem': '4096 131072 6291456'}


@pytest.mark.parametrize('params', [
    {'not a key': 1},
    {'somaxconn': 1},
    {'net.core.somaxconn': 1, '-net.core.somaxconn': 1},
    {'net.core.somaxconn': ''},
    {'kernel.core_pattern': 'one\ntwo'},
])
def test_what_a_sysctl_d_file_cannot_hold_is_refused(load, suil_context, params):
    with pytest.raises(ValueError):
        config(load, suil_context, params=params)


def test_a_key_with_a_dotted_part_takes_slashes(load, suil_context):
    entry = config(load, suil_context, params={'net/ipv4/conf/eth0.100/rp_filter': 2})

    assert entry.required == {'net/ipv4/conf/eth0.100/rp_filter': '2'}


def test_check_names_drift_a_missing_key_and_an_override(load, suil_context):
    main = load('sysctl')
    problems = main.Sysctl(config(load, suil_context)).check({
        'values':     {'net.core.somaxconn': '128', 'net.ipv4.ip_local_port_range': None},
        'overridden': {'net.core.somaxconn': '/etc/sysctl.d/99-sysctl.conf'},
    })

    assert problems == [
        "net.core.somaxconn is '128' at runtime, not '4096'",
        'net.ipv4.ip_local_port_range is not in /proc/sys',
        'net.core.somaxconn is set again by /etc/sysctl.d/99-sysctl.conf, which is applied after '
        '/etc/sysctl.d/95-suil.conf',
    ]


def test_the_collector_reads_proc_sys_the_way_sysctl_prints_it(tmp_path):
    module = collector()
    (tmp_path / 'net' / 'ipv4').mkdir(parents=True)
    (tmp_path / 'net' / 'ipv4' / 'ip_local_port_range').write_text('1024\t65000\n')
    (tmp_path / 'net' / 'ipv4' / 'conf' / 'eth0.100').mkdir(parents=True)
    (tmp_path / 'net' / 'ipv4' / 'conf' / 'eth0.100' / 'rp_filter').write_text('2\n')

    assert module.live('net.ipv4.ip_local_port_range', str(tmp_path)) == '1024 65000'
    assert module.live('net/ipv4/conf/eth0.100/rp_filter', str(tmp_path)) == '2'
    assert module.live('net.mptcp.enabled', str(tmp_path)) is None


def test_the_collector_finds_a_later_file_setting_the_same_key(tmp_path):
    module = collector()
    etc, lib = tmp_path / 'etc', tmp_path / 'lib'
    etc.mkdir()
    lib.mkdir()
    (etc / '95-suil.conf').write_text('net.core.somaxconn = 4096\n')
    (etc / '90-docker.conf').write_text('net.core.somaxconn = 1\n')
    (etc / '99-sysctl.conf').write_text('# net.ipv4.ip_forward = 0\n-net/core/somaxconn=512\n')
    (lib / '99-sysctl.conf').write_text('vm.swappiness = 1\n')
    (lib / '99-zz.conf').write_text('vm.swappiness = 10\n')

    found = module.overridden(str(etc / '95-suil.conf'), ['net.core.somaxconn', 'net.ipv4.ip_forward',
                                                          'vm.swappiness'], (str(etc), str(lib)))

    assert found == {'net.core.somaxconn': str(etc / '99-sysctl.conf'), 'vm.swappiness': str(lib / '99-zz.conf')}
