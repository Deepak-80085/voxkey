import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from usage_history import UsageHistory
from voice_commands import Command
from voxkey_controller import VoxKeyController


def make(tmp, enabled=True, transcript="hello there", command=None, run=(True, "ok"), paste=True):
    speech, writer, commands = Mock(), Mock(), Mock()
    speech.health_check.return_value = Mock(ready=True, reason=None)
    writer.health_check.return_value = Mock(ready=True, reason=None)
    speech.transcribe.return_value = transcript
    speech.model_name, speech.device = "small.en", "cpu"
    writer.polish.return_value = "Hello there."
    commands.parse.return_value = command
    commands.run.return_value = run
    audio = Path(tmp) / "recording-1.wav"
    audio.write_bytes(b"RIFFdata")
    history = UsageHistory(Path(tmp) / "history", lambda: enabled, speech)
    controller = VoxKeyController(speech, writer, Mock(return_value=paste), commands=commands, history=history)
    controller.start()
    return controller, audio, Path(tmp) / "history"


def lines(root):
    return [json.loads(l) for f in root.rglob("*.jsonl") for l in f.read_text(encoding="utf-8").splitlines()]


class UsageHistoryTests(unittest.TestCase):
    def test_dictation_line_and_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            controller, audio, root = make(tmp)
            self.assertTrue(controller.process_audio(audio, app="notes.exe"))
            (row,) = lines(root)
            self.assertEqual((row["kind"], row["heard"], row["final"], row["app"]), ("dictation", "hello there", "Hello there.", "notes.exe"))
            self.assertEqual((row["success"], row["command"], row["speech_model"], row["device"]), (True, None, "small.en", "cpu"))
            self.assertIn("total_ms", row)
            self.assertEqual((root / row["audio"]).read_bytes(), b"RIFFdata")
            self.assertTrue(audio.exists())  # the app still owns its own copy

    def test_command_line_keeps_parsed_command_and_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            cmd = Command(kind="app", name="Acme", target="acme chat")
            controller, audio, root = make(tmp, transcript="open acme", command=cmd,
                                           run=(False, "Several chats match acme — pick one"))
            self.assertFalse(controller.process_audio(audio))
            (row,) = lines(root)
            self.assertEqual((row["kind"], row["success"], row["note"]), ("command", False, "Several chats match acme — pick one"))
            self.assertEqual(row["command"]["target"], "acme chat")
            self.assertIn("command_ms", row)

    def test_empty_recording_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            controller, audio, root = make(tmp, transcript="  ")
            self.assertFalse(controller.process_audio(audio))
            (row,) = lines(root)
            self.assertEqual((row["kind"], row["success"], row["heard"]), ("empty", False, "  "))

    def test_write_error_never_breaks_paste(self):
        with tempfile.TemporaryDirectory() as tmp:
            controller, audio, root = make(tmp)
            (Path(tmp) / "history").write_text("a file, so the folder cannot be made")
            self.assertTrue(controller.process_audio(audio))

    def test_off_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            controller, audio, root = make(tmp, enabled=False)
            self.assertTrue(controller.process_audio(audio))
            self.assertFalse(root.exists())

    def test_keep_history_defaults_off(self):
        from voxkey_runtime import VoxKeyRuntime
        self.assertFalse(VoxKeyRuntime().default_settings()["keep_history"])


if __name__ == "__main__":
    unittest.main()
