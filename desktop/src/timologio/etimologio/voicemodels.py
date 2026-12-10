"""Λήψη των ελληνικών μοντέλων φωνής **την πρώτη φορά που χρειάζονται**.

Τα μοντέλα (:mod:`localvoice`) είναι 0,4–2,6 GB: μέσα στον installer θα τον
τριπλασίαζαν και κάθε ενημέρωση θα τα ξανακατέβαζε. Κατεβαίνουν λοιπόν μία φορά,
όταν τα ζητήσει ο χρήστης, στον φάκελο δεδομένων — και μένουν εκεί.

Ασφάλεια/ακεραιότητα
--------------------
* Κάθε αρχείο κατεβαίνει από **καρφωμένη έκδοση** (commit) του Hugging Face, όχι
  από το ``main``: το περιεχόμενο δεν αλλάζει κάτω από τα πόδια μας.
* Κάθε αρχείο ελέγχεται με **SHA-256** που είναι γραμμένο εδώ· ένα αρχείο που δεν
  ταιριάζει σβήνεται και η λήψη αποτυγχάνει — ποτέ δεν φορτώνεται.
* Η λήψη συνεχίζει από εκεί που σταμάτησε (``.part`` + HTTP Range): μια διακοπή
  στα 2 από τα 2,5 GB δεν τα ξαναρχίζει από το μηδέν.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import requests

log = logging.getLogger(__name__)

#: Υποφάκελος του φακέλου δεδομένων.
ROOT_DIRNAME = "voice-models"

_HF = "https://huggingface.co/{repo}/resolve/{rev}/{name}"

STT_REPO = "myned-ai/parakeet-tdt-0.6b-v3-greek"
STT_REVISION = "c314e68a3935a5bb8e398681790ff13efb99432f"
TTS_REPO = "MaTsaou/pocket-tts-greek-onnx"
TTS_REVISION = "57b5be221c9b5ecf498ceac722522526ced82619"

_STT_COMMON = (
    ("config.json", 97, "666903c76b9798caf2c210afd4f6cd60b08a8dbf9800ec8d7a3bc0d2148ac466"),
    ("vocab.txt", 94277, "d0be650cecb4470d1b6f38236d41b3721a3cbc6b1fb9d8def04fb003abdd0f33"),
    ("nemo128.onnx", 139764, "a9fde1486ebfcc08f328d75ad4610c67835fea58c73ba57e3209a6f6cf019e9f"),
)
_STT_INT8 = (
    ("encoder-model.int8.onnx", 652281863, "e3af85d1d3029e03abaa597654dbf958e6bcb16045f39afd97bde48b7c4a7999"),
    ("decoder_joint-model.int8.onnx", 18244373, "a700e2270aaf862b0a6654725344043b60260e549ef51c0c4e23364ae76ada17"),
)
_STT_FP32 = (
    ("encoder-model.onnx", 41842955, "610b70d795b6b665a578b829e6945824ad537ccd6cfc8febf9b1de5594e83332"),
    ("encoder-model.onnx.data", 2435420160, "4b810cb0c9d38728ed5e951d85130498a635e1a53db2ebaa82c98db9361999eb"),
    ("decoder_joint-model.onnx", 72689986, "d10935bab384e57597ef22ead61e840b38193b2998a09a127e976dac242cf837"),
)
_TTS = (
    ("manifest.json", 3036, "f0891cd30f89108234566ecbc55ca3a161c402e138ec744564bcf9f92854769a"),
    ("tokenizer.model", 73639, "33f5bc407cab4d5277fee30cd880bb637f5d59a2e699938864e166caca95a361"),
    ("athina.state.safetensors", 6932280, "8a65cf24f476009c0618b4945ca37808616e683c423e3f3d5bce13494df3ca4c"),
    ("latent_input.onnx", 131537, "bc76e544854c1fc25169b2c5161f2c087c8f66da3396c7845a248b3a7f4681ce"),
    ("text_conditioner.onnx", 16388305, "f2f2db403a9bf4dd89359aed243b8b9e5eb8789b02dc727277adfbe4d9db73a9"),
    ("flow_net.onnx", 39090738, "779de8503d1f1cde48811e1c89bf2a33aac3a080828c47200b77edf6ff96f964"),
    ("mimi_decoder.onnx", 41286822, "c42e84ae52eb2e1614c5c9c53b35ac61160ee1e5abbff556699c77c25052ebdd"),
    ("flow_lm_main.onnx", 302229830, "4ce2e2f501d19adae8a2760287bf04f61ecb6fcb3b3a8fb39c362e13ab5bf127"),
)

#: Η αναφορά που ζητά η άδεια CC BY 4.0 — γράφεται δίπλα σε κάθε πακέτο.
ATTRIBUTION = {
    "stt": (
        "Parakeet TDT 0.6B v3 Greek — myned-ai "
        f"(https://huggingface.co/{STT_REPO}, revision {STT_REVISION}).\n"
        "Fine-tune του nvidia/parakeet-tdt-0.6b-v3. Άδεια: CC BY 4.0 "
        "(https://creativecommons.org/licenses/by/4.0/). Χωρίς τροποποιήσεις.\n"
    ),
    "tts": (
        "Pocket TTS Greek (6 layers) — myned-ai, βασισμένο στο kyutai/pocket-tts. "
        f"Πακέτο ONNX: MaTsaou (https://huggingface.co/{TTS_REPO}, revision {TTS_REVISION}), "
        "φωνή «Athina» από Mozilla Common Voice (CC0).\n"
        "Άδεια: CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). Χωρίς "
        "τροποποιήσεις. Η φωνή είναι συνθετική.\n"
    ),
}

#: Από τόση μνήμη και πάνω παίρνουμε την ακρίβεια fp32 της ακοής (2,5 GB, ~11 %
#: WER). Από κάτω η int8 (0,7 GB, ~13–19 %): η fp32 κρατά ~3 GB μνήμης όσο είναι
#: φορτωμένη, και σε υπολογιστή 8 GB θα έσπρωχνε τα υπόλοιπα στη σελιδοποίηση.
FP32_MIN_RAM = 12 * 1024 ** 3

ProgressFn = Callable[[int, int], None]
CancelFn = Callable[[], bool]


class DownloadCancelled(Exception):
    """Ο χρήστης σταμάτησε τη λήψη."""


@dataclass(frozen=True)
class Pack:
    key: str                    # "stt" | "tts"
    title: str
    repo: str
    revision: str
    folder: Path
    files: tuple = field(default_factory=tuple)
    variant: str = ""           # "int8" | "fp32" για την ακοή

    @property
    def total_bytes(self) -> int:
        return sum(size for _name, size, _sha in self.files)

    @property
    def marker(self) -> Path:
        return self.folder / "ready.json"

    def url(self, name: str) -> str:
        return _HF.format(repo=self.repo, rev=self.revision, name=name)


def total_ram() -> int:
    """Συνολική μνήμη του υπολογιστή (bytes)· 0 αν δεν ξέρουμε."""
    if os.name != "nt":
        try:
            return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        except (ValueError, OSError, AttributeError):
            return 0

    class _MemStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = _MemStatus()
    status.dwLength = ctypes.sizeof(_MemStatus)
    try:
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.ullTotalPhys)
    except (AttributeError, OSError):
        pass
    return 0


def stt_variant(ram: int | None = None) -> str:
    ram = total_ram() if ram is None else ram
    return "fp32" if ram >= FP32_MIN_RAM else "int8"


def root(data_dir: Path) -> Path:
    return Path(data_dir) / ROOT_DIRNAME


def stt_pack(data_dir: Path, variant: str | None = None) -> Pack:
    variant = variant or _installed_stt_variant(data_dir) or stt_variant()
    files = _STT_COMMON + (_STT_FP32 if variant == "fp32" else _STT_INT8)
    return Pack("stt", "Ελληνική αναγνώριση φωνής (Parakeet Greek)", STT_REPO,
                STT_REVISION, root(data_dir) / "stt-parakeet-el", files, variant)


def tts_pack(data_dir: Path) -> Pack:
    return Pack("tts", "Ελληνική φωνή (Pocket TTS Greek)", TTS_REPO, TTS_REVISION,
                root(data_dir) / "tts-pocket-el", _TTS)


def _installed_stt_variant(data_dir: Path) -> str:
    """Η παραλλαγή που είναι ΗΔΗ κατεβασμένη — δεν την αλλάζουμε πίσω από την πλάτη."""
    try:
        info = json.loads((root(data_dir) / "stt-parakeet-el" / "ready.json").read_text("utf-8"))
    except (OSError, ValueError):
        return ""
    return str(info.get("variant") or "")


def packs(data_dir: Path) -> dict[str, Pack]:
    return {"stt": stt_pack(data_dir), "tts": tts_pack(data_dir)}


def is_ready(pack: Pack) -> bool:
    """Όλα τα αρχεία στη θέση τους, με το σωστό μέγεθος, και επαληθευμένα."""
    if not pack.marker.exists():
        return False
    try:
        info = json.loads(pack.marker.read_text("utf-8"))
    except (OSError, ValueError):
        return False
    if info.get("revision") != pack.revision:
        return False
    for name, size, _sha in pack.files:
        target = pack.folder / name
        if not target.exists() or target.stat().st_size != size:
            return False
    return True


def missing_bytes(pack: Pack) -> int:
    """Πόσα bytes μένουν να κατέβουν (μετρά και ό,τι έχει ήδη κατέβει μισό)."""
    if is_ready(pack):
        return 0
    left = 0
    for name, size, _sha in pack.files:
        done = pack.folder / name
        part = pack.folder / (name + ".part")
        if done.exists() and done.stat().st_size == size:
            continue
        have = part.stat().st_size if part.exists() else 0
        left += max(0, size - have)
    return left


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download(pack: Pack, progress: ProgressFn | None = None,
             should_cancel: CancelFn | None = None,
             session: requests.Session | None = None) -> None:
    """Κατεβάζει ό,τι λείπει από το πακέτο και το επαληθεύει.

    ``progress(done, total)`` σε bytes για ΟΛΟ το πακέτο. Σηκώνει
    :class:`DownloadCancelled` όταν ``should_cancel()`` γίνει αληθές, και
    ``RuntimeError`` με ελληνικό μήνυμα για κάθε άλλη αποτυχία.
    """
    pack.folder.mkdir(parents=True, exist_ok=True)
    need = missing_bytes(pack)
    free = shutil.disk_usage(pack.folder).free
    if need and free < need + 200 * 1024 ** 2:
        raise RuntimeError(
            f"Δεν υπάρχει αρκετός χώρος στον δίσκο: χρειάζονται {need / 1024 ** 3:.1f} GB, "
            f"είναι ελεύθερα {free / 1024 ** 3:.1f} GB."
        )
    http = session or requests.Session()
    http.headers.setdefault("User-Agent", "ScanmyData-Suite")
    total = pack.total_bytes
    done_before = 0
    for name, size, sha in pack.files:
        target = pack.folder / name
        if target.exists() and target.stat().st_size == size:
            done_before += size
            if progress:
                progress(done_before, total)
            continue
        _fetch(pack, name, size, sha, http, done_before, total, progress, should_cancel)
        done_before += size
    (pack.folder / "ATTRIBUTION.txt").write_text(ATTRIBUTION[pack.key], "utf-8")
    pack.marker.write_text(json.dumps({
        "repo": pack.repo, "revision": pack.revision, "variant": pack.variant,
        "files": [name for name, _s, _h in pack.files],
    }, ensure_ascii=False, indent=2), "utf-8")


def _fetch(pack: Pack, name: str, size: int, sha: str, http: requests.Session,
           offset_total: int, total: int, progress: ProgressFn | None,
           should_cancel: CancelFn | None) -> None:
    target = pack.folder / name
    part = pack.folder / (name + ".part")
    have = part.stat().st_size if part.exists() else 0
    if have > size:
        part.unlink()
        have = 0
    headers = {"Range": f"bytes={have}-"} if have else {}
    try:
        with http.get(pack.url(name), headers=headers, stream=True, timeout=(15, 60)) as resp:
            if have and resp.status_code == 200:
                have = 0          # ο server αγνόησε το Range — από την αρχή
            elif resp.status_code not in (200, 206):
                raise RuntimeError(f"Ο server απάντησε {resp.status_code} για το {name}.")
            with open(part, "ab" if have else "wb") as fh:
                for block in resp.iter_content(chunk_size=1024 * 1024):
                    if should_cancel and should_cancel():
                        raise DownloadCancelled()
                    if not block:
                        continue
                    fh.write(block)
                    have += len(block)
                    if progress:
                        progress(offset_total + min(have, size), total)
    except requests.RequestException as exc:
        raise RuntimeError(f"Η λήψη διακόπηκε ({exc.__class__.__name__}). "
                           "Ξαναδοκίμασε — θα συνεχίσει από εκεί που σταμάτησε.") from exc
    if part.stat().st_size != size:
        raise RuntimeError(f"Το {name} κατέβηκε ελλιπές. Ξαναδοκίμασε — θα συνεχίσει.")
    if _sha256(part) != sha:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"Το {name} δεν πέρασε τον έλεγχο ακεραιότητας και σβήστηκε.")
    os.replace(part, target)


def remove(pack: Pack) -> None:
    """Σβήνει ένα πακέτο (π.χ. για να ελευθερωθεί χώρος)."""
    shutil.rmtree(pack.folder, ignore_errors=True)


__all__ = [
    "Pack", "DownloadCancelled", "packs", "stt_pack", "tts_pack", "is_ready",
    "missing_bytes", "download", "remove", "stt_variant", "total_ram", "root",
    "FP32_MIN_RAM", "ROOT_DIRNAME",
]
