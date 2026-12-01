"""Identical requests may share a sampled answer; changed prompts and models must not."""
import tempfile
import unittest
from pathlib import Path
import sys
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "experiments/b-retrieval/tools"))
from product_dev import CachedClient, grade_facts
from optidocu.llm.client import ModelClient, ModelError
from pydantic import BaseModel


class Example(BaseModel):
    answer: str


class ProductDevTests(unittest.TestCase):
    def test_replay_only_exact_requests(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(ModelClient, "complete", return_value=Example(answer="ok")) as live:
            client = CachedClient(Path(tmp))
            client.complete("B.answer", "prompt", {"question": "q", "sentences": []}, Example)
            client.complete("B.answer", "prompt", {"question": "q", "sentences": []}, Example)
            client.complete("B.answer", "prompt", {"sentences": [], "question": "q"}, Example)
            client.complete("B.answer", "prompt2", {"question": "q", "sentences": []}, Example)
            client.chat_model += "-different"
            client.complete("B.answer", "prompt", {"question": "q", "sentences": []}, Example)
            self.assertEqual((live.call_count, client.reused), (4, 1))

    def test_input_only_does_not_read_or_send_responses(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(ModelClient, "complete") as live:
            client = CachedClient(Path(tmp), inputs_only=True)
            with self.assertRaises(ModelError):
                client.complete("B.answer", "prompt", {"question": "q"}, Example)
            self.assertEqual(len(client.keys), 1)
            self.assertEqual(list(Path(tmp).iterdir()), [])
            live.assert_not_called()

    def test_malformed_grade_never_silently_marks_a_required_fact_missing(self):
        def complete(stage, instruction, payload, schema):
            if stage == "eval.judge.single":
                return schema(verdict="맞음", reason="확인")
            return schema(facts=[{"id": "unknown", "verdict": "빠짐", "reason": "잘못된 식별자"}],
                          number_error=False, condition_error=False, source_mixup=False)

        client = Mock()
        client.complete.side_effect = complete
        payload = {"facts": [{"id": "f1", "claim": "첫 사실"}, {"id": "f2", "claim": "둘째 사실"}]}
        self.assertEqual(grade_facts(client, payload), {"f1": "맞음", "f2": "맞음"})
        self.assertEqual([call.args[0] for call in client.complete.call_args_list],
                         ["eval.judge", "eval.judge.retry-ids", "eval.judge.single", "eval.judge.single"])
