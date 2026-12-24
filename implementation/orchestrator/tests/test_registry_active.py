import json
import tempfile
import unittest
from pathlib import Path

from implementation.orchestrator.semantic_mapping_registry import JsonSemanticMappingRegistryLoader


class SemanticMappingActiveTests(unittest.TestCase):
    def test_only_json_booleans_control_activation(self):
        source = Path(__file__).resolve().parents[3] / 'config/semantic_mappings/approved.json'
        original = json.loads(source.read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'registry.json'
            for value in (True, False, 'false', 'true', 0, 1, None, [], {}):
                with self.subTest(active=value):
                    data = json.loads(json.dumps(original))
                    data['mappings'][0]['active'] = value
                    path.write_text(json.dumps(data), encoding='utf-8')
                    loader = JsonSemanticMappingRegistryLoader(path)
                    if type(value) is not bool:
                        with self.assertRaises(ValueError):
                            loader.load()
                    else:
                        mappings = loader.load().find_active(canonical_fact='operating system display version')
                        self.assertEqual(bool(mappings), value)


if __name__ == '__main__':
    unittest.main()
