"""plan_config.py: the ADR folders the planner config lists, read without PyYAML."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from paths import EXTENSION

import plan_config
import yaml  # Spec Kit's own dependency

TEMPLATE = EXTENSION / "whetstone-plan-config.template.yml"


class AdrFolders(unittest.TestCase):
    def test_no_config_or_no_key_gives_the_default(self):
        for text in (None, "", "# nothing here\nother: 1\n"):
            with self.subTest(text=text):
                self.assertEqual(plan_config.adr_folders(text), ["docs/adr"])

    def test_a_block_list_gives_its_folders_sorted_and_once_each(self):
        text = ("# The ADR folders\nadr_folders:  # relative to the repository\n  - docs/adr\n\n"
                "  # another\n  - arch/decisions/  # a trailing slash is the same folder\n  - docs/adr\nnext: 1\n"
                "  - not/read\n")
        self.assertEqual(plan_config.adr_folders(text), ["arch/decisions", "docs/adr"])

    def test_a_list_at_the_keys_indent_is_read(self):
        self.assertEqual(plan_config.adr_folders("adr_folders:\n- .adr\n- a_b/c-d.e\n"), [".adr", "a_b/c-d.e"])

    def test_an_empty_flow_list_is_no_folder(self):
        self.assertEqual(plan_config.adr_folders("adr_folders: []\n"), [])

    def test_anything_else_is_refused_naming_the_line(self):
        for text, line in (("adr_folders: docs/adr\n", 1), ("adr_folders: [docs/adr]\n", 1),
                           ("adr_folders:\nnext: 1\n", 1), ("x: 1\nadr_folders:\n  - ../up\n", 3),
                           ("adr_folders:\n  - /abs\n", 2), ("adr_folders:\n  - docs/*\n", 2),
                           ("adr_folders:\n  - 'docs/adr'\n", 2), ("adr_folders:\n  - docs/my adr\n", 2),
                           ("adr_folders:\n  - docs/./adr\n", 2), ("adr_folders:\n  docs/adr\n", 2)):
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as caught:
                    plan_config.adr_folders(text)
                self.assertIn(f"line {line}:", str(caught.exception))



class Template(unittest.TestCase):
    """The config Spec Kit installs from the extension's template, where the planner reads it."""

    def test_the_template_lists_the_default_folder_read_either_way(self):
        text = TEMPLATE.read_text()
        self.assertEqual(plan_config.adr_folders(text), list(plan_config.DEFAULT_ADR_FOLDERS))
        self.assertEqual(yaml.safe_load(text), {"adr_folders": list(plan_config.DEFAULT_ADR_FOLDERS)})

    def test_the_extension_registers_it_as_its_config(self):
        manifest = yaml.safe_load((EXTENSION / "extension.yml").read_text())
        [config] = manifest["provides"]["config"]
        self.assertEqual((config["name"], config["template"]), (plan_config.CONFIG.name, TEMPLATE.name))
        self.assertEqual(plan_config.CONFIG.parent, Path(".specify/extensions") / manifest["extension"]["id"])

    def test_spec_kit_installs_it_where_the_planner_reads_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            for command in (("init", "--here", "--integration", "claude", "--script", "sh", "--ignore-agent-tools",
                             "--force"), ("extension", "add", "--dev", str(EXTENSION))):
                subprocess.run(["specify", *command], cwd=tmp, check=True, capture_output=True, text=True)
            installed = Path(tmp) / plan_config.CONFIG
            self.assertEqual(installed.read_text(), TEMPLATE.read_text())
            self.assertEqual(plan_config.adr_folders(installed.read_text()), ["docs/adr"])


if __name__ == "__main__":
    unittest.main()
