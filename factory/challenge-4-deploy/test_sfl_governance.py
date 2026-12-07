import importlib.util
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class GovernancePipelineTests(unittest.TestCase):
    def setUp(self):
        dotenv = types.ModuleType("dotenv")
        dotenv.load_dotenv = lambda *args: None
        spec = importlib.util.spec_from_file_location("deploy", Path(__file__).with_name("deploy.py"))
        self.deploy = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"dotenv": dotenv}):
            spec.loader.exec_module(self.deploy)

        self.client = MagicMock()
        self.openai = self.client.get_openai_client.return_value
        self.openai.conversations.create.return_value.id = "conversation"
        projects = types.ModuleType("azure.ai.projects")
        projects.AIProjectClient = MagicMock(return_value=self.client)
        identity = types.ModuleType("azure.identity")
        identity.DefaultAzureCredential = MagicMock()
        self.modules = patch.dict(sys.modules, {
            "azure": types.ModuleType("azure"),
            "azure.ai": types.ModuleType("azure.ai"),
            "azure.ai.projects": projects,
            "azure.identity": identity,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.report = {"diagnoses": {"MX-001": "Check vibration."}}
        for name, value in (
            ("__file__", str(Path(self.temp.name) / "deploy.py")),
            ("ensure_agents_deployed", MagicMock(return_value=("anomaly", "diagnosis"))),
            ("run_factory_health_workflow", MagicMock(return_value=self.report)),
            ("print_factory_report", MagicMock()),
        ):
            p = patch.object(self.deploy, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_audit_is_saved_and_sent_with_diagnosis(self):
        audit = {"tier_1_accessible": {"interpretive_label": "Review"}}
        self.openai.responses.create.return_value.output_text = f"```json\n{json.dumps(audit)}\n```"

        report = self.deploy.run_sfl_governance_pipeline()

        request = self.openai.responses.create.call_args.kwargs
        self.assertEqual(json.loads(request["input"])["response"], "Check vibration.")
        self.assertEqual(request["extra_body"]["agent_reference"]["name"], "appraisal-whisperer")
        self.assertEqual(report["sfl_semiotic_audits"], {"MX-001": audit})
        saved = json.loads((Path(self.temp.name) / "challenge4_sfl_report.json").read_text())
        self.assertEqual(saved, report)
        self.openai.conversations.delete.assert_called_once_with(conversation_id="conversation")
        self.client.close.assert_called_once()

    def test_invalid_audit_fails_and_cleans_up(self):
        self.openai.responses.create.return_value.output_text = "not json"
        with self.assertRaisesRegex(ValueError, "Invalid JSON audit response for MX-001"):
            self.deploy.run_sfl_governance_pipeline()
        self.assertFalse((Path(self.temp.name) / "challenge4_sfl_report.json").exists())
        self.openai.conversations.delete.assert_called_once_with(conversation_id="conversation")
        self.client.close.assert_called_once()

    def test_no_diagnoses_saves_empty_audits(self):
        self.report["diagnoses"] = {}
        self.deploy.run_sfl_governance_pipeline()
        self.openai.responses.create.assert_not_called()
        self.assertEqual(self.report["sfl_semiotic_audits"], {})


if __name__ == "__main__":
    unittest.main()
