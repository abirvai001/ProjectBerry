# Third-party notices

Project Berry is MIT licensed (see `LICENSE`). It builds on the work of many
other projects. Each one keeps its own license, which applies to that
component. This file lists what Project Berry uses and thanks its authors.

## Bundled at runtime

| Component | License | Source |
|---|---|---|
| yt-dlp | Unlicense | https://github.com/yt-dlp/yt-dlp |
| faster-whisper | MIT | https://github.com/SYSTRAN/faster-whisper |
| CTranslate2 | MIT | https://github.com/OpenNMT/CTranslate2 |
| ONNX Runtime | MIT | https://github.com/microsoft/onnxruntime |
| NumPy | BSD 3-Clause | https://numpy.org |
| PyAV | BSD 3-Clause | https://github.com/PyAV-Org/PyAV |
| OpenCV (headless) | Apache 2.0 | https://opencv.org |
| FFmpeg (static build) | GPL 3 | https://ffmpeg.org / https://johnvansickle.com/ffmpeg |
| PyGObject | LGPL 2.1 | https://pygobject.readthedocs.io |
| GTK 4 | LGPL 2.1 | https://gtk.org |
| GLib / GObject | LGPL 2.1 | https://gtk.org |
| CPython | PSF 2 | https://python.org |
| Inter font | SIL OFL 1.1 | https://rsms.me/inter/ |
| Manrope font | SIL OFL 1.1 | https://github.com/shapr/manrope |

## Cloud services (opt-in)

- **Groq** provides AI caption drafts when you choose the Groq provider and
  supply your own API key. Use of the service is subject to Groq's terms.
- **YouTube** content is accessed through yt-dlp when the Automation tab's
  download option is enabled. YouTube is a trademark of Google LLC. Project
  Berry is not affiliated with Google or YouTube. Respect the terms of the
  platform and the rights of the creators whose videos you download.

## Thanks

Serious thanks to the yt-dlp maintainers and community: none of the automatic
download feature exists without them. Same goes for the Whisper, CTranslate2,
OpenCV and FFmpeg teams, and everyone behind GTK.
