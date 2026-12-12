"""Run directly without database fixtures: python scripts/check-lyrics-providers.py."""
import json
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

from musicstudio.config import settings
from musicstudio.providers import ProviderConfig, lyrics_configuration, public_config

assert ProviderConfig().roles['lyrics'].platform == 'openai'
assert ProviderConfig.model_validate({'roles': {'image': {'platform': 'fal'}}}).roles['lyrics'].platform == 'openai'
for selected in ('openai', 'gemini'):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'providers.json'
        config = {
            'platforms': {selected: {'api_key': 'private-test-secret'}},
            'roles': {'lyrics': {'platform': selected, 'model': 'test-model', 'enabled': True},
                      'image': {'platform': 'openai'}, 'video': {'platform': 'fal'}},
            'pricing': {f'{selected}_lyrics': {'input_usd_per_million': 1,
                       'output_usd_per_million': 2, 'verified_on': date.today().isoformat()}}
        }
        path.write_text(json.dumps(config))
        with patch.object(settings(), 'provider_config_file', str(path)):
            route, key, snapshot, fingerprint = lyrics_configuration()
            assert route.platform == selected and key == 'private-test-secret'
            assert snapshot['platform'] == selected and len(fingerprint) == 64
            public = public_config()
            assert 'private-test-secret' not in json.dumps(public)
            assert next(r for r in public['roles'] if r['role'] == 'video')['platform'] == 'fal'
try:
    ProviderConfig.model_validate({'roles': {'lyrics': {'platform': 'fal'}}})
except ValueError:
    pass
else:
    raise AssertionError('Unsupported lyrics provider accepted')
print('Lyrics configuration checks passed: defaults, OpenAI, Gemini, independent routes, secret redaction.')
