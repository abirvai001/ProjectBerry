# Project Berry

A local desktop app that finds the strongest moments in your own footage and
cuts them into vertical 1080x1920 reels with burned-in captions. Runs entirely
on your machine: no account, no upload, no telemetry.

built by [Strawhats Studios](https://go.strawhats-studios.xyz) -
[@abirvai001](https://github.com/abirvai001)

![Project Berry](docs/screenshot.png)

## Features

- Transcript-based moment ranking: the video is transcribed and scored on
  loudness, hype reactions and pace to find the strongest moments
- Vertical 1080x1920 renders with word-by-word burned-in captions
- Blur, fill/crop and facecam layouts
- Watermark logo (image or video) with position, size and opacity control
- Background music from any licensed file, or CC0/CC-BY tracks from the
  built-in library (Wikimedia Commons, ccMixter) with ready-to-paste credits
- AI-drafted hooks and captions via local Ollama or a Groq API key
- Two independent automations with daily targets:
  - Folder automation: process every new video in a watch folder
  - YouTube automation: search YouTube (yt-dlp), download and render

## Requirements

| | |
|---|---|
| OS | Any x86-64 Linux with kernel >= 3.2 (glibc is bundled) |
| Display | Wayland or X11 |
| RAM | 8 GB recommended |
| Disk | ~1.5 GB free for models and output |

The AppImage bundles GTK 4, Python 3.12, faster-whisper, CTranslate2, OpenCV,
ffmpeg and yt-dlp. Nothing else needs to be installed.

On first run the app downloads a Whisper "small" model (~460 MB) to
`~/.cache/huggingface`. After that, transcription works offline.

## Installation

Download `ProjectBerry-1.0.0-x86_64.AppImage` from
[Releases](https://github.com/abirvai001/ProjectBerry/releases), then:

```sh
chmod +x ProjectBerry-1.0.0-x86_64.AppImage
./ProjectBerry-1.0.0-x86_64.AppImage
```

If your distribution does not ship FUSE 2, either install it
(`sudo apt install libfuse2`) or extract instead of mounting:

```sh
./ProjectBerry-1.0.0-x86_64.AppImage --appimage-extract-and-run
```

## Usage

**Discover** lists your folders in-app. Pick a video, set how much of it to
analyze (first N minutes, or the whole video) and start the analysis. Ranked
moments show up on the **Create reels** tab where you pick layouts, music and
logo, then render. **Automation** runs the same pipeline unattended: set a
daily reels target, point it at a folder, and optionally let it pull GTA VI
videos from YouTube. Results land in `~/Project Berry/jobs/<job>/edits`.

Downloads are handled by yt-dlp and are opt-in. Only download videos you have
permission to use, respect the platform's terms, and credit the creators.

## AI providers

| Provider | Needs | |
|---|---|---|
| Ollama | [ollama.com](https://ollama.com) installed locally | free and offline |
| Groq | API key from [console.groq.com](https://console.groq.com) | fast, in the cloud |

Without either one the app still analyzes, renders and subtitles. Only the
drafted hooks and captions are skipped.

## Building

Any distribution with Python 3.10+ and GTK 4 works for a source run:

```sh
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
CLIP_DESK_PYTHON=$PWD/venv/bin/python ./start-project-berry.sh
```

To build the AppImage (bundles GTK, Python, the AI stack, ffmpeg, fonts and
glibc, so the result runs on any distribution):

```sh
./build-appimage.sh
```

Output lands in `dist/ProjectBerry-1.0.0-x86_64.AppImage`.

## Support

EVM address (ETH, BNB, MATIC and other EVM chains):

```
0xa134ad128eeaa236d2fd14f6b1f92479fc06f21f
```

## License

MIT. See [LICENSE](LICENSE). Bundled components (yt-dlp, faster-whisper,
CTranslate2, OpenCV, FFmpeg, GTK, Manrope and others) keep their own licenses,
listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
YouTube is a trademark of Google LLC.
