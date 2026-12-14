from pathlib import Path
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Scripts"))

from MCP.mcp_events import McpEventJournal


class EventJournalTests(unittest.TestCase):
    """/** 有界事件序号与最小化隐私字段 */"""

    def test_ring_cursor_project_and_source_filters(self):
        journal = McpEventJournal(capacity=3)
        journal.append(project=r"E:\Private\Game", source="ai", task="蓝图整理", tool="blueprint.inspect", kind="start")
        journal.append(project="a" * 16, source="system", task="", tool="inspect_tasks", kind="complete")
        journal.append(project="a" * 16, source="panel", task="面板调度", tool="control_task", kind="complete")
        journal.append(project="b" * 16, source="ai", task="测试", tool="submit_batch", kind="queued", batch="batch-1")
        journal.append(project="c" * 16, source="ai", task="检查", tool="inspect_tasks", kind="complete")

        current = journal.read(after=1, project="a" * 16)
        self.assertTrue(current["gap"])
        self.assertEqual([row["source"] for row in current["events"]], ["panel"])
        self.assertEqual([row["project"] for row in journal.read(project="b" * 16)["events"]], ["b" * 16])

        public = journal.read(after=0)
        serialized = str(public)
        self.assertNotIn("Private", serialized)
        self.assertNotIn("E:\\", serialized)
        self.assertNotIn("arguments", serialized)
        self.assertEqual(len(journal.events), 3)

    def test_invalid_event_kind_and_sensitive_code_are_reduced(self):
        journal = McpEventJournal()
        event = journal.append(project="a" * 16, source="unexpected", task="x" * 30,
            tool="tool name", kind="raw payload", code="secret/path")
        self.assertEqual(event["source"], "system")
        self.assertEqual(event["kind"], "error")
        self.assertEqual(event["code"], "EVENT_KIND_INVALID")
        self.assertEqual(event["task"], "x" * 20)
        self.assertEqual(event["tool"], "tool_name")


if __name__ == "__main__":
    unittest.main()
