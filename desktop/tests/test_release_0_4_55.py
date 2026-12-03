"""0.4.55 — εκτύπωση/ZIP με επιλεγμένα «σε αναμονή»: προσφέρεται λήψη τους
πρώτα, ώστε το πλήθος να είναι αυτό που διάλεξε ο χρήστης· και γρήγορη
αναζήτηση πελατών (φιλτράρισμα στη μνήμη, χωρίς ερωτήματα στη βάση ανά πλήκτρο).

Με την «Έξυπνη λήψη» κατεβαίνουν μόνο τα αχαρακτήριστα έξοδα και τα υπόλοιπα
μένουν σε αναμονή. Επιλέγοντας μαζί παραστατικά με PDF και σε αναμονή, η
εκτύπωση/εξαγωγή τα άφηνε σιωπηλά έξω.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from timologio import repo, sync  # noqa: E402
from timologio.config import Settings  # noqa: E402
from timologio.crypto import Crypto  # noqa: E402
from timologio.db import init_db  # noqa: E402
from timologio.download import NotAPdf  # noqa: E402
from timologio.models import Client, Direction, Document  # noqa: E402
from timologio.reports import documents_by_marks  # noqa: E402

VAT = "803105689"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
SRC = Path(__file__).resolve().parents[1] / "src" / "timologio"


@pytest.fixture
def setup(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    conn = init_db(tmp_path / "t.db")
    cid = repo.upsert_client(
        conn, Client(vat=VAT, label="ΠΕΛΑΤΗΣ ΟΕ", mydata_user="u", mydata_key="k" * 32),
        Crypto(tmp_path / ".enckey"))

    def doc(mark, url):
        repo.upsert_document(conn, cid, Document(
            mark=mark, invoice_type="1.1", issuer_vat="094413236", counter_vat=VAT,
            net_value=10.0, vat_amount=2.4, total_value=12.4, issue_date="2026-10-05",
            direction=Direction.INCOMING, downloading_invoice_url=url))

    doc("HAVE", "https://p.gr/a.pdf")
    doc("WAIT", "https://p.gr/b.pdf")
    doc("ESKAP", "https://www.eskap.gr/invoice/N6SAB")
    doc("NOURL", "")
    doc("EPS", "https://epsilondigital-3rdparte.epsilonnet.gr/fd/abc:1")
    path = settings.storage_root / "x" / "HAVE.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(PDF)
    repo.mark_downloaded(conn, cid, "HAVE", "x/HAVE.pdf", len(PDF), "sha")
    repo.mark_viewer_only(conn, cid, "EPS")
    conn.commit()
    yield conn, settings
    conn.close()


def _rows(conn):
    return documents_by_marks(conn, VAT, ["HAVE", "WAIT", "ESKAP", "NOURL", "EPS"])


def test_what_can_be_downloaded_now(setup):
    conn, _ = setup
    marks = {r["mark"] for r in sync.downloadable_now(_rows(conn))}
    # Έχει ήδη PDF / δεν έχει σύνδεσμο: όχι. Σε αναμονή, ΕΣΚΑΠ, Epsilon «μόνο online»: ναι.
    assert marks == {"WAIT", "ESKAP", "EPS"}


def test_download_rows_now_fetches_and_renders(setup, monkeypatch):
    conn, settings = setup

    class FakeDownloader:
        def __init__(self, _settings):
            pass

        def fetch_pdf(self, url):
            if "eskap" in url:
                raise NotAPdf(url)
            return type("R", (), {"payload": PDF})()

        def close(self):
            pass

    rendered: list[list[str]] = []

    def fake_batch(_conn, _settings, rows, **kwargs):
        rendered.append(sorted(r["mark"] for r in rows))
        return len(rows), 0, []

    monkeypatch.setattr(sync, "ProviderDownloader", FakeDownloader)
    monkeypatch.setattr(sync, "_render_viewer_batch", fake_batch)
    monkeypatch.setattr("timologio.download.headless.find_browser", lambda: Path("edge.exe"))
    monkeypatch.setattr("timologio.download.stealth.available", lambda: True)
    counts: list[tuple[int, int]] = []
    saved, left = sync.download_rows_now(conn, settings, _rows(conn),
                                         count=lambda d, t: counts.append((d, t)))
    assert (saved, left) == (3, 0)
    wait = conn.execute("SELECT status, local_path FROM documents WHERE mark='WAIT'").fetchone()
    assert wait["status"] == "downloaded" and (settings.storage_root / wait["local_path"]).exists()
    # Η ΕΣΚΑΠ στον αόρατο browser, η Epsilon χωριστά (κρυφός Chrome).
    assert rendered == [["ESKAP"], ["EPS"]]
    assert counts[-1] == (3, 3)


def _view(conn, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from timologio.gui import documents_view as dv

    QApplication.instance() or QApplication([])
    page = dv.DocumentsView(Settings(data_dir=tmp_path),
                            QSettings(str(tmp_path / "p.ini"), QSettings.Format.IniFormat))
    page.show_client(conn, VAT, "ΠΕΛΑΤΗΣ ΟΕ", "all")
    page._checked = {"HAVE", "WAIT", "NOURL"}
    return page


def _answer(name: str) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

    def click() -> None:
        for w in QApplication.topLevelWidgets():
            if isinstance(w, QMessageBox) and w.isVisible():
                w.findChild(QPushButton, name).click()
                return
        QTimer.singleShot(20, click)

    QTimer.singleShot(20, click)


def test_the_warning_offers_to_download_the_pending_ones(setup, tmp_path, monkeypatch):
    conn, _ = setup
    page = _view(conn, tmp_path)
    called: list[list[str]] = []

    def fake_download(rows):
        called.append([r["mark"] for r in rows])
        conn.execute("UPDATE documents SET status='downloaded', local_path='x/W.pdf' WHERE mark='WAIT'")
        conn.commit()
        return 1, 0

    monkeypatch.setattr(page, "_download_rows_now", fake_download)
    _answer("fetchPending")
    rows, asked = page._offer_pending_download(page._selected_rows(), "Μαζική εκτύπωση")
    assert called == [["WAIT"]]
    assert not asked
    assert {r["mark"] for r in rows if r["local_path"]} == {"HAVE", "WAIT"}
    page.close()


def test_continuing_without_them_does_not_ask_twice(setup, tmp_path):
    conn, _ = setup
    page = _view(conn, tmp_path)
    _answer("skipPending")
    rows, asked = page._offer_pending_download(page._selected_rows(), "Μαζική εκτύπωση")
    assert asked and len(rows) == 3
    page._checked = {"HAVE"}
    assert page._offer_pending_download(page._selected_rows(), "x") == (page._selected_rows(), False)
    page.close()


def test_print_and_zip_both_offer_it():
    src = (SRC / "gui" / "documents_view.py").read_text(encoding="utf-8")
    for fn in ("def _export_zip", "def _print_selected"):
        body = src[src.index(fn):]
        body = body[:body.index("\n    def ", 10)]
        assert "self._offer_pending_download(rows," in body, fn
    assert "if without and not already_asked:" in src


# ---------------------------------------------------------------------------
# Αναζήτηση πελατών
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


def test_client_search_does_not_touch_the_database(app, tmp_path, monkeypatch):
    monkeypatch.setenv("TIMOLOGIO_DATA_DIR", str(tmp_path))
    conn = init_db(tmp_path / "timologio.db")
    crypto = Crypto(tmp_path / ".enckey")
    repo.upsert_client(conn, Client(vat="123456783", label="ΑΛΦΑ ΑΕ",
                                    mydata_user="u", mydata_key="k" * 32), crypto)
    repo.upsert_client(conn, Client(vat="998877665", label="ΒΗΤΑ ΟΕ"), crypto)
    conn.commit()
    conn.close()
    from timologio.gui.main_window import MainWindow

    window = MainWindow()
    try:
        loads: list[int] = []
        original = window._load_client_data
        monkeypatch.setattr(window, "_load_client_data",
                            lambda: (loads.append(1), original())[1])
        for term, n in (("α", 2), ("αλ", 1), ("αλφα", 1), ("ζζζ", 0), ("", 2)):
            window.search.setText(term)
            assert window.table.rowCount() == n, term
        window.combo_filter.setCurrentText("Διαθέσιμοι")
        assert window.table.rowCount() == 1
        assert loads == []                     # καμία ανάγνωση της βάσης
        window.reload_clients()
        assert loads == [1]
    finally:
        window.close()
