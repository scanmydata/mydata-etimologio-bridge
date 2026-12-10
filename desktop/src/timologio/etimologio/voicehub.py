"""Η γέφυρα φωνής της εφαρμογής υπολογιστή: ``window.etimVoice`` στη σελίδα.

Γιατί γέφυρα και όχι endpoint του backend
-----------------------------------------
Σε λειτουργία **server** (thin) η σελίδα έρχεται από τον VPS, ο οποίος δεν
κουβαλά μηχανές φωνής: ο βοηθός της εφαρμογής υπολογιστή έμενε χωρίς μικρόφωνο
και με τη φωνή του QtWebEngine (χωρίς ελληνικά). Οι μηχανές όμως είναι ΕΔΩ, στον
υπολογιστή του χρήστη. Η γέφυρα (QWebChannel) δίνει στη σελίδα πρόσβαση σε αυτές
— ίδια σε thin και σε offline, χωρίς να ταξιδεύει ήχος στον server.

Στον browser (web) δεν υπάρχει γέφυρα: εκεί η σελίδα συνεχίζει με τη φωνή και
την αναγνώριση του ίδιου του browser (Google στο Chrome, Microsoft στο Edge).

Όλα τα αποτελέσματα φτάνουν ασύγχρονα ως ``event(json)``: η αναγνώριση και η
λήψη κρατούν δευτερόλεπτα ή λεπτά, και ένα slot που μπλοκάρει θα πάγωνε το UI.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import queue
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from . import voicemodels

log = logging.getLogger(__name__)


def _deps_ok() -> str:
    """«» αν υπάρχει το ONNX Runtime, αλλιώς η αιτία."""
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        return f"Λείπει το ONNX Runtime ({exc.__class__.__name__})."
    return ""


class VoiceHub(QObject):
    """Ακοή/φωνή/λήψη μοντέλων για τη σελίδα. Κάθε αποτυχία γίνεται μήνυμα."""

    #: Κάθε αποτέλεσμα προς τη σελίδα, ως JSON (``type`` = progress/ready/
    #: error/cancelled/stt/spoken).
    event = Signal(str)
    #: Εσωτερικό: από νήμα εργασίας προς το νήμα του UI.
    _post = Signal(str)

    def __init__(self, data_dir: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._data_dir = Path(data_dir)
        self._post.connect(self.event)          # queued: τα νήματα δεν αγγίζουν το QWebChannel
        self._lock = threading.Lock()
        self._stt = None
        self._tts = None
        self._downloading: dict[str, float] = {}
        self._cancel = threading.Event()
        self._speak_gen = 0
        self._piper = None

    # --- βοηθητικά ------------------------------------------------------------
    def _emit(self, **payload) -> None:
        self._post.emit(json.dumps(payload, ensure_ascii=False))

    def _packs(self):
        return voicemodels.packs(self._data_dir)

    # --- κατάσταση ------------------------------------------------------------
    @Slot(result=str)
    def status(self) -> str:
        packs = self._packs()
        out = {"engine": not _deps_ok(), "problem": _deps_ok()}
        for key, pack in packs.items():
            out[key] = {
                "ready": voicemodels.is_ready(pack),
                "downloading": key in self._downloading,
                "pct": self._downloading.get(key, 0.0),
                "mb": round(voicemodels.missing_bytes(pack) / 1024 ** 2),
                "total_mb": round(pack.total_bytes / 1024 ** 2),
                "title": pack.title,
                "variant": pack.variant,
            }
        out["piper"] = self._piper_speaker().available
        return json.dumps(out, ensure_ascii=False)

    # --- λήψη -----------------------------------------------------------------
    @Slot(str)
    def download(self, which: str) -> None:
        keys = ["stt", "tts"] if which in ("", "all") else [which]
        packs = self._packs()
        keys = [k for k in keys if k in packs and not voicemodels.is_ready(packs[k])
                and k not in self._downloading]
        if not keys:
            self._emit(type="ready", kind=which or "all")
            return
        problem = _deps_ok()
        if problem:
            self._emit(type="error", kind=which or "all", message=problem)
            return
        self._cancel.clear()
        for key in keys:
            self._downloading[key] = 0.0
        threading.Thread(target=self._download_run, args=(keys, which or "all"),
                         daemon=True).start()

    def _download_run(self, keys: list[str], label: str) -> None:
        packs = self._packs()
        grand = sum(voicemodels.missing_bytes(packs[k]) for k in keys) or 1
        base = 0
        last = 0.0
        try:
            for key in keys:
                pack = packs[key]
                left_before = voicemodels.missing_bytes(pack)
                already = pack.total_bytes - left_before

                def progress(done: int, _total: int, *, _key=key, _already=already) -> None:
                    nonlocal last
                    got = base + max(0, done - _already)
                    pct = min(100.0, 100.0 * got / grand)
                    self._downloading[_key] = pct
                    now = time.monotonic()
                    if now - last >= 0.4:
                        last = now
                        self._emit(type="progress", kind=label, pct=round(pct, 1),
                                   done_mb=round(got / 1024 ** 2), total_mb=round(grand / 1024 ** 2))

                voicemodels.download(pack, progress, self._cancel.is_set)
                base += left_before
                self._downloading.pop(key, None)
                self._emit(type="ready", kind=key)
            self._emit(type="ready", kind=label)
        except voicemodels.DownloadCancelled:
            self._emit(type="cancelled", kind=label)
        except Exception as exc:  # noqa: BLE001 — κάθε αποτυχία γίνεται μήνυμα
            log.warning("Λήψη μοντέλων φωνής: %s", exc)
            self._emit(type="error", kind=label, message=str(exc))
        finally:
            for key in keys:
                self._downloading.pop(key, None)

    @Slot()
    def cancelDownload(self) -> None:  # noqa: N802 — JS API
        self._cancel.set()

    # --- μηχανές (φορτώνουν τεμπέλικα, μία φορά) --------------------------------
    def _stt_engine(self):
        with self._lock:
            if self._stt is None:
                pack = voicemodels.stt_pack(self._data_dir)
                if not voicemodels.is_ready(pack):
                    return None
                from .localvoice import GreekSTT

                self._stt = GreekSTT(pack.folder, "int8" if pack.variant == "int8" else None)
            return self._stt

    def _tts_engine(self):
        with self._lock:
            if self._tts is None:
                pack = voicemodels.tts_pack(self._data_dir)
                if not voicemodels.is_ready(pack):
                    return None
                from .localvoice import GreekTTS

                self._tts = GreekTTS(pack.folder)
            return self._tts

    def _piper_speaker(self):
        if self._piper is None:
            from .speech import Speaker

            self._piper = Speaker(self._data_dir)
        return self._piper

    @Slot(str)
    def warm(self, lang: str) -> None:
        """Φόρτωμα των μηχανών στο παρασκήνιο, πριν τις χρειαστεί ο χρήστης."""
        if _deps_ok():
            return

        def _run() -> None:
            try:
                self._stt_engine()
                if str(lang or "el")[:2] == "el":
                    self._tts_engine()
            except Exception as exc:  # noqa: BLE001
                log.warning("Προθέρμανση φωνής: %s", exc)

        threading.Thread(target=_run, daemon=True).start()

    # --- ακοή -------------------------------------------------------------------
    @Slot(str, str, str)
    def transcribe(self, req_id: str, wav_b64: str, lang: str) -> None:
        threading.Thread(target=self._transcribe_run, args=(req_id, wav_b64, lang),
                         daemon=True).start()

    def _transcribe_run(self, req_id: str, wav_b64: str, _lang: str) -> None:
        try:
            engine = self._stt_engine()
            if engine is None:
                self._emit(type="stt", id=req_id, ok=False, missing=True,
                           message="Η ελληνική αναγνώριση φωνής δεν έχει κατέβει ακόμη.")
                return
            from .localvoice import read_wav

            audio, rate = read_wav(base64.b64decode(wav_b64))
            text = engine.transcribe(audio, rate)
            self._emit(type="stt", id=req_id, ok=True, text=text)
        except Exception as exc:  # noqa: BLE001
            log.warning("Αναγνώριση φωνής: %s", exc)
            self._emit(type="stt", id=req_id, ok=False, message=str(exc))

    # --- φωνή -------------------------------------------------------------------
    @Slot(str, str)
    def speak(self, text: str, lang: str) -> None:
        self.stop()
        code = str(lang or "el")[:2].lower()
        if code == "el" and not _deps_ok() and voicemodels.is_ready(voicemodels.tts_pack(self._data_dir)):
            self._speak_gen += 1
            threading.Thread(target=self._speak_pocket, args=(text, self._speak_gen),
                             daemon=True).start()
            return
        if not self._piper_speaker().say(text, code):
            self._emit(type="spoken", ok=False, message=self._piper_speaker().problem)

    def _speak_pocket(self, text: str, gen: int) -> None:
        """Σύνθεση ανά πρόταση και αναπαραγωγή μαζί: η πρώτη πρόταση ακούγεται
        σε ~1 δευτ. αντί να περιμένει ο χρήστης ολόκληρη την απάντηση."""
        from .localvoice import write_wav
        from .speakable import to_speech
        from .speech import _play

        try:
            engine = self._tts_engine()
            if engine is None:
                raise RuntimeError("Η ελληνική φωνή δεν έχει κατέβει ακόμη.")
            clean = to_speech(text)
            chunks = engine.split(clean)
        except Exception as exc:  # noqa: BLE001
            log.warning("Φωνή: %s", exc)
            self._piper_speaker().say(text, "el")
            return
        ready: queue.Queue = queue.Queue(maxsize=2)

        def produce() -> None:
            try:
                for chunk in chunks:
                    if gen != self._speak_gen:
                        break
                    audio = engine.synthesize(chunk)
                    if not len(audio):
                        continue
                    handle, name = tempfile.mkstemp(prefix="etim_tts_", suffix=".wav")
                    os.close(handle)
                    write_wav(Path(name), audio, engine.rate)
                    ready.put(Path(name))
            except Exception as exc:  # noqa: BLE001
                log.warning("Σύνθεση φωνής: %s", exc)
            finally:
                ready.put(None)

        threading.Thread(target=produce, daemon=True).start()
        while True:
            wav = ready.get()
            if wav is None:
                break
            try:
                if gen == self._speak_gen:
                    _play(wav)
            finally:
                try:
                    wav.unlink(missing_ok=True)
                except OSError:
                    pass

    @Slot()
    def stop(self) -> None:
        self._speak_gen += 1
        if self._piper is not None:
            self._piper.stop()
        else:
            from .speech import _stop_playback

            _stop_playback()


__all__ = ["VoiceHub"]
