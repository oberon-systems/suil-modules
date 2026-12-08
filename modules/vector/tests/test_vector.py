import importlib.util

from pathlib import Path

import pytest
import yaml

from suil.sdk import Secret
from suil.sdk.libs.module import file_digest
from suil.testing import get_order

MODULES_DIR = Path(__file__).resolve().parents[2]

TOKEN = 't' * 40

OS_LAYER = {
    'package':    'vector',
    'service':    'vector',
    'user':       'vector',
    'group':      'vector',
    'binary':     '/usr/bin/vector',
    'config_dir': '/etc/vector',
    'env_file':   '/etc/default/vector',
    'unit_dir':   '/etc/systemd/system',
}

SOURCES = {'journal': {'type': 'journald'}, 'probes': {'type': 'http_server', 'address': '127.0.0.1:9601'}}
SINKS = {'out': {'type': 'blackhole'}}


def config(load, suil_context, **kwargs):
    values = {'sources': SOURCES, 'sinks': SINKS, **OS_LAYER, **kwargs}

    return load('vector', 'config').Config(suil=suil_context, **values)


def component(main, entry, kind, name):
    return yaml.safe_load(main.component_text(entry, kind, name))


def test_transforms_read_every_source_and_sinks_every_transform(load, suil_context):
    main = load('vector')
    entry = config(load, suil_context, transforms={'shape': {'type': 'remap', 'source': '.x = 1'}})

    assert component(main, entry, 'transforms', 'shape')['inputs'] == ['journal', 'probes']
    assert component(main, entry, 'sinks', 'out')['inputs'] == ['shape']
    assert 'inputs' not in component(main, entry, 'sources', 'journal')


def test_sinks_read_every_source_when_there_is_no_transform(load, suil_context):
    main = load('vector')

    assert component(main, config(load, suil_context), 'sinks', 'out')['inputs'] == ['journal', 'probes']


def test_inputs_given_in_data_win(load, suil_context):
    main = load('vector')
    entry = config(load, suil_context, sinks={'out': {'type': 'blackhole', 'inputs': ['probes']}})

    assert component(main, entry, 'sinks', 'out')['inputs'] == ['probes']


def test_a_removed_component_is_neither_written_nor_wired(load, suil_context):
    main = load('vector')
    entry = config(load, suil_context, sources={**SOURCES, 'journal': None})

    assert main.Vector(entry).files()['/etc/vector/sources/journal.yaml'] is None
    assert component(main, entry, 'sinks', 'out')['inputs'] == ['probes']


def test_a_secret_is_a_file_of_the_directory_backend_only(load, suil_context):
    main = load('vector')
    entry = config(load, suil_context, secrets={'tg_token': Secret(TOKEN)},
                   sinks={'out': {'type': 'http', 'uri': 'https://api.example.com/botSECRET[suil.tg_token]/x'}})
    written = main.Vector(entry).files()

    assert written['/etc/vector/secrets/tg_token'] == TOKEN
    assert all(TOKEN not in content for path, content in written.items()
               if content and path != '/etc/vector/secrets/tg_token')
    assert yaml.safe_load(main.main_text(entry))['secret'] == {
        'suil': {'type': 'directory', 'path': '/etc/vector/secrets'},
    }
    assert TOKEN not in main.checker(entry)


def test_without_secrets_vector_yaml_declares_no_backend(load, suil_context):
    main = load('vector')
    entry = config(load, suil_context, secrets={'gone': None})

    assert 'secret' not in yaml.safe_load(main.main_text(entry))
    assert main.Vector(entry).files()['/etc/vector/secrets/gone'] is None


@pytest.mark.parametrize('secrets', [{'../evil': 'x'}, {'empty': ''}])
def test_a_secret_needs_a_file_name_and_a_value(load, suil_context, secrets):
    with pytest.raises(ValueError):
        config(load, suil_context, secrets=secrets)


def test_the_candidate_is_checked_as_yaml_without_resolving_secrets(load, suil_context):
    assert load('vector').checker(config(load, suil_context)) == \
        '/usr/bin/vector validate --no-environment --config-yaml %s'


def test_env_still_carries_variables_components_read_themselves(load, suil_context):
    main = load('vector')
    entry = config(load, suil_context, env={'AWS_SECRET_ACCESS_KEY': Secret(TOKEN), 'HTTPS_PROXY': 'http://p:3128'})
    lines = main.env_text(entry).splitlines()

    assert f'AWS_SECRET_ACCESS_KEY="{TOKEN}"' in lines
    assert 'HTTPS_PROXY="http://p:3128"' in lines


def test_a_vrl_program_is_written_as_a_block(load, suil_context):
    main = load('vector')
    program = '.host = "alpha"\n.level = "info"\n'
    entry = config(load, suil_context, transforms={'shape': {'type': 'remap', 'source': program}})
    text = main.component_text(entry, 'transforms', 'shape')

    assert 'source: |\n' in text
    assert yaml.safe_load(text)['source'] == program


def test_a_secret_inside_a_component_is_refused_without_being_echoed(load, suil_context):
    with pytest.raises(ValueError, match='sinks.out.auth.token') as error:
        config(load, suil_context, sinks={'out': {'type': 'http', 'auth': {'token': Secret(TOKEN)}}})

    assert TOKEN not in str(error.value)


def test_the_env_file_starts_with_the_modules_own_lines(load, suil_context):
    main = load('vector')
    lines = main.env_text(config(load, suil_context, log_level='info')).splitlines()

    assert lines[1:3] == ['VECTOR_CONFIG_DIR=/etc/vector', 'VECTOR_LOG=info']


@pytest.mark.parametrize('env', [{'VECTOR_LOG': 'debug'}, {'VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION': 'true'},
                                 {'lower': 'x'}, {'KEY': 'one\ntwo'}])
def test_env_refuses_what_it_cannot_carry(load, suil_context, env):
    with pytest.raises(ValueError):
        config(load, suil_context, env=env)


@pytest.mark.parametrize('extra', [
    {'transforms': {'out': {'type': 'remap'}}},
    {'sources': {**SOURCES, '../evil': {'type': 'stdin'}}},
    {'sources': {**SOURCES, 'untyped': {'address': '127.0.0.1:1'}}},
])
def test_component_ids_and_types_are_checked(load, suil_context, extra):
    with pytest.raises(ValueError):
        config(load, suil_context, **extra)


def test_a_pipeline_needs_a_source_and_a_sink(load, suil_context):
    with pytest.raises(ValueError, match='no source'):
        config(load, suil_context, sources={})

    with pytest.raises(ValueError, match='no sink'):
        config(load, suil_context, sinks={'out': None})

    assert config(load, suil_context, ensure='absent', sources={}, sinks={}).ensure == 'absent'


@pytest.mark.parametrize('address', ['0.0.0.0:8686', '[::]:8686', ':8686', '127.0.0.1'])
def test_the_api_never_listens_everywhere(load, suil_context, address):
    with pytest.raises(ValueError):
        config(load, suil_context, api_address=address)


def test_vector_yaml_carries_the_data_dir_and_the_api(load, suil_context):
    main = load('vector')

    assert yaml.safe_load(main.main_text(config(load, suil_context))) == {
        'data_dir': '/var/lib/vector',
        'api':      {'enabled': True, 'address': '127.0.0.1:8686'},
    }
    assert 'api' not in yaml.safe_load(main.main_text(config(load, suil_context, api_address=None)))


def test_the_candidate_is_the_whole_directory_in_one_file(load, suil_context):
    main = load('vector')
    entry = config(load, suil_context, sources={**SOURCES, 'journal': None})
    candidate = yaml.safe_load(main.candidate(entry))

    assert set(candidate['sources']) == {'probes'}
    assert candidate['sinks']['out'] == {'type': 'blackhole', 'inputs': ['probes']}
    assert 'transforms' not in candidate


def test_the_drop_in_carries_the_limits_or_goes(load, suil_context):
    main = load('vector')

    assert main.dropin_text(config(load, suil_context)).endswith('[Service]\nCPUQuota=5%\nMemoryMax=2G\n')
    assert main.dropin_text(config(load, suil_context, cpu_quota=None, max_memory=None)) is None

    with pytest.raises(ValueError):
        config(load, suil_context, cpu_quota='5')


def test_a_version_pin_becomes_the_dnf_argument(load, suil_context):
    assert config(load, suil_context, ensure='0.63.0').package_spec == 'vector-0.63.0'
    assert config(load, suil_context).package_spec == 'vector'

    with pytest.raises(ValueError):
        config(load, suil_context, ensure='0.63.0 && reboot')


def test_expected_names_the_package_the_files_and_the_service(load, suil_context):
    main = load('vector')
    entry = config(load, suil_context)

    def written(kind, name):
        return file_digest(main.component_text(entry, kind, name))

    assert main.Vector(entry).expected() == {
        'package': 'present',
        'files': {
            '/etc/vector/vector.yaml':          file_digest(main.main_text(entry)),
            '/etc/default/vector':              file_digest(main.env_text(entry)),
            entry.dropin_file:                  file_digest(main.dropin_text(entry)),
            '/etc/vector/sources/journal.yaml': written('sources', 'journal'),
            '/etc/vector/sources/probes.yaml':  written('sources', 'probes'),
            '/etc/vector/sinks/out.yaml':       written('sinks', 'out'),
        },
        'unmanaged': [],
        'service':   {'running': True, 'enabled': True},
    }
    assert entry.dropin_file == '/etc/systemd/system/vector.service.d/override.conf'
    assert main.Vector(config(load, suil_context, ensure='absent')).expected() == {'package': 'absent'}


def test_the_collector_reports_what_no_layer_declares(tmp_path):
    spec = importlib.util.spec_from_file_location('vector_collector', MODULES_DIR / 'vector' / 'facts' / 'collector.py')
    collector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collector)

    for path in ('vector.yaml', 'vector.yaml.rpmnew', 'examples/stdio.yaml', 'sources/journal.yaml',
                 'sources/old.yaml', 'sinks/out.yaml', 'sinks/gone.yaml', 'secrets/tg_token', 'secrets/old'):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text('')

    found = collector.unmanaged(str(tmp_path), {'sources': {'journal': {}}, 'sinks': {'out': {}, 'gone': None},
                                                'secrets': {'tg_token': 'x'}})

    expected = ('examples/', 'secrets/old', 'sources/old.yaml', 'vector.yaml.rpmnew')

    assert found == [f'{tmp_path}/{path}' for path in expected]
    assert collector.unmanaged(str(tmp_path / 'missing'), {}) == []


def test_vector_runs_after_the_repositories(modules):
    order = get_order(['vector'], modules)

    assert order.index('repos') < order.index('vector')
