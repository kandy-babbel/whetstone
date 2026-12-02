"""plan_config.py: the ADR folders the planner config lists, read without PyYAML."""
import unittest

import paths  # noqa: F401  (puts the extension's scripts on the path)

import plan_config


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


if __name__ == "__main__":
    unittest.main()
