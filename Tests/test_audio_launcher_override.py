import pathlib
import re
import unittest


class AudioLauncherOverrideTests(unittest.TestCase):
    def test_audio_is_enabled_by_default_with_valid_section_syntax(self):
        source = (pathlib.Path(__file__).resolve().parents[1] / "Scripts/MCP/Start-BBBMcpEditor.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("[switch]$DisableAudio", source)
        self.assertNotIn("[switch]$EnableAudio", source)
        self.assertIn("'-ini:Engine:[Audio]:UnfocusedVolumeMultiplier=1.0'", source)
        self.assertNotIn("'-ini:Engine:Audio:", source)
        self.assertIn("'-ini:EditorPerProjectUserSettings:[/Script/UnrealEd.LevelEditorMiscSettings]:bAllowBackgroundAudio=True'", source)

    def test_reuse_rejects_nosound_host_when_audio_is_enabled(self):
        source = (pathlib.Path(__file__).resolve().parents[1] / "Scripts/MCP/Start-BBBMcpEditor.ps1").read_text(encoding="utf-8-sig")
        match = re.search(r"-not \$DisableAudio -and \$commandLine -match '([^']+)'", source)
        self.assertIsNotNone(match)
        pattern = match.group(1)
        self.assertRegex("UnrealEditor.exe -NoSound ", pattern)
        self.assertNotRegex("UnrealEditor.exe -AudioMixer ", pattern)


if __name__ == "__main__":
    unittest.main()
