"""0.4.57 — Ελληνική ακοή και φωνή στην εφαρμογή υπολογιστή, με λήψη στην πρώτη χρήση.

Πριν: σε λειτουργία server ο βοηθός της εφαρμογής υπολογιστή ρωτούσε τον server
για φωνή/αναγνώριση. Ο container δεν κουβαλά μηχανές, οπότε το μικρόφωνο ήταν
κλειστό και η φωνή ήταν του QtWebEngine (χωρίς ελληνικά). Και offline, το
whisper.cpp small που ταξίδευε στον installer (182 MB) έκανε λάθος σε μία στις
τρεις ελληνικές λέξεις.

Τώρα: η σελίδα μιλά με τον υπολογιστή μέσω QWebChannel (`window.etimVoice`).
Ακοή = Parakeet Greek, φωνή = Pocket TTS Greek, που κατεβαίνουν ΜΙΑ φορά όταν τα
ζητήσει ο χρήστης (καρφωμένη έκδοση + SHA-256, συνέχιση μετά από διακοπή). Ο
installer χάνει το whisper. Στον browser δεν αλλάζει τίποτα: φωνή και αναγνώριση
του browser (Chrome/Edge) όπως πριν.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

import pytest

from timologio.etimologio import voicemodels
from timologio.etimologio.voicemodels import DownloadCancelled, Pack

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
APP = (REPO / "app.php").read_text("utf-8")


def _block(text: str, start: str, end: str) -> str:
    i = text.index(start)
    return text[i:text.index(end, i)]


# --- Πακέτα και λήψη ---------------------------------------------------------

def test_the_packs_are_pinned_and_hash_checked(tmp_path):
    for pack in (voicemodels.stt_pack(tmp_path, "int8"), voicemodels.stt_pack(tmp_path, "fp32"),
                 voicemodels.tts_pack(tmp_path)):
        assert re.fullmatch(r"[0-9a-f]{40}", pack.revision)
        assert "/main/" not in pack.url("x")
        for _name, size, sha in pack.files:
            assert size > 0 and re.fullmatch(r"[0-9a-f]{64}", sha)
        assert Path(pack.folder).parent == tmp_path / voicemodels.ROOT_DIRNAME


def test_the_hearing_size_follows_the_memory(tmp_path):
    assert voicemodels.stt_variant(16 * 1024 ** 3) == "fp32"
    assert voicemodels.stt_variant(8 * 1024 ** 3) == "int8"
    assert voicemodels.stt_variant(0) == "int8"
    small = voicemodels.stt_pack(tmp_path, "int8").total_bytes
    big = voicemodels.stt_pack(tmp_path, "fp32").total_bytes
    assert 600 * 1024 ** 2 < small < 800 * 1024 ** 2
    assert 2 * 1024 ** 3 < big < 3 * 1024 ** 3
    assert voicemodels.tts_pack(tmp_path).total_bytes < 450 * 1024 ** 2


def test_an_installed_variant_is_kept(tmp_path):
    """Η int8 που κατέβηκε σε 8 GB δεν «χάνεται» αν μπει μνήμη αργότερα."""
    pack = voicemodels.stt_pack(tmp_path, "int8")
    pack.folder.mkdir(parents=True)
    pack.marker.write_text(json.dumps({"variant": "int8", "revision": pack.revision}), "utf-8")
    assert voicemodels.stt_pack(tmp_path).variant == "int8"


class _Resp:
    def __init__(self, body: bytes, status: int):
        self._body, self.status_code = body, status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self._body), 3):
            yield self._body[i:i + 3]


class _Server:
    def __init__(self, files: dict[str, bytes]):
        self.files, self.headers, self.calls = files, {}, []

    def get(self, url, headers=None, **_kw):
        name = url.rsplit("/", 1)[-1]
        self.calls.append((name, dict(headers or {})))
        body = self.files[name]
        rng = (headers or {}).get("Range")
        if rng:
            start = int(rng.split("=")[1].rstrip("-"))
            return _Resp(body[start:], 206)
        return _Resp(body, 200)


def _pack(tmp_path, files: dict[str, bytes], shas: dict[str, str] | None = None) -> Pack:
    entries = tuple((n, len(b), (shas or {}).get(n) or hashlib.sha256(b).hexdigest())
                    for n, b in files.items())
    return Pack("tts", "t", "o/r", "0" * 40, tmp_path / "p", entries)


def test_download_verifies_and_marks_ready(tmp_path):
    files = {"a.onnx": b"hello world", "b.json": b"{}"}
    pack = _pack(tmp_path, files)
    seen = []
    assert not voicemodels.is_ready(pack)
    voicemodels.download(pack, lambda d, t: seen.append((d, t)), session=_Server(files))
    assert voicemodels.is_ready(pack)
    assert (pack.folder / "a.onnx").read_bytes() == b"hello world"
    assert seen[-1] == (pack.total_bytes, pack.total_bytes)
    assert voicemodels.missing_bytes(pack) == 0
    # Η άδεια CC BY 4.0 θέλει αναφορά δημιουργών — γράφεται δίπλα στα αρχεία.
    assert "CC BY 4.0" in (pack.folder / "ATTRIBUTION.txt").read_text("utf-8")


def test_download_resumes_from_the_part_file(tmp_path):
    files = {"big.onnx": b"0123456789abcdef"}
    pack = _pack(tmp_path, files)
    pack.folder.mkdir(parents=True)
    (pack.folder / "big.onnx.part").write_bytes(b"01234567")
    server = _Server(files)
    assert voicemodels.missing_bytes(pack) == 8
    voicemodels.download(pack, session=server)
    assert server.calls == [("big.onnx", {"Range": "bytes=8-"})]
    assert (pack.folder / "big.onnx").read_bytes() == files["big.onnx"]


def test_a_tampered_file_is_deleted_never_loaded(tmp_path):
    files = {"a.onnx": b"evil bytes"}
    pack = _pack(tmp_path, files, {"a.onnx": "0" * 64})
    with pytest.raises(RuntimeError, match="ακεραιότητας"):
        voicemodels.download(pack, session=_Server(files))
    assert not (pack.folder / "a.onnx").exists()
    assert not (pack.folder / "a.onnx.part").exists()
    assert not voicemodels.is_ready(pack)


def test_download_can_be_cancelled(tmp_path):
    files = {"a.onnx": b"x" * 30}
    pack = _pack(tmp_path, files)
    with pytest.raises(DownloadCancelled):
        voicemodels.download(pack, should_cancel=lambda: True, session=_Server(files))
    assert not voicemodels.is_ready(pack)


def test_download_refuses_a_full_disk(tmp_path, monkeypatch):
    files = {"a.onnx": b"x" * 30}
    pack = _pack(tmp_path, files)
    monkeypatch.setattr(voicemodels.shutil, "disk_usage",
                        lambda _p: type("U", (), {"free": 10})())
    with pytest.raises(RuntimeError, match="χώρος"):
        voicemodels.download(pack, session=_Server(files))


# --- Η γέφυρα ----------------------------------------------------------------

@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_the_hub_reports_what_is_missing(app, tmp_path):
    from timologio.etimologio.voicehub import VoiceHub

    hub = VoiceHub(tmp_path)
    status = json.loads(hub.status())
    assert status["stt"]["ready"] is False and status["stt"]["mb"] > 500
    assert status["tts"]["ready"] is False and status["tts"]["mb"] > 300
    assert status["engine"] is True


def test_hearing_without_models_asks_for_the_download(app, tmp_path):
    from timologio.etimologio.voicehub import VoiceHub

    hub = VoiceHub(tmp_path)
    got = []
    hub.event.connect(lambda j: got.append(json.loads(j)))
    hub._transcribe_run("r1", "", "el")
    app.processEvents()
    assert got and got[0]["type"] == "stt" and got[0]["id"] == "r1"
    assert got[0]["ok"] is False and got[0]["missing"] is True


def test_the_page_gets_the_voice_bridge():
    src = (ROOT / "src/timologio/etimologio/webshell.py").read_text("utf-8")
    assert 'registerObject("etimVoice", self._voice)' in src
    assert "window.etimVoice=c.objects.etimVoice||null;" in src


def test_wav_helpers_round_trip(tmp_path):
    import numpy as np

    from timologio.etimologio.localvoice import read_wav, resample, write_wav

    tone = np.sin(np.linspace(0, 200, 24000)).astype(np.float32) * 0.5
    write_wav(tmp_path / "t.wav", tone, 24000)
    audio, rate = read_wav((tmp_path / "t.wav").read_bytes())
    assert rate == 24000 and abs(len(audio) - 24000) <= 1
    assert len(resample(audio, 24000, 16000)) == 16000


# --- Η σελίδα -----------------------------------------------------------------

def test_both_copies_of_the_page_match():
    assert APP == (ROOT / "backend/etimologio/app.php").read_text("utf-8")


def test_the_bridge_exists_only_inside_the_desktop_app():
    desk = _block(APP, "function cbDesk(){", "\n}")
    assert "isEmbedded()" in desk and "window.etimVoice" in desk


def test_the_web_keeps_the_browser_voice():
    """Στον browser: πρώτα Google/Edge (Web Speech API), όπως πριν."""
    assert "function cbPreferBrowserVoice(){return !cbEmbedded();}" in APP
    speak = _block(APP, "function cbSpeak(t,retried){", "function cbSpeakWith(")
    desk = speak.index("cbDesk()")
    assert desk < speak.index("if(cbPreferBrowserVoice()){")
    mic = _block(APP, "function cbToggleMic(){", "async function cbStartLocalRec(){")
    assert "for(const engine of (cbPreferBrowserVoice()?['browser','server']:['server','browser']))" in mic


def test_the_desktop_mic_offers_the_download_first():
    mic = _block(APP, "function cbToggleMic(){", "async function cbStartLocalRec(){")
    assert mic.index("if(cbDesk()){") < mic.index("for(const engine of")
    assert "cbDeskOffer(true)" in mic
    stop = _block(APP, "async function cbStopLocalRec(){", "function pcmToWav(")
    assert stop.index("cbDesk().transcribe(") < stop.index("fetch(API,{method:'POST',body:fd})")


def test_closing_the_panel_silences_the_desktop_voice():
    silence = _block(APP, "function cbSilence(){", "function cbTogglePanel(){")
    assert "v.stop()" in silence


# --- Πακετάρισμα ---------------------------------------------------------------

def test_whisper_left_the_installer_and_onnx_came_in():
    spec = (ROOT / "installer/timologio.spec").read_text("utf-8")
    assert "WHISPER" not in spec
    assert '"numpy", "pandas"' not in spec
    assert '["onnxruntime", "sentencepiece", "numpy"]' in spec
    assert 'ONNX_ASR = _try_data("onnx_asr") + copy_metadata("onnx-asr")' in spec
    build = (ROOT / "installer/build.ps1").read_text("utf-8-sig")
    assert "whisper-bin-x64.zip" not in build and "ggml-small-q5_1.bin" not in build
    project = (ROOT / "pyproject.toml").read_text("utf-8")
    for dep in ("onnxruntime", "numpy", "sentencepiece", "onnx-asr"):
        assert f'"{dep}>=' in project


def test_the_manual_tells_about_the_one_time_download():
    from timologio.etimologio.help import MANUAL

    assert any("Pocket TTS Greek" in text for text, _kind in MANUAL)

    text = (ROOT / "src/timologio/etimologio/help.py").read_text("utf-8")
    assert "Parakeet Greek" in text and "Pocket TTS Greek" in text
    assert "οι ενημερώσεις δεν την ξανακατεβάζουν" in text


# --- Με τα πραγματικά μοντέλα (όταν υπάρχουν τοπικά) ----------------------------

_MODELS = os.environ.get("TIMOLOGIO_TEST_VOICE_MODELS", "")


@pytest.mark.skipif(not _MODELS, reason="χωρίς τοπικά μοντέλα φωνής")
def test_greek_round_trip_with_the_real_models():
    from timologio.etimologio.localvoice import GreekSTT, GreekTTS

    data = Path(_MODELS)
    tts = GreekTTS(voicemodels.tts_pack(data).folder)
    stt_pack = voicemodels.stt_pack(data)
    stt = GreekSTT(stt_pack.folder, "int8" if stt_pack.variant == "int8" else None)
    assert tts.split("γεια σας. τι κάνεις;") == ["Γεια σας. Τι κάνεις;"]
    audio = tts.synthesize("γεια σας, πώς μπορώ να σας βοηθήσω;", seed=1)
    assert len(audio) > tts.rate
    heard = stt.transcribe(audio, tts.rate).lower()
    assert "βοηθήσω" in heard


def test_an_update_removes_the_old_whisper_folder():
    iss = (ROOT / "installer/timologio.iss").read_text("utf-8-sig")
    block = iss[iss.index("[InstallDelete]"):iss.index("[Run]")]
    assert 'Type: filesandordirs; Name: "{app}\\_internal\\whisper"' in block


def test_the_exe_can_check_its_own_voice():
    entry = (ROOT / "entry.py").read_text("utf-8")
    assert '"--voice-selftest"' in entry
    from timologio.etimologio.localvoice import selftest

    assert selftest(ROOT / "no-such-dir").startswith("FAIL")
