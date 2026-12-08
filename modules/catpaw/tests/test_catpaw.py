import importlib.util
import io
import tarfile
import tomllib

from pathlib import Path

import pytest
import yaml

from suil.sdk import ModuleError, Secret
from suil.sdk.libs.config.strip_secrets import strip_secrets
from suil.sdk.libs.module import file_digest

MODULES_DIR = Path(__file__).resolve().parents[2]

KEY = 'k' * 40

OS_LAYER = {'asset': 'catpaw-{version}-linux-amd64.tar.gz'}


def config(load, suil_context, **kwargs):
    return load('catpaw', 'config').Config(suil=suil_context, **OS_LAYER, **kwargs)


def defaults():
    return yaml.safe_load((MODULES_DIR / 'catpaw' / 'data' / 'defaults.yaml').read_text())['catpaw']


def test_the_writer_round_trips_through_tomllib(load):
    toml = load('catpaw', 'toml')
    document = {
        'name':    'a "quoted" \\ value',
        'flags':   [True, False],
        'numbers': [1, 2.5],
        'empty':   [],
        'labels':  {'odd key': 'x', 'plain': 'y'},
        'instances': [
            {'targets': ['192.0.2.10:443'], 'alerting': {'for_duration': 0}, 'partials': [{'id': 'a'}]},
            {'targets': ['192.0.2.11:443']},
        ],
    }

    assert tomllib.loads(toml.dumps(document)) == document


def test_the_writer_refuses_an_array_of_tables_and_values(load):
    with pytest.raises(ValueError):
        load('catpaw', 'toml').dumps({'mixed': [{'a': 1}, 2]})


def test_the_defaults_render_as_catpaw_reads_them(load, suil_context):
    main = load('catpaw')
    entry = config(load, suil_context, **{key: value for key, value in defaults().items() if key != 'asset'})

    parsed = tomllib.loads(main.main_text(entry))

    assert parsed['global'] == {'interval': '30s', 'labels': {'from_hostname': '${HOSTNAME}',
                                                              'from_hostip': '${IP}'}}
    assert parsed['notify'] == {'console': {'enabled': False}}
    assert set(parsed) == {'global', 'log', 'notify'}

    cpu = tomllib.loads(main.plugin_text(entry, 'cpu'))

    assert cpu['instances'][0]['load_average'] == {'warn_ge': 3.0, 'critical_ge': 5.0}
    assert sorted(entry.plugins) == ['cpu', 'disk', 'mem', 'systemd']


def test_ai_diagnosis_is_refused_anywhere_in_a_plugin(load, suil_context):
    with pytest.raises(ValueError, match=r'plugins.cpu.instances\[0\].diagnose'):
        config(load, suil_context, plugins={'cpu': {'instances': [{'diagnose': {'enabled': True}}]}})


@pytest.mark.parametrize('extra', [
    {'notify': {'ai': {'enabled': True}}},
    {'notify': {'server': {'enabled': True}}},
    {'plugins': {'sysdiag': {'instances': [{}]}}},
    {'plugins': {'cpu': {'instances': []}}},
    {'plugins': {'cpu': {'partials': [{'id': 'a'}]}}},
    {'interval': '30'},
    {'version': '0.24.0'},
    {'sha256': 'ABC'},
])
def test_what_catpaw_would_not_take_is_refused(load, suil_context, extra):
    with pytest.raises(ValueError):
        config(load, suil_context, **extra)


def test_a_secret_stays_a_secret_and_lands_only_in_600_files(load, suil_context):
    main = load('catpaw')
    entry = config(load, suil_context, notify={'flashduty': {'integration_key': Secret(KEY)}})

    assert isinstance(entry.notify['flashduty']['integration_key'], Secret)
    assert KEY not in str(strip_secrets(entry))
    assert tomllib.loads(main.main_text(entry))['notify']['flashduty']['integration_key'] == KEY
    assert KEY not in main.render(entry, 'catpaw.service.j2')


def test_a_removed_plugin_is_none_in_files(load, suil_context):
    main = load('catpaw')
    written = main.Catpaw(config(load, suil_context, plugins={'cpu': None})).files()

    assert written['/opt/catpaw/conf.d/p.cpu/suil.toml'] is None


def test_the_unit_points_catpaw_at_its_conf_d(load, suil_context):
    main = load('catpaw')
    unit = main.render(config(load, suil_context), 'catpaw.service.j2')

    assert 'ExecStart=/opt/catpaw/catpaw -configs /opt/catpaw/conf.d run\n' in unit
    assert 'ExecReload=/bin/kill -HUP $MAINPID\n' in unit


def test_the_release_url_and_the_member(load, suil_context):
    entry = config(load, suil_context)

    assert entry.url == ('https://github.com/cprobe/catpaw/releases/download/v0.24.0/'
                         'catpaw-v0.24.0-linux-amd64.tar.gz')
    assert entry.member == 'catpaw-v0.24.0-linux-amd64/catpaw'


def test_the_binary_comes_out_of_a_checked_archive(load, monkeypatch):
    release = load('catpaw', 'release')
    buffer = io.BytesIO()

    with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
        info = tarfile.TarInfo('catpaw-v0.24.0-linux-amd64/catpaw')
        info.size = 6
        archive.addfile(info, io.BytesIO(b'binary'))

    data = buffer.getvalue()

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(release.urllib.request, 'urlopen', lambda url, timeout: Response(data))

    assert release.fetch_binary('https://example.com/a.tar.gz', 'catpaw-v0.24.0-linux-amd64/catpaw') == b'binary'

    with pytest.raises(ModuleError, match='sha256'):
        release.fetch_binary('https://example.com/a.tar.gz', 'catpaw-v0.24.0-linux-amd64/catpaw', '0' * 64)

    with pytest.raises(ModuleError, match='not a catpaw release'):
        release.fetch_binary('https://example.com/a.tar.gz', 'other/catpaw')


def test_expected_names_the_files_and_the_service(load, suil_context):
    main = load('catpaw')
    entry = config(load, suil_context, plugins={'cpu': {'instances': [{'load_average': {'warn_ge': 3.0}}]}})

    assert main.Catpaw(entry).expected() == {
        'binary': True,
        'files': {
            '/opt/catpaw/version':                file_digest('v0.24.0\n'),
            '/etc/systemd/system/catpaw.service': file_digest(main.render(entry, 'catpaw.service.j2')),
            '/opt/catpaw/conf.d/config.toml':     file_digest(main.main_text(entry)),
            '/opt/catpaw/conf.d/p.cpu/suil.toml': file_digest(main.plugin_text(entry, 'cpu')),
        },
        'unmanaged': [],
        'service':   {'running': True, 'enabled': True},
    }


def test_the_collector_reports_what_no_layer_declares(tmp_path):
    spec = importlib.util.spec_from_file_location('catpaw_collector', MODULES_DIR / 'catpaw' / 'facts' / 'collector.py')
    collector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collector)

    for path in ('config.toml', 'config.local.toml', 'p.cpu/suil.toml', 'p.cpu/cpu.toml', 'p.mem/suil.toml',
                 'p.redis/redis.toml'):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text('')

    found = collector.unmanaged(str(tmp_path), {'cpu': {}, 'mem': None})

    assert found == [f'{tmp_path}/{path}' for path in ('config.local.toml', 'p.cpu/cpu.toml', 'p.redis/')]
    assert collector.unmanaged(str(tmp_path / 'missing'), {}) == []
