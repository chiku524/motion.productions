"""Inspect matches without rendering a video. Run with python -m scripts.registry_lookup."""
import argparse
import json
from pathlib import Path

from src.config import load_config
from src.knowledge.catalog import lookup_prompt, sound_entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompt")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--api-base", help="Optional authenticated registry origin. Defaults to local data.")
    parser.add_argument("--wav", type=Path, help="Write a one-second example of a single matched sound.")
    args = parser.parse_args()
    config = load_config(args.config)
    config.update(api_base=args.api_base, API_BASE=None)
    matches, warning = lookup_prompt(args.prompt, config, {}, {})
    print(json.dumps({"matches": matches, "warning": warning}, ensure_ascii=False, indent=2))
    if args.wav:
        from src.audio.sound import generate_audio_from_pure_sounds

        sounds = [hit for hit in matches if hit["domain"] == "sound"]
        if len(sounds) != 1 or not sounds[0]["confidence"]:
            parser.error("Choose one unambiguous sound for --wav.")
        audio = generate_audio_from_pure_sounds([sound_entry(sounds[0])], 1000, seed=42)
        with args.wav.open("xb") as stream:
            audio.export(stream, format="wav")


if __name__ == "__main__":
    main()
