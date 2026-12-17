import os
import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import subprocess
import sys

import scriptgen


def fresh_reserve_script(td):
    """발행 기록과 무관하게 예비 대본 하나를 만든다(예비 주제를 다 써도 테스트가 깨지지 않게)."""
    with patch.object(scriptgen, "SCRIPT_DIR", td), patch.object(scriptgen, "ROOT", td):
        return scriptgen.emergency_scripts(1, td)[0]


class ScriptgenFailoverTest(unittest.TestCase):
    def test_provider_order_and_model_isolation(self):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "fake-a", "OPENAI_API_KEY": "fake-o",
                                    "LLM_PROVIDER": "anthropic", "LLM_MODEL": "claude-test"}, clear=True):
            self.assertEqual(list(scriptgen.provider_candidates()), [
                ("anthropic", "fake-a", "claude-test"), ("openai", "fake-o", "gpt-4o-mini")])

    def test_billing_failure_uses_openai(self):
        with tempfile.TemporaryDirectory() as td:
            sample = fresh_reserve_script(td)
            providers = [("anthropic", "fake-a", "claude-test"), ("openai", "fake-o", "gpt-4o-mini")]
            disabled = set()
            with patch.object(scriptgen, "llm_generate", side_effect=[RuntimeError("400 credit balance"), sample]) as gen:
                result = scriptgen.generate_with_failover({}, providers, disabled)
                self.assertEqual(result["meta"]["llm_provider"], "openai")
                self.assertEqual(disabled, {"anthropic"})
                self.assertEqual(gen.call_count, 2)

    def test_bad_scene_count_uses_other_provider(self):
        with tempfile.TemporaryDirectory() as td:
            good = fresh_reserve_script(td)
            bad = dict(good, scenes=good["scenes"][:3])
            with patch.object(scriptgen, "llm_generate", side_effect=[bad, good]):
                result = scriptgen.generate_with_failover({}, [
                    ("anthropic", "fake", "claude-test"), ("openai", "fake", "gpt-4o-mini")], set())
                self.assertEqual(len(result["scenes"]), 5)

    def test_reserve_passes_actual_proofread_and_no_repeat(self):
        with tempfile.TemporaryDirectory() as td:
            with patch.object(scriptgen, "ROOT", td), patch.object(scriptgen, "SCRIPT_DIR", td):
                scripts = scriptgen.emergency_scripts(100, td)
                self.assertEqual(len(scripts), len(scriptgen.EMERGENCY_TOPICS))
                for s in scripts:
                    path = Path(td) / ("0000_fallback_" + s["meta"]["fallback_id"] + ".json")
                    path.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
                    self.assertEqual(len(s["scenes"]), 5)
                    self.assertIsNone(scriptgen.validate_candidate(s))
                    result = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "proofread.py"),
                                             str(path)], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(scriptgen.emergency_scripts(100, td), [])

    def test_published_reserve_not_reused(self):
        with tempfile.TemporaryDirectory() as td:
            with patch.object(scriptgen, "ROOT", td), patch.object(scriptgen, "SCRIPT_DIR", td):
                (Path(td) / "out").mkdir()
                (Path(td) / "out" / "published.json").write_text(
                    json.dumps({"items": [{"name": "0000_fallback_subscription"}]}), encoding="utf-8")
                self.assertNotIn("subscription", [s["meta"]["fallback_id"] for s in scriptgen.emergency_scripts(100, td)])


if __name__ == "__main__":
    unittest.main()
