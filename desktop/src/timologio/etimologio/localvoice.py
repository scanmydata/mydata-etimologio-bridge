"""Τοπική ελληνική ακοή και φωνή του βοηθού — ONNX Runtime, εκτός δικτύου.

Γιατί άλλαξαν οι μηχανές
------------------------
Το whisper.cpp ``small`` που κουβαλούσε ο installer έκανε λάθος σε περίπου μία
στις τρεις ελληνικές λέξεις (WER ~36 % στο FLEURS), και ο Piper ``el_GR-joy``
ακούγεται ρομποτικός. Δύο ανοιχτά μοντέλα εκπαιδευμένα ειδικά στα ελληνικά τα
ξεπερνούν με διαφορά:

* **Ακοή — Parakeet TDT 0.6B v3 Greek** (myned-ai, CC BY 4.0): 8,9 % WER στο
  Common Voice, γράφει σωστά «ς» και «;», 12–15× ταχύτερο από τον πραγματικό
  χρόνο σε CPU. Τρέχει με το ``onnx-asr``.
* **Φωνή — Pocket TTS Greek** (myned-ai, πακέτο ONNX του MaTsaou, CC BY 4.0):
  εκπαιδευμένο σε 2.400 ώρες ελληνικής ομιλίας, φυσική άρθρωση, ~3× ταχύτερο
  από τον πραγματικό χρόνο σε CPU. Ο βρόχος σύνθεσης (δείγμα → transformer →
  flow → αποκωδικοποιητής Mimi) γράφεται εδώ, όπως τον περιγράφει το πακέτο.

**Δεν μπαίνουν στον installer.** Μαζί είναι 1–3 GB· κατεβαίνουν μία φορά, την
πρώτη φορά που τα ζητά ο χρήστης (:mod:`voicemodels`), και ζουν στον φάκελο
δεδομένων — οι ενημερώσεις της εφαρμογής δεν τα ξανακατεβάζουν. Μέχρι τότε η
φωνή είναι ο Piper που ταξιδεύει με την εφαρμογή.
"""

from __future__ import annotations

import json
import logging
import os
import re
import struct
import threading
import wave
from pathlib import Path

log = logging.getLogger(__name__)

#: Συχνότητα που θέλει η αναγνώριση (16 kHz mono).
STT_RATE = 16000


def _session_options():
    import onnxruntime as ort

    opts = ort.SessionOptions()
    # Ο αυτοπαλίνδρομος βρόχος κάνει μικρούς διαδοχικούς πολλαπλασιασμούς: πάνω
    # από 4 νήματα ο συγχρονισμός κοστίζει περισσότερο απ' όσο κερδίζει.
    opts.intra_op_num_threads = max(1, min(4, os.cpu_count() or 1))
    opts.inter_op_num_threads = 1
    opts.log_severity_level = 3
    return opts


def read_wav(data: bytes) -> tuple:
    """WAV (bytes) → (float32 mono δείγματα, συχνότητα)."""
    import io

    import numpy as np

    with wave.open(io.BytesIO(data)) as w:
        rate = w.getframerate()
        channels = w.getnchannels()
        width = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError("Υποστηρίζεται μόνο WAV 16-bit.")
    audio = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    return audio, rate


def resample(audio, src: int, dst: int):
    import numpy as np

    if src == dst or len(audio) == 0:
        return audio.astype(np.float32)
    n = int(round(len(audio) * dst / src))
    return np.interp(
        np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio
    ).astype(np.float32)


def write_wav(path: Path, audio, rate: int) -> None:
    import numpy as np

    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())


# --- Ακοή -------------------------------------------------------------------


class GreekSTT:
    """Parakeet Greek μέσω ``onnx-asr``. Φορτώνει μία φορά, κλειδώνει ανά κλήση."""

    def __init__(self, folder: Path, quantization: str | None = None) -> None:
        import onnx_asr

        self._model = onnx_asr.load_model(
            "nemo-conformer-tdt", str(folder), quantization=quantization,
            sess_options=_session_options(),
        )
        self._lock = threading.Lock()

    def transcribe(self, audio, rate: int) -> str:
        samples = resample(audio, rate, STT_RATE)
        if len(samples) < STT_RATE // 4:
            return ""
        with self._lock:
            text = self._model.recognize(samples, sample_rate=STT_RATE)
        return str(text or "").strip()


# --- Φωνή -------------------------------------------------------------------


def _load_safetensors(path: Path) -> dict:
    """Ελάχιστος αναγνώστης safetensors — χωρίς το πακέτο (και χωρίς torch)."""
    import numpy as np

    raw = path.read_bytes()
    size = struct.unpack("<Q", raw[:8])[0]
    header = json.loads(raw[8:8 + size])
    base = 8 + size
    kinds = {"F32": np.float32, "I64": np.int64, "F16": np.float16}
    out = {}
    for name, meta in header.items():
        if name == "__metadata__":
            continue
        start, end = meta["data_offsets"]
        arr = np.frombuffer(raw[base + start:base + end], kinds[meta["dtype"]])
        out[name] = arr.reshape(meta["shape"]).copy()
    return out


#: Όριο token ανά κομμάτι κειμένου (όπως το πακέτο).
_MAX_TOKENS = 50


class GreekTTS:
    """Pocket TTS Greek (πακέτο ONNX, φωνή «Athina»)."""

    def __init__(self, folder: Path, voice: str = "athina") -> None:
        import numpy as np
        import onnxruntime as ort
        import sentencepiece as spm

        folder = Path(folder)
        self.manifest = json.loads((folder / "manifest.json").read_text("utf-8"))
        opts = _session_options()
        providers = ["CPUExecutionProvider"]

        def session(name: str):
            return ort.InferenceSession(str(folder / f"{name}.onnx"), opts, providers=providers)

        self._text = session("text_conditioner")
        self._latent_in = session("latent_input")
        self._lm = session("flow_lm_main")
        self._flow = session("flow_net")
        self._mimi = session("mimi_decoder")
        self._sp = spm.SentencePieceProcessor(model_file=str(folder / "tokenizer.model"))
        self.rate = int(self.manifest.get("sample_rate", 24000))
        self._layers = int(self.manifest.get("layers", 6))
        self._eos = float(self.manifest.get("eos_threshold", -4.0))
        self._min_frames = int(self.manifest.get("min_frames_before_eos", 6))
        state = _load_safetensors(folder / f"{voice}.state.safetensors")
        self._voice = []
        for i in range(self._layers):
            cache = state[f"transformer.layers.{i}.self_attn/cache"]
            offset = int(state[f"transformer.layers.{i}.self_attn/offset"].reshape(-1)[0])
            self._voice.append(np.ascontiguousarray(cache[:, :, :offset]))
        self._mimi_state = [
            tuple(0 if d is None else d for d in entry["shape"])
            for entry in self.manifest["mimi_decoder"]["state"]
        ]
        self._lock = threading.Lock()

    # Κείμενο → κομμάτια των ≤ 50 token, σε όρια προτάσεων όπου γίνεται.
    def split(self, text: str) -> list[str]:
        text = re.sub(r"\s+", " ", str(text or "")).strip()
        if not text:
            return []
        sentences = re.findall(r"[^.;!?·…]+[.;!?·…]*", text) or [text]
        chunks: list[str] = []
        current = ""
        for sentence in (s.strip() for s in sentences):
            if not sentence:
                continue
            trial = f"{current} {sentence}".strip()
            if current and len(self._sp.encode(trial)) > _MAX_TOKENS:
                chunks.append(current)
                current = sentence
            else:
                current = trial
            # Μία πρόταση μεγαλύτερη από το όριο κόβεται στα κόμματα/λέξεις.
            while len(self._sp.encode(current)) > _MAX_TOKENS:
                words = current.split(" ")
                head = ""
                for k, word in enumerate(words):
                    probe = f"{head} {word}".strip()
                    if head and len(self._sp.encode(probe)) > _MAX_TOKENS:
                        chunks.append(head)
                        current = " ".join(words[k:])
                        break
                    head = probe
                else:
                    break
        if current:
            chunks.append(current)
        # Κεφαλαίο στην αρχή ΚΑΘΕ πρότασης: το μοντέλο εκπαιδεύτηκε σε σωστά
        # στιχοθετημένο κείμενο, ενώ το speakable πεζοποιεί τα πάντα (για τον Piper).
        return [re.sub(r"(^|[.;!?…]\s+)(\w)", lambda m: m.group(1) + m.group(2).upper(), c)
                for c in chunks]

    def synthesize(self, text: str, temperature: float = 0.2, seed: int | None = None):
        """Κείμενο → float32 δείγματα στα ``self.rate`` Hz (κενό αν δεν υπάρχει λόγος)."""
        import numpy as np

        rng = np.random.default_rng(seed)
        parts = []
        gap = np.zeros(int(self.rate * 0.12), np.float32)
        with self._lock:
            for chunk in self.split(text):
                audio = self._one(chunk, temperature, rng)
                if len(audio):
                    if parts:
                        parts.append(gap)
                    parts.append(audio)
        return np.concatenate(parts) if parts else np.zeros(0, np.float32)

    def _one(self, text: str, temperature: float, rng):
        import numpy as np

        ids = np.asarray([self._sp.encode(text)], dtype=np.int64)
        if ids.shape[1] == 0:
            return np.zeros(0, np.float32)
        emb = self._text.run(None, {"tokens": ids})[0]
        past = list(self._voice)
        feeds = {"x": emb, **{f"past_{i}": past[i] for i in range(self._layers)}}
        out = self._lm.run(None, feeds)
        past = out[2:]
        latent = np.full((1, 1, 32), np.nan, np.float32)
        latents = []
        std = float(np.sqrt(max(temperature, 0.0)))
        s = np.zeros((1, 1), np.float32)
        t = np.ones((1, 1), np.float32)
        max_frames = min(1500, 12 * ids.shape[1] + 50)
        eos_at = None
        for step in range(max_frames):
            x = self._latent_in.run(None, {"latent": latent})[0]
            feeds = {"x": x, **{f"past_{i}": past[i] for i in range(self._layers)}}
            out = self._lm.run(None, feeds)
            cond, eos_logit, past = out[0], out[1], out[2:]
            noise = (rng.standard_normal((1, 32)) * std).astype(np.float32)
            velocity = self._flow.run(None, {"cond": cond, "s": s, "t": t, "x": noise})[0]
            new = (noise + velocity).astype(np.float32)
            latents.append(new)
            latent = new.reshape(1, 1, 32)
            if eos_at is None and step >= self._min_frames and float(eos_logit.reshape(-1)[0]) > self._eos:
                eos_at = step
            if eos_at is not None and step >= eos_at + 3:
                break
        seq = np.concatenate(latents, axis=0)[None].astype(np.float32)   # [1, T, 32]
        feeds = {"latent": seq, "pos": np.asarray(0, dtype=np.int64)}
        for i, shape in enumerate(self._mimi_state):
            feeds[f"state_{i}"] = np.zeros(shape, np.float32)
        audio = self._mimi.run(None, feeds)[0]
        return audio.reshape(-1).astype(np.float32)


def selftest(data_dir) -> str:
    """Σύνθεση → αναγνώριση με τα κατεβασμένα μοντέλα· «OK …» ή «FAIL …»."""
    import time

    from . import voicemodels

    data = Path(data_dir)
    tts_pack, stt_pack = voicemodels.tts_pack(data), voicemodels.stt_pack(data)
    if not (voicemodels.is_ready(tts_pack) and voicemodels.is_ready(stt_pack)):
        return "FAIL\nΤα μοντέλα δεν έχουν κατέβει σε αυτόν τον φάκελο."
    started = time.monotonic()
    tts = GreekTTS(tts_pack.folder)
    stt = GreekSTT(stt_pack.folder, "int8" if stt_pack.variant == "int8" else None)
    loaded = time.monotonic() - started
    phrase = "Γεια σας, πώς μπορώ να σας βοηθήσω;"
    audio = tts.synthesize(phrase, seed=1)
    heard = stt.transcribe(audio, tts.rate)
    ok = "βοηθήσω" in heard.lower()
    return (f"{'OK' if ok else 'FAIL'}\nload {loaded:.1f}s · variant {stt_pack.variant}\n"
            f"said:  {phrase}\nheard: {heard}\n")


__all__ = ["selftest", "GreekSTT", "GreekTTS", "read_wav", "resample", "write_wav", "STT_RATE"]
