"""Copy VoiceReader data from the Antigravity prototype and retire its old agent."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def copy_if_missing(source: Path, destination: Path):
    if not source.is_file() or destination.exists():
        return
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temp:
        staged = Path(temp.name)
        try:
            with source.open("rb") as original:
                shutil.copyfileobj(original, temp)
            temp.close()
            os.link(staged, destination)
        except FileExistsError:
            pass
        finally:
            staged.unlink(missing_ok=True)


def migrate(destination: Path):
    legacy = Path.home() / ".gemini" / "config"
    old_data = legacy / "tts_player"
    agents = Path.home() / "Library" / "LaunchAgents"
    for label in ("com.antigravity.tts", "com.antigravity.tts.hotkeys"):
        agent = agents / f"{label}.plist"
        if not agent.is_file():
            continue
        service = f"gui/{os.getuid()}/{label}"
        if subprocess.run(["launchctl", "print", service], capture_output=True).returncode == 0:
            subprocess.run(["launchctl", "bootout", service], check=True)
        copy_if_missing(agent, destination / "legacy-launch-agents" / agent.name)
        agent.unlink()

    copy_if_missing(legacy / "tts_config.json", destination / "tts_config.json")
    for name in ("checkpoint.json", "history.json", "tts_errors.log"):
        copy_if_missing(old_data / name, destination / name)
    for audio in (old_data / "audio_cache").glob("*.mp3"):
        if len(audio.stem) == 24 and all(char in "0123456789abcdef" for char in audio.stem):
            copy_if_missing(audio, destination / "audio_cache" / audio.name)


if __name__ == "__main__":
    migrate(Path(sys.argv[1]))
