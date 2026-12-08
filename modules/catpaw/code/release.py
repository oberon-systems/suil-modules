import hashlib
import io
import tarfile
import urllib.request

from suil.sdk import ModuleError


def fetch_binary(url: str, member: str, sha256: str = '') -> bytes:
    """The catpaw binary out of the release archive, read on the control machine.

    pyinfra's unarchive checks its paths while the run is planned, as xray found."""
    with urllib.request.urlopen(url, timeout=120) as response:
        data = response.read()

    if sha256 and hashlib.sha256(data).hexdigest() != sha256:
        raise ModuleError(f'{url} does not match sha256 {sha256}')

    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
            stream = archive.extractfile(member)

            if stream is None:
                raise KeyError(member)

            return stream.read()
    except (tarfile.TarError, KeyError) as error:
        raise ModuleError(f'{url} is not a catpaw release archive: {error}') from error
