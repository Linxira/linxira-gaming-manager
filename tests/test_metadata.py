import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).parents[1]


class MetadataTests(unittest.TestCase):
    def test_version_is_consistent(self):
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        module = ast.parse(
            (ROOT / "src/linxira_gaming_manager/__init__.py").read_text(encoding="utf-8")
        )
        assignment = module.body[0]
        self.assertEqual(ast.literal_eval(assignment.value), version)
        self.assertIn(f'version = "{version}"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    def test_desktop_uses_the_fixed_command(self):
        desktop = (ROOT / "data/org.linxira.GamingManager.desktop").read_text(encoding="utf-8")
        self.assertIn("Exec=linxira-gaming-manager", desktop)
        self.assertNotIn("Terminal=true", desktop)

    def test_android_skill_and_companion_assets_are_present(self):
        skill = ROOT / "agent/skills/linxira-android/SKILL.md"
        text = skill.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\nname: linxira-android\n"))
        self.assertIn("linxira-android root-enable", text)
        self.assertIn("companion install", text)
        self.assertTrue((ROOT / "scripts/build-android-companion.py").is_file())
        self.assertTrue((ROOT / "android/companion/linxira-companion.keystore").is_file())
