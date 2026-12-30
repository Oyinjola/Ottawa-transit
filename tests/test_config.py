import pytest
from conftest import FAKE_KEY

from collector.config import ConfigError, load_settings


def load(tmp_path, text, **environ):
    env_file = tmp_path / ".env"
    env_file.write_text(text, encoding="utf-8")
    return load_settings(env_file, environ)


@pytest.mark.parametrize("line", [
    f"OC_TRANSPO_KEY={FAKE_KEY}", f'export OC_TRANSPO_KEY = "{FAKE_KEY}"',
    f"\ufeffOC_TRANSPO_KEY={FAKE_KEY}", f"# note\n\nOC_TRANSPO_KEY={FAKE_KEY}  # mine",
])
def test_key_is_read_from_env_file(tmp_path, line):
    assert load(tmp_path, line).key == FAKE_KEY


def test_defaults_and_overrides(tmp_path):
    line = f"OC_TRANSPO_KEY={FAKE_KEY}\n"
    assert load(tmp_path, line).interval == 60
    assert load(tmp_path, line + "FETCH_INTERVAL_SECONDS=90").interval == 90
    assert load(tmp_path, line, FETCH_INTERVAL_SECONDS="120").interval == 120


@pytest.mark.parametrize("text", [
    "", "OC_TRANSPO_KEY=", "OC_TRANSPO_KEY=   # paste here",
    f"OC_TRANSPO_KEY={FAKE_KEY}\nFETCH_INTERVAL_SECONDS=1",
    f"OC_TRANSPO_KEY={FAKE_KEY}\nFETCH_INTERVAL_SECONDS=soon",
    f"OC_TRANSPO_KEY={FAKE_KEY}\nTRIP_UPDATES_URL=http://example.com/x",
])
def test_bad_settings_are_rejected(tmp_path, text):
    with pytest.raises(ConfigError) as error:
        load(tmp_path, text)
    assert FAKE_KEY not in str(error.value)


def test_malformed_key_is_not_quoted_back(tmp_path):
    with pytest.raises(ConfigError) as error:
        load(tmp_path, "OC_TRANSPO_KEY=secret with spaces")
    assert "secret" not in str(error.value)


def test_key_is_hidden_when_settings_are_printed(settings):
    assert FAKE_KEY not in repr(settings)
