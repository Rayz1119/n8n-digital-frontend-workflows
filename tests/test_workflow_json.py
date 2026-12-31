#!/usr/bin/env python3
"""Structural checks for the importable n8n workflow JSON."""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / "n8n" / "n8n-digital-frontend-workflows.json"
REPORT_NODE = "11 Signoff Report and Handoff"
VALIDATE_NODE = "Validate Parameters"


class WorkflowJsonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wf = json.loads(WORKFLOW.read_text(encoding="utf-8"))
        cls.nodes = {n["name"]: n for n in cls.wf["nodes"]}

    def test_workflow_name(self):
        self.assertEqual(self.wf.get("name"), "n8n-digital-frontend-workflows")

    def test_connections_resolve(self):
        for src, outlets in self.wf["connections"].items():
            self.assertIn(src, self.nodes, src)
            for outs in outlets.get("main", []):
                for target in outs:
                    self.assertIn(target["node"], self.nodes, target["node"])

    def test_stage_failure_branches_go_to_report(self):
        stages = [n for n in self.wf["nodes"]
                  if n["type"] == "n8n-nodes-base.executeCommand" and n["name"] != REPORT_NODE]
        self.assertEqual(len(stages), 10)
        for node in stages:
            self.assertEqual(node.get("onError"), "continueErrorOutput", node["name"])
            outgoing = self.wf["connections"][node["name"]]["main"]
            self.assertEqual(len(outgoing), 2, node["name"])
            self.assertEqual(outgoing[1][0]["node"], REPORT_NODE, node["name"])

    def test_report_node_is_reached_from_every_stage(self):
        for name, node in self.nodes.items():
            if node["type"] == "n8n-nodes-base.executeCommand":
                targets = {t["node"] for outs in self.wf["connections"].get(name, {}).get("main", []) for t in outs}
                self.assertTrue(targets, name)
        for name in [n for n in self.nodes if n.startswith(("01 ", "02 ", "03 ", "04 ", "05 ",
                                                             "06 ", "07 ", "08 ", "09 ", "10 "))]:
            self.assertIn(REPORT_NODE, self.wf["connections"][name]["main"][1][0]["node"])

    def test_commands_use_validated_cmd(self):
        for node in self.wf["nodes"]:
            if node["type"] == "n8n-nodes-base.executeCommand":
                self.assertIn(VALIDATE_NODE, node["parameters"]["command"], node["name"])

    def test_webhook_is_authenticated(self):
        webhook = next(n for n in self.wf["nodes"] if n["type"] == "n8n-nodes-base.webhook")
        self.assertEqual(webhook["parameters"].get("authentication"), "headerAuth")


if __name__ == "__main__":
    unittest.main()
