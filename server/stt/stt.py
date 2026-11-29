#!/usr/bin/env python3
"""Speech-to-text for the reader's voice search: faster-whisper behind one HTTP endpoint.

POST /transcribe with 16 kHz 16-bit mono PCM -> {"text": "..."}. Only serve.py calls it, over
the compose network; it has no port on the host.
"""

import json
import os
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np
from faster_whisper import WhisperModel

MODEL = os.environ.get("STT_MODEL", "small")
PORT = int(os.environ.get("STT_PORT", "8083"))
MAX_AUDIO_BYTES = 6 * 16000 * 2

# Loaded once at start (downloaded to HF_HOME on first run); requests are handled one at a time
# because a transcription already uses every CPU core.
model = WhisperModel(MODEL, device="cpu", compute_type="int8")


def prepare(pcm):
    """The E1001's PDM microphone gives a quiet signal on a DC offset (~1260): centre it and
    bring the loudest sample to ~60 % of full scale."""
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    audio = audio[1600:] if audio.size > 3200 else audio  # first 0.1 s is microphone start-up
    audio -= audio.mean()
    peak = np.abs(audio).max()
    return audio * (0.6 / peak) if peak > 0 else audio


def transcribe(pcm):
    # vad_filter drops silence; without it whisper invents subtitle credits on an empty clip.
    # small with beam 2: on E1001 recordings it heard every test phrase right in ~7 s on a Pi 5,
    # where base misheard "kurczak" as "Kur, tak?".
    segments, _ = model.transcribe(prepare(pcm), language="pl", beam_size=2, vad_filter=True)
    return " ".join(s.text.strip() for s in segments).strip()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if self.path != "/transcribe" or not 0 < length <= MAX_AUDIO_BYTES or length % 2:
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        started = time.time()
        text = transcribe(self.rfile.read(length))
        print(f"{length / 32000:.1f} s audio -> {text!r} in {time.time() - started:.1f} s", flush=True)
        body = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    print(f"stt: whisper {MODEL} on :{PORT}", flush=True)
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
