"""Ενορχήστρωση: discover -> persist -> download.

Το GUI της Φάσης 4 θα κάθεται πάνω σε αυτό αμετάβλητο· το CLI παραμένει το
debug surface.
"""

from __future__ import annotations

import functools
import hashlib
import logging
import os
import random
import shutil
import sqlite3
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

from . import coverage, repo
from .config import Settings
from .crypto import Crypto
from .db import mark_duplicates
from .download import (
    HostPool,
    NotAPdf,
    ProviderDownloader,
    ProviderError,
    ProviderRateLimited,
    host_slot,
    is_complete_pdf,
    resolve_path,
    target_path,
    write_atomic,
)
from .download.storage import client_folder, find_client_folder, long_path
from .fiscal import discovery_window
from .models import (
    Client,
    Direction,
    DocStatus,
    Document,
    OperationCancelled,
    RunStats,
)
from .mydata import AuthError, MissingKeyError, MydataClient, MydataError
from .vies import ViesClient

log = logging.getLogger(__name__)

ProgressFn = Callable[[str], None]


def _noop(_: str) -> None:
    pass


#: Και οι δύο κατευθύνσεις. Ο λογιστής συνήθως τις θέλει μαζί, αλλά όταν κυνηγά
#: μόνο τα έξοδα ενός πελάτη, το μισό αίτημα είναι ο μισός χρόνος.
BOTH_WAYS: tuple[Direction, ...] = (Direction.INCOMING, Direction.OUTGOING)


def discover(
    conn: sqlite3.Connection,
    client: Client,
    settings: Settings,
    *,
    date_from: str,
    date_to: str,
    incremental: bool = True,
    directions: Sequence[Direction] = BOTH_WAYS,
    progress: ProgressFn = _noop,
    should_cancel: Callable[[], bool] | None = None,
) -> int:
    """Ανακαλύπτει παραστατικά και τα γράφει στη βάση. Επιστρέφει πλήθος."""
    assert client.id is not None
    found = 0

    # Οι πελάτες του Excel είναι συχνά και αντισυμβαλλόμενοι μεταξύ τους —
    # τζάμπα επωνυμίες για το μητρώο.
    repo.seed_suppliers_from_clients(conn)
    # Commit ΠΡΙΝ από το δίκτυο: μια ανοιχτή εγγραφή κρατά κλειδωμένη τη βάση
    # για όλους τους άλλους (το παράθυρο, άλλα τερματικά) όσο κρατά η κλήση
    # στην ΑΑΔΕ — και για όλη τη χρήση αυτό είναι λεπτά, όχι δευτερόλεπτα.
    conn.commit()

    with MydataClient(
        client.mydata_user, client.mydata_key, settings,
        on_wait=lambda text: progress(f"{client.vat}: {text}"),
        should_cancel=should_cancel,
    ) as api:
        for direction in directions:
            if should_cancel and should_cancel():
                break
            cursor = "0"
            if incremental and coverage.can_use_cursor(
                conn, client.id, direction, date_from, date_to
            ):
                # Ο cursor είναι ασφαλής μόνο όταν επεκτείνουμε συνεχόμενα κάτι
                # που ήδη έχουμε. Αλλιώς (π.χ. ζητάμε παλιότερη περίοδο) τα MARK
                # της είναι μικρότερα του cursor και η ΑΑΔΕ δεν θα τα έδινε.
                cursor = (
                    client.last_mark_incoming
                    if direction is Direction.INCOMING
                    else client.last_mark_outgoing
                )
            elif incremental:
                progress(
                    f"{client.vat}: νέα περίοδος — πλήρης έλεγχος {direction.value}"
                )
            if cursor != "0" and repo.needs_amount_refresh(
                conn, client.id, direction,
                coverage.to_iso(date_from), coverage.to_iso(date_to),
            ):
                # Παραστατικά από παλιότερη έκδοση, χωρίς παρακρατήσεις: ο cursor
                # δεν θα τα ξαναέφερνε ποτέ. Μία φορά από την αρχή, και τέλος.
                cursor = "0"
                progress(
                    f"{client.vat}: συμπλήρωση παρακρατήσεων — πλήρης έλεγχος "
                    f"{direction.value}"
                )

            try:
                docs = api.fetch(
                    direction, mark=cursor, date_from=date_from, date_to=date_to,
                    should_cancel=should_cancel,
                )
            except MydataError as exc:
                # Τα παραστατικά που πρόλαβαν να έρθουν κρατιούνται· ο cursor και
                # η κάλυψη ΔΕΝ προχωρούν, οπότε η επόμενη λήψη ξαναζητά την ουρά.
                partial = getattr(exc, "partial", None) or []
                if partial:
                    repo.learn_supplier_names(conn, partial)
                    for doc in partial:
                        repo.upsert_document(conn, client.id, doc)
                    conn.commit()
                    found += len(partial)
                    progress(
                        f"{client.vat}: κρατήθηκαν {len(partial)} {direction.value} "
                        "που πρόλαβαν να έρθουν"
                    )
                raise
            # Πρώτα μαθαίνουμε επωνυμίες, μετά γράφουμε: έτσι ένα παραστατικό
            # χωρίς <name> παίρνει την επωνυμία που είδαμε σε άλλο του ίδιου ΑΦΜ
            # μέσα στην ίδια παρτίδα.
            repo.learn_supplier_names(conn, docs)
            for doc in docs:
                repo.upsert_document(conn, client.id, doc)
                if doc.xml_blob:
                    _save_xml(conn, settings, client, doc)
            repo.backfill_issuer_names(conn, client.id)
            conn.commit()
            found += len(docs)
            progress(f"{client.vat}: {len(docs)} {direction.value}")

            # Ο cursor και το coverage γράφονται μόνο τώρα — μετά από καθαρό
            # τερματισμό. Αν ένα 403 έκοβε τη ροή στη μέση και δηλώναμε την
            # περίοδο καλυμμένη, η ουρά της θα χανόταν σιωπηλά για πάντα.
            marks = [d.mark for d in docs if d.mark.isdigit()]
            if marks:
                repo.advance_cursor(conn, client.id, direction, max(marks, key=int))
            coverage.record(conn, client.id, direction, date_from, date_to)
            conn.commit()

        # Το ίδιο παραστατικό διαβιβασμένο ξανά (ίδιο UID, νεότερο MARK): μένει
        # μόνο η νεότερη διαβίβαση στις λίστες και στα σύνολα.
        dups = mark_duplicates(conn, client.id)
        conn.commit()
        if dups:
            progress(f"{client.vat}: {dups} διπλές υποβολές (ίδιο παραστατικό, νέο ΜΑΡΚ) κρύφτηκαν")

        # Ο χαρακτηρισμός ζητείται πάντα για ΟΛΟ το παράθυρο, ανεξάρτητα από
        # τους cursors: ένα παραστατικό που κατέβηκε χθες μπορεί να
        # χαρακτηρίστηκε σήμερα, οπότε ένα incremental sync πρέπει να το δει.
        try:
            e3 = api.fetch_e3(mark="0", date_from=date_from, date_to=date_to,
                              should_cancel=should_cancel)
        except MydataError as exc:
            # Ο χαρακτηρισμός είναι επιπλέον πληροφορία, όχι ο σκοπός της
            # εφαρμογής — αν αποτύχει, τα PDF κατεβαίνουν κανονικά.
            log.warning("RequestE3Info απέτυχε για %s: %s", client.vat, exc)
            progress(f"{client.vat}: ο χαρακτηρισμός δεν ανακτήθηκε ({exc.message_el})")
        else:
            updated = repo.set_classifications(conn, client.id, e3)
            conn.commit()
            if updated:
                progress(f"{client.vat}: χαρακτηρισμός για {updated} παραστατικά")

    return found


def problem_text(exc: MydataError) -> str:
    """Τι να διαβάσει ο χρήστης όταν η ΑΑΔΕ δεν άφησε να ολοκληρωθεί η λήψη."""
    from .mydata.errors import RateLimitError, TransientError

    if isinstance(exc, RateLimitError):
        return (
            "Προσωρινός περιορισμός από την ΑΑΔΕ (πολλά αιτήματα σε λίγο χρόνο). "
            "Η λήψη δεν ολοκληρώθηκε — ό,τι πρόλαβε να έρθει κρατήθηκε· "
            "δοκιμάστε ξανά σε λίγα λεπτά."
        )
    if isinstance(exc, TransientError):
        return (
            "Η ΑΑΔΕ δεν απάντησε (σφάλμα ή καθυστέρηση στον server της). "
            "Δοκιμάστε ξανά σε λίγο."
        )
    return exc.message_el


def _save_xml(conn: sqlite3.Connection, settings: Settings, client: Client, doc) -> None:
    """Fallback για τα ~11% χωρίς downloadingInvoiceUrl.

    Δεν υπάρχει PDF παρόχου να κατέβει (δεν πέρασαν από κανάλι παρόχου), αλλά
    το RequestDocs μας δίνει issuer, γραμμές και σύνολα — τα κρατάμε.
    """
    assert client.id is not None and doc.xml_blob
    path = resolve_path(settings.storage_root, client.vat, doc, suffix=".xml",
                        client_label=client.label)
    if not path.exists():
        write_atomic(path, doc.xml_blob)
    repo.mark_xml_saved(
        conn, client.id, doc.mark, str(path.relative_to(settings.storage_root))
    )


def resolve_names_via_vies(
    conn: sqlite3.Connection,
    *,
    client_id: int | None = None,
    limit: int = 200,
    progress: ProgressFn = _noop,
    should_cancel: Callable[[], bool] | None = None,
) -> int:
    """Συμπληρώνει επωνυμίες από το VIES για ΑΦΜ που δεν ξέρουμε αλλιώς.

    Τρέχει μετά το backfill, οπότε ρωτάει μόνο ό,τι δεν λύθηκε από παραστατικά ή
    από τη λίστα πελατών. Κάθε ΑΦΜ ρωτιέται μία φορά — τα αποτελέσματα και οι
    αστοχίες αποθηκεύονται μόνιμα.

    Το VIES είναι η πιο αργή, σειριακή φάση (έως 200 δικτυακές κλήσεις μία-μία).
    Ελέγχουμε την ακύρωση πριν από κάθε αναζήτηση, ώστε το «Ακύρωση» να πιάνει
    μέσα σε ένα δευτερόλεπτο αντί να περιμένει να τελειώσουν όλες.
    """
    pending = repo.vats_needing_name(conn, client_id)
    if not pending:
        return 0

    resolved = 0
    progress(f"VIES: αναζήτηση {min(len(pending), limit)} επωνυμιών…")
    with ViesClient() as vies:
        for vat in pending[:limit]:
            if should_cancel and should_cancel():
                break
            name = vies.lookup(vat)
            if name:
                repo.upsert_supplier(conn, vat, name, "vies")
                resolved += 1
            else:
                repo.record_vies_miss(conn, vat)
            # Ένα commit ανά απάντηση: αλλιώς η βάση έμενε κλειδωμένη για όλες
            # τις (έως 200) αναζητήσεις στο VIES.
            conn.commit()
    if resolved:
        progress(f"VIES: βρέθηκαν {resolved} επωνυμίες")
    return resolved


def _doc_from_row(row: sqlite3.Row) -> Document:
    """Ξαναχτίζει Document από γραμμή της βάσης, για να βγει το όνομα αρχείου."""
    return Document(
        mark=row["mark"],
        invoice_type=row["invoice_type"],
        issuer_vat=row["issuer_vat"],
        issuer_name=row["issuer_name"],
        counter_vat=row["counter_vat"],
        counter_name=row["counter_name"],
        series=row["series"],
        aa=row["aa"],
        issue_date=row["issue_date"],
        total_value=row["total_value"],
    )


def _backoff(attempt: int, settings: Settings, retry_after: float | None = None) -> str:
    delay = retry_after if retry_after else min(2**attempt + random.uniform(0, 1), settings.retry_cap_seconds)
    return (datetime.now() + timedelta(seconds=delay)).strftime("%Y-%m-%d %H:%M:%S")


def _gr_to_iso(value: str) -> str:
    """«dd/MM/yyyy» -> «yyyy-MM-dd» για σύγκριση με το issue_date της βάσης.

    Ανθεκτικό: ό,τι δεν είναι έγκυρη ημερομηνία γυρίζει κενό (χωρίς φίλτρο).
    """
    try:
        return datetime.strptime(value.strip(), "%d/%m/%Y").strftime("%Y-%m-%d")
    except (ValueError, AttributeError):
        return ""


def download_pending(
    conn: sqlite3.Connection,
    client: Client,
    settings: Settings,
    *,
    stats: RunStats,
    unclassified_expenses_only: bool = False,
    date_from: str = "",
    date_to: str = "",
    retail: str = "include",
    progress: ProgressFn = _noop,
    should_cancel: Callable[[], bool] | None = None,
) -> None:
    """Κατεβάζει ό,τι εκκρεμεί για έναν πελάτη.

    ``retail``: "include" (όλα), "skip" (χωρίς τις αποδείξεις λιανικής του
    πελάτη — η κανονική λήψη) ή "only" (μόνο αυτές, όταν τις ζητήσει ο χρήστης).

    Τα workers δεν αγγίζουν sqlite: επιστρέφουν αποτέλεσμα και ο βρόχος εδώ
    (single writer) γράφει.

    Με ``unclassified_expenses_only`` (έξυπνη λήψη) κατεβαίνουν μόνο τα PDF των
    αχαρακτήριστων εξόδων — πολύ πιο γρήγορα.

    Το ``date_from``/``date_to`` (όταν δοθούν) ορίζουν ποια PDF κατεβαίνουν. Η
    ανακάλυψη καλύπτει όλη τη χρήση, οπότε η βάση έχει και παραστατικά έξω από
    το διάστημα· αυτά μένουν «σε αναμονή» για τη «Λήψη εκκρεμών».

    Η ακύρωση σταματά ΑΜΕΣΩΣ το πρόγραμμα εργασιών: παύουμε να καταναλώνουμε
    αποτελέσματα και ακυρώνουμε όσα δεν ξεκίνησαν (``cancel_futures``). Οι λίγες
    μεταφορτώσεις που τρέχουν ήδη ολοκληρώνονται στο παρασκήνιο — δεν περιμένουμε.
    """
    assert client.id is not None
    rows = repo.pending_documents(
        conn, client.id,
        unclassified_expenses_only=unclassified_expenses_only,
        client_vat=client.vat,
        date_from_iso=_gr_to_iso(date_from),
        date_to_iso=_gr_to_iso(date_to),
        retail=retail,
    )
    if not rows:
        return

    pool = HostPool(settings.max_per_host)
    downloader = ProviderDownloader(settings)

    def job(row: sqlite3.Row) -> tuple[sqlite3.Row, object]:
        host = row["provider_host"]
        try:
            with host_slot(pool, host):
                return row, downloader.fetch_pdf(row["downloading_invoice_url"])
        except Exception as exc:  # επιστρέφεται, δεν πετιέται
            return row, exc

    pool_exec = ThreadPoolExecutor(max_workers=settings.max_workers)
    try:
        futures = [pool_exec.submit(job, row) for row in rows]
        # Με τη σειρά που ΤΕΛΕΙΩΝΟΥΝ, όχι με τη σειρά της λίστας: αλλιώς ένα
        # αργό αίτημα κρατούσε πίσω την καταγραφή όλων των επόμενων — η μπάρα
        # «πάγωνε» για λεπτά και μετά έγραφε χίλια μαζί, και μια «Ακύρωση» μέσα
        # στο κενό πετούσε PDF που είχαν ήδη κατέβει.
        for fut in as_completed(futures):
            row, outcome = fut.result()
            _persist_outcome(conn, client, settings, row, outcome, stats, pool, progress)
            conn.commit()
            if should_cancel and should_cancel():
                break
    finally:
        # wait=False + cancel_futures: δεν κρεμάμε το UI περιμένοντας ό,τι τρέχει.
        pool_exec.shutdown(wait=False, cancel_futures=True)
        downloader.close()


def _persist_outcome(
    conn: sqlite3.Connection,
    client: Client,
    settings: Settings,
    row: sqlite3.Row,
    outcome: object,
    stats: RunStats,
    pool: HostPool,
    progress: ProgressFn,
) -> None:
    assert client.id is not None
    mark = row["mark"]

    if isinstance(outcome, NotAPdf):
        # Δεν είναι σφάλμα: ο πάροχος προσφέρει μόνο online προβολή, όχι PDF.
        repo.mark_viewer_only(conn, client.id, mark)
        stats.viewer_only += 1
        progress(f"  ⧉ {mark}: μόνο online προβολή στον πάροχο")
        return

    if isinstance(outcome, ProviderError):
        if isinstance(outcome, ProviderRateLimited):
            pool.throttle(row["provider_host"])
        retryable = outcome.retryable and row["retry_count"] + 1 < settings.max_retries
        repo.mark_failed(
            conn,
            client.id,
            mark,
            f"{outcome.message_el}: {outcome}",
            retryable=retryable,
            next_retry_at=_backoff(row["retry_count"] + 1, settings) if retryable else "",
        )
        stats.failed += 1
        progress(f"  ✗ {mark}: {outcome.message_el}")
        return

    if isinstance(outcome, Exception):
        repo.mark_failed(conn, client.id, mark, str(outcome), retryable=True,
                         next_retry_at=_backoff(row["retry_count"] + 1, settings))
        stats.failed += 1
        progress(f"  ✗ {mark}: {outcome}")
        return

    doc = _doc_from_row(row)
    path = resolve_path(settings.storage_root, client.vat, doc,
                        client_label=client.label)
    size, sha = write_atomic(path, outcome.payload)  # type: ignore[attr-defined]
    repo.mark_downloaded(
        conn, client.id, mark, str(path.relative_to(settings.storage_root)), size, sha
    )
    stats.pdfs_ok += 1
    progress(f"  ✓ {mark} ({size:,} B)")


def download_single(
    conn: sqlite3.Connection,
    settings: Settings,
    row: sqlite3.Row,
) -> tuple[DocStatus, str]:
    """Κατεβάζει **ένα** παραστατικό άμεσα από τον πάροχο (on-demand).

    Για διπλό-κλικ σε γραμμή «σε αναμονή»: δοκιμάζει το PDF endpoint του παρόχου
    και αρχειοθετεί, ή σημειώνει «μόνο online»/σφάλμα — ίδια λογική με το
    ``download_pending`` αλλά για μία γραμμή, χωρίς thread pool (σύγχρονο).

    Το ``row`` προέρχεται από ``documents_for`` (έχει client_id/client_vat/
    client_label). Επιστρέφει (νέα κατάσταση, μήνυμα για τον χρήστη).
    """
    url = row["downloading_invoice_url"]
    if not url:
        return DocStatus.NO_PROVIDER_URL, "Το παραστατικό δεν έχει σύνδεσμο παρόχου."

    downloader = ProviderDownloader(settings)
    try:
        result = downloader.fetch_pdf(url)
    except NotAPdf:
        repo.mark_viewer_only(conn, row["client_id"], row["mark"])
        conn.commit()
        return DocStatus.VIEWER_ONLY, "Ο πάροχος το δείχνει μόνο online."
    except ProviderError as exc:
        repo.mark_failed(
            conn, row["client_id"], row["mark"],
            f"{exc.message_el}: {exc}", retryable=exc.retryable,
        )
        conn.commit()
        status = (
            DocStatus.FAILED_RETRYABLE if exc.retryable
            else DocStatus.FAILED_PERMANENT
        )
        return status, exc.message_el
    except Exception as exc:  # noqa: BLE001
        repo.mark_failed(conn, row["client_id"], row["mark"], str(exc), retryable=True)
        conn.commit()
        return DocStatus.FAILED_RETRYABLE, str(exc)
    finally:
        downloader.close()

    doc = _doc_from_row(row)
    path = resolve_path(settings.storage_root, row["client_vat"], doc,
                        client_label=row["client_label"])
    size, sha = write_atomic(path, result.payload)
    repo.mark_downloaded(
        conn, row["client_id"], row["mark"],
        str(path.relative_to(settings.storage_root)), size, sha,
    )
    conn.commit()
    return DocStatus.DOWNLOADED, f"Ελήφθη το PDF ({size:,} B)."


#: Τι βρήκε ο έλεγχος φακέλων: (πόσα διορθώθηκαν, πόσα αρχεία λείπουν).
ReconcileResult = tuple[int, int]


def _dirs_for(issue_date: str, folders: set[Path]) -> set[str]:
    """Πού ΘΑ μπορούσε να ζει το αρχείο ενός παραστατικού: `φάκελος/έτος/μήνας`.

    Ίδιος κανόνας με το `target_path` (partition κατά ημερομηνία έκδοσης), αλλά
    χωρίς να χτιστεί όνομα αρχείου — και τα ονόματα είναι το ακριβό κομμάτι.
    """
    year, month = "0000", "00"
    if len(issue_date or "") >= 7 and issue_date[4] == "-":
        year, month = issue_date[:4], issue_date[5:7]
    return {str(folder / year / month) for folder in folders}


def _files_under(folder: Path, root: Path) -> set[str]:
    """Κάθε αρχείο κάτω από τον φάκελο, ως διαδρομή σχετική με τη ρίζα.

    Μία σάρωση αντί για ένα ερώτημα στον δίσκο ανά παραστατικό: ο φάκελος ενός
    πελάτη έχει δεκάδες υποφακέλους (έτος/μήνας) και μερικές χιλιάδες αρχεία,
    ενώ τα παραστατικά στη βάση είναι το ίδιο πλήθος — η σάρωση κοστίζει όσο
    ΕΝΑ πέρασμα, τα stat κόστιζαν όσο δύο ανά γραμμή.
    """
    if not folder.is_dir():
        return set()
    found: set[str] = set()
    for path in folder.rglob("*"):
        if path.is_file():
            try:
                found.add(str(path.relative_to(root)))
            except ValueError:  # symlink έξω από τη ρίζα — δεν μας αφορά
                continue
    return found


def reconcile_downloads(
    conn: sqlite3.Connection,
    settings: Settings,
    client_vat: str,
    *,
    progress: ProgressFn = _noop,
) -> ReconcileResult:
    """Συμφωνεί τη βάση με ό,τι υπάρχει **όντως στον φάκελο**.

    Υπάρχει γιατί η βάση και ο δίσκος μπορούν να ξεφύγουν μεταξύ τους: το PDF
    γράφεται πρώτο και η εγγραφή «ελήφθη» δεύτερη, οπότε ένα κλείσιμο της
    εφαρμογής (ή διακοπή ρεύματος) ανάμεσα στα δύο αφήνει αρχείο στον δίσκο και
    «Αναμονή» στην οθόνη. Ο χρήστης βλέπει κατεβασμένα παραστατικά που η λίστα
    επιμένει ότι δεν κατέβηκαν, και καμία «Ανανέωση» δεν το άλλαζε: ξαναδιάβαζε
    την ίδια, λάθος βάση.

    Δύο περάσματα, με **σκόπιμη ασυμμετρία**:

    * Ό,τι δεν είναι «ελήφθη» αλλά το αρχείο του υπάρχει → γίνεται «ελήφθη».
    * Ό,τι είναι «ελήφθη» αλλά λείπει το αρχείο → **μόνο μετριέται**. Ένα
      μεταφερμένο ή αρχειοθετημένο PDF δεν είναι λόγος να ξανακατέβει ο μισός
      χρόνος του πελάτη· το λέμε στον χρήστη και αποφασίζει εκείνος.

    Επιστρέφει ``(διορθώθηκαν, λείπουν)``.
    """
    # Σκέτο query αντί για `repo.get_client`: εκείνο ζητά `Crypto` για να
    # ξεκλειδώσει τα κλειδιά API, που εδώ δεν χρειάζονται καθόλου.
    client = conn.execute(
        "SELECT id, vat, label FROM clients WHERE vat = ?", (client_vat,)
    ).fetchone()
    if client is None:
        return 0, 0
    client_id, vat, label = client["id"], client["vat"], client["label"] or ""
    root = settings.storage_root
    rows = list(conn.execute(
        "SELECT * FROM documents WHERE client_id = ?", (client_id,)
    ))
    # Ποιο αρχείο ανήκει ήδη σε ποιο παραστατικό. Δύο παραστατικά μπορούν να
    # δείχνουν στο ίδιο όνομα αρχείου (ίδιος εκδότης, κενή σειρά/ΑΑ): χωρίς
    # αυτόν τον έλεγχο ένα και μόνο PDF θα σήμαινε δέκα παραστατικά ως
    # «ελήφθη» — και ο χρήστης θα νόμιζε ότι τα έχει όλα.
    claimed = {r["local_path"] for r in rows if r["local_path"]}

    # ΜΙΑ σάρωση του φακέλου, όχι δύο stat ανά παραστατικό. Ο έλεγχος τρέχει σε
    # κάθε άνοιγμα των Παραστατικών: με 8.000 εκκρεμή, το «χτίσε τη διαδρομή και
    # ρώτα τον δίσκο» κόστιζε σχεδόν δύο δευτερόλεπτα **για να μη βρει τίποτα**.
    # Και οι δύο φάκελοι: το `target_path` γράφει πάντα με τη ΣΗΜΕΡΙΝΗ επωνυμία,
    # ενώ τα παλιά αρχεία μπορεί να κάθονται σε φάκελο με την προηγούμενη (η
    # επωνυμία αλλάζει από VIES ή από νέο import). Χωρίς την ένωση, όσα ζουν
    # στον παλιό φάκελο θα μετριόνταν λανθασμένα ως «λείπουν».
    folders = {client_folder(root, vat, label), find_client_folder(root, vat, label)}
    on_disk: set[str] = set()
    for folder in folders:
        on_disk |= _files_under(folder, root)
    missing = sum(
        1 for r in rows
        if r["status"] == DocStatus.DOWNLOADED.value
        and (r["local_path"] or r["xml_path"])
        and (r["local_path"] or r["xml_path"]) not in on_disk
    )
    # Αν κάθε αρχείο του φακέλου έχει ήδη ιδιοκτήτη, δεν υπάρχει τίποτα να
    # βρεθεί — και δεν χτίζουμε ούτε μία διαδρομή.
    orphans = on_disk - claimed
    if not orphans:
        return 0, missing

    # Ένα παραστατικό μπορεί να ταιριάξει ΜΟΝΟ με αρχείο του δικού του φακέλου
    # έτους/μήνα. Κρατάμε ποιοι φάκελοι έχουν αδέσποτο αρχείο και προσπερνάμε τα
    # υπόλοιπα χωρίς να χτίσουμε διαδρομή: το `target_path` δεν είναι φθηνό, και
    # σε 8.000 γραμμές το «χτίσε και ρώτα» κόστιζε δευτερόλεπτα για ένα αρχείο.
    orphan_dirs = {str(Path(rel).parent) for rel in orphans}
    # Σχετικά με τη ρίζα, όπως και τα κλειδιά του `on_disk`.
    rel_folders = {folder.relative_to(root) for folder in folders}

    fixed = 0
    for row in rows:
        if row["status"] == DocStatus.DOWNLOADED.value:
            continue
        if not _dirs_for(row["issue_date"], rel_folders) & orphan_dirs:
            continue
        doc = _doc_from_row(row)
        # Και οι δύο υποψήφιες διαδρομές: η κανονική και εκείνη με το ΜΑΡΚ στο
        # τέλος, που χρησιμοποιεί το `resolve_path` όταν βρει σύγκρουση ονόματος.
        for path in (
            target_path(root, vat, doc, client_label=label),
            target_path(root, vat, doc, disambiguate=True, client_label=label),
        ):
            relative = str(path.relative_to(root))
            if relative not in on_disk or relative in claimed:
                continue
            if not is_complete_pdf(path):
                continue
            payload = path.read_bytes()
            size, sha = len(payload), hashlib.sha256(payload).hexdigest()
            repo.mark_downloaded(
                conn, client_id, row["mark"], relative, size, sha,
            )
            claimed.add(relative)
            fixed += 1
            progress(f"  ✓ {row['mark']}: βρέθηκε στον φάκελο")
            break
    if fixed:
        conn.commit()
    return fixed, missing


def rename_existing(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    dry_run: bool = False,
    progress: ProgressFn = _noop,
) -> tuple[int, int]:
    """Μετονομάζει ήδη κατεβασμένα αρχεία στο τρέχον σχήμα ονομάτων.

    Χρειάζεται επειδή το σχήμα άλλαξε από <MARK>_<τύπος>_<ΑΦΜ> σε
    <ΠΡΟΜΗΘΕΥΤΗΣ>_<ΑΦΜ>_<ΗΜ/ΝΙΑ>_<ΣΕΙΡΑ>_<ΑΑ>_<ΑΞΙΑ>. Επιστρέφει
    (μετονομάστηκαν, παραλείφθηκαν).
    """
    rows = list(
        conn.execute(
            """SELECT c.vat client_vat, c.label client_label, d.* FROM documents d
               JOIN clients c ON c.id = d.client_id
               WHERE d.local_path <> '' OR d.xml_path <> ''"""
        )
    )
    renamed = skipped = 0
    for row in rows:
        label = row["client_label"] or ""
        for column, suffix in (("local_path", ".pdf"), ("xml_path", ".xml")):
            stored = row[column]
            if not stored:
                continue
            current = settings.storage_root / stored
            if not current.exists():
                skipped += 1
                continue

            doc = _doc_from_row(row)
            wanted = target_path(settings.storage_root, row["client_vat"], doc, suffix,
                                 client_label=label)
            if wanted == current:
                continue
            if wanted.exists():
                wanted = target_path(
                    settings.storage_root, row["client_vat"], doc, suffix,
                    disambiguate=True, client_label=label,
                )
                if wanted.exists():
                    skipped += 1
                    continue

            if dry_run:
                progress(f"  {current.name}\n    -> {wanted.name}")
                renamed += 1
                continue

            wanted.parent.mkdir(parents=True, exist_ok=True)
            os.replace(long_path(current), long_path(wanted))
            conn.execute(
                f"UPDATE documents SET {column}=?, updated_at=datetime('now')"
                " WHERE client_id=? AND mark=?",
                (str(wanted.relative_to(settings.storage_root)), row["client_id"],
                 row["mark"]),
            )
            renamed += 1
    if not dry_run:
        conn.commit()
        _remove_empty_dirs(settings.storage_root)
    return renamed, skipped


def _remove_empty_dirs(root: Path) -> None:
    """Καθαρίζει φακέλους που άδειασαν μετά τη μετονομασία.

    Χωρίς αυτό, μια αλλαγή σχήματος (π.χ. «123456783» -> «123456783 ΔΕΙΓΜΑ ΕΜΠΟΡΙΚΗ»)
    αφήνει πίσω δεκάδες άδειους φακέλους που μπερδεύουν τον χρήστη.
    """
    if not root.exists():
        return
    for path in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if path.is_dir():
            try:
                next(path.iterdir())
            except StopIteration:
                path.rmdir()
            except OSError:
                pass


def sync_client(
    conn: sqlite3.Connection,
    client: Client,
    settings: Settings,
    *,
    date_from: str,
    date_to: str,
    incremental: bool = True,
    directions: Sequence[Direction] = BOTH_WAYS,
    use_vies: bool = True,
    unclassified_expenses_only: bool = False,
    whole_year: bool = True,
    progress: ProgressFn = _noop,
    should_cancel: Callable[[], bool] | None = None,
) -> RunStats:
    stats = RunStats()
    # Τα στοιχεία (σύνολα, χαρακτηρισμός, παρακρατήσεις) ζητούνται για ΟΛΗ τη
    # χρήση ως σήμερα· το διάστημα του χρήστη ορίζει μόνο ποια PDF κατεβαίνουν.
    # Αλλιώς τα έσοδα/έξοδα της ανάλυσης θα ήταν όσα έτυχε να ζητηθούν.
    disc_from, disc_to = (
        discovery_window(date_from, date_to) if whole_year else (date_from, date_to)
    )
    if (disc_from, disc_to) != (date_from, date_to):
        progress(
            f"{client.vat}: στοιχεία όλης της χρήσης {disc_from} – {disc_to}, "
            f"PDF για {date_from} – {date_to}"
        )
    try:
        stats.docs_found = discover(
            conn,
            client,
            settings,
            date_from=disc_from,
            date_to=disc_to,
            incremental=incremental,
            directions=directions,
            progress=progress,
            should_cancel=should_cancel,
        )
    except OperationCancelled:
        # Ο χρήστης ακύρωσε στη μέση της ανακάλυψης — όχι σφάλμα. Ο cursor δεν
        # έχει προχωρήσει για την τρέχουσα κατεύθυνση, οπότε τίποτα δεν χάνεται.
        progress(f"{client.vat}: ακυρώθηκε")
        return stats
    except MissingKeyError:
        stats.skipped += 1
        progress(f"{client.vat}: Λείπει κλειδί API")
        return stats
    except AuthError as exc:
        # Μόνο αυτός ο πελάτης σταματά· ο cursor μένει ως έχει.
        stats.failed += 1
        stats.problem = exc.message_el
        progress(f"{client.vat}: {exc.message_el}")
        return stats
    except MydataError as exc:
        stats.failed += 1
        stats.problem = problem_text(exc)
        progress(f"{client.vat}: {stats.problem}")
        return stats

    assert client.id is not None

    if should_cancel and should_cancel():
        progress(f"{client.vat}: ακυρώθηκε")
        return stats

    # Το VIES καλύπτει ό,τι δεν έδωσαν τα παραστατικά ούτε η λίστα πελατών, ώστε
    # τα ονόματα αρχείων να έχουν επωνυμία και όχι σκέτο ΑΦΜ. Μετά από αυτό
    # ξαναγεμίζουμε τα κενά, πριν χτιστούν τα ονόματα των αρχείων.
    if use_vies:
        try:
            if resolve_names_via_vies(conn, client_id=client.id, progress=progress,
                                      should_cancel=should_cancel):
                repo.backfill_issuer_names(conn, client.id)
                conn.commit()
        except OperationCancelled:
            progress(f"{client.vat}: ακυρώθηκε")
            return stats
        except Exception as exc:  # το VIES δεν είναι ποτέ λόγος να χαλάσει η λήψη
            log.warning("VIES: %s", exc)

    if should_cancel and should_cancel():
        progress(f"{client.vat}: ακυρώθηκε")
        return stats

    # Αυτόματη επανάληψη: όσα «κόλλησαν» ως σφάλμα αλλά έχουν σύνδεσμο (π.χ. ο
    # πάροχος ήταν στιγμιαία εκτός) ξαναμπαίνουν στην ουρά και ξαναδοκιμάζονται
    # τώρα — χωρίς να χρειάζεται να κάνει κάτι ο χρήστης.
    requeued = repo.requeue_errors(conn, client.id)
    # Πάντα commit: το UPDATE ανοίγει συναλλαγή ακόμη κι όταν δεν αλλάζει
    # γραμμή, και θα έμενε ανοιχτή όσο μιλάμε με τους παρόχους.
    conn.commit()
    if requeued:
        progress(f"{client.vat}: επανάληψη λήψης για {requeued} με σφάλμα")

    stats.no_url = int(
        conn.execute(
            "SELECT COUNT(*) c FROM documents WHERE client_id=? AND status='no_provider_url'",
            (client.id,),
        ).fetchone()["c"]
    )
    download_pending(
        conn, client, settings, stats=stats,
        unclassified_expenses_only=unclassified_expenses_only,
        date_from=date_from, date_to=date_to,
        retail="skip",
        progress=progress, should_cancel=should_cancel,
    )
    _auto_render_pass(
        conn, client, settings, stats=stats,
        unclassified_expenses_only=unclassified_expenses_only,
        date_from=date_from, date_to=date_to,
        progress=progress, should_cancel=should_cancel,
    )
    return stats


def _auto_render_pass(
    conn: sqlite3.Connection,
    client: Client,
    settings: Settings,
    *,
    stats: RunStats,
    progress: ProgressFn,
    should_cancel: Callable[[], bool] | None,
    unclassified_expenses_only: bool = False,
    date_from: str = "",
    date_to: str = "",
) -> None:
    """Κατεβάζει ΜΟΝΟ ΤΟΥ όσα ο πάροχος δίνει μόνο ως σελίδα — όταν γίνεται.

    Ακολουθεί τα ίδια όρια με τα PDF της λήψης (διάστημα, έξυπνη λήψη).

    Η ΕΣΚΑΠ (και όποιος άλλος μπει στο ``AUTO_RENDER_HOSTS``) δεν έχει αρχείο
    PDF: δίνει εκτυπώσιμη σελίδα. Μέχρι τώρα αυτά έμεναν «μόνο online» και ο
    λογιστής άνοιγε τον σύνδεσμο στον browser και έκανε «Αποθήκευση ως» ένα-ένα.
    Η σελίδα όμως στοιχειοθετείται κανονικά σε αόρατο browser, χωρίς κανέναν
    έλεγχο «είστε άνθρωπος», οπότε η λήψη γίνεται εδώ, μέσα στο ίδιο κατέβασμα.

    Ό,τι χρειάζεται Edge/Chrome και δεν τα βρίσκει, μένει «μόνο online» όπως
    πριν — με μήνυμα, όχι σφάλμα.
    """
    from .download.headless import find_browser
    from .download.provider import is_auto_renderable

    assert client.id is not None
    rows = [
        row
        for row in repo.viewer_only_documents(
            conn, [client.vat],
            unclassified_expenses_only=unclassified_expenses_only,
            date_from_iso=_gr_to_iso(date_from), date_to_iso=_gr_to_iso(date_to),
        )
        if is_auto_renderable(row["downloading_invoice_url"])
        or _is_epsilon_docviewer(row["provider_host"], row["downloading_invoice_url"])
    ]
    if not rows or (should_cancel and should_cancel()):
        return
    if find_browser() is None:
        progress(
            f"  ⧉ {len(rows)} παραστατικά χρειάζονται Edge ή Chrome για να γίνουν PDF"
        )
        return

    progress(f"{client.vat}: {len(rows)} παραστατικά γίνονται PDF από τη σελίδα τους")
    # Κανένα ορατό παράθυρο εδώ (τρέχει μέσα σε κανονική λήψη). Οι σελίδες
    # χωρίς έλεγχο «είστε άνθρωπος» → αόρατος browser. Η Epsilon (Turnstile)
    # → stealth Chrome ΕΚΤΟΣ ΟΘΟΝΗΣ, ΚΑΤΕΥΘΕΙΑΝ: ο αόρατος δεν την περνά ποτέ
    # και έτρωγε ~43″ ανά παραστατικό πριν φτάσει στο stealth (μισή ώρα για 43).
    eps, others = _split_epsilon(rows)
    saved = failed = 0
    remaining: list[sqlite3.Row] = []
    if others:
        saved, failed, remaining = _render_viewer_batch(
            conn, settings, others, headed=False, patient=False, timeout=30.0,
            progress=progress, should_cancel=should_cancel,
        )
    if eps and not (should_cancel and should_cancel()):
        from .download.stealth import StealthRenderer

        progress(f"  ▶ {len(eps)} παραστατικά Epsilon: λήψη με κρυφό Chrome (stealth)")
        s2, f2, left = _render_viewer_batch(
            conn, settings, eps, headed=False, patient=False, timeout=60.0,
            progress=progress, should_cancel=should_cancel,
            stealth_cls=functools.partial(StealthRenderer, hidden=True),
        )
        saved += s2
        failed += f2
        remaining += left
    elif eps:
        remaining += eps
    stats.pdfs_ok += saved
    stats.viewer_only = max(0, stats.viewer_only - saved)
    stats.failed += failed
    if remaining:
        progress(f"  ⧉ {len(remaining)} παραστατικά παραμένουν μόνο online")


def download_backlog(
    conn: sqlite3.Connection,
    client: Client,
    settings: Settings,
    *,
    retail: str = "include",
    date_from: str = "",
    date_to: str = "",
    progress: ProgressFn = _noop,
    should_cancel: Callable[[], bool] | None = None,
) -> RunStats:
    """Κατεβάζει ΟΣΑ εκκρεμούν για έναν πελάτη — χωρίς καμία κλήση στην ΑΑΔΕ.

    Με ``retail="only"`` (και διάστημα) κατεβαίνουν μόνο οι αποδείξεις λιανικής
    του πελάτη: η απάντηση «ναι» στην ερώτηση του τέλους της λήψης.

    Τα παραστατικά ανακαλύπτονται και κατεβαίνουν στο ίδιο πέρασμα· ό,τι δεν
    προλάβει να κατέβει (ακύρωση, κλείσιμο, «έξυπνη λήψη» που αφήνει απ' έξω τα
    χαρακτηρισμένα) έμενε «σε αναμονή» για πάντα — κανείς δεν το ξαναζητούσε,
    και ο λογιστής έβλεπε παραστατικά χωρίς PDF χωρίς να ξέρει γιατί.

    Εδώ η ουρά αδειάζει: μόνο οι πάροχοι, χωρίς ανακάλυψη, χωρίς VIES, χωρίς
    φίλτρα — οπότε είναι και γρήγορο.
    """
    stats = RunStats()
    assert client.id is not None
    requeued = repo.requeue_errors(conn, client.id)
    # Πάντα commit: το UPDATE ανοίγει συναλλαγή ακόμη κι όταν δεν αλλάζει
    # γραμμή, και θα έμενε ανοιχτή όσο μιλάμε με τους παρόχους.
    conn.commit()
    if requeued:
        progress(f"{client.vat}: επανάληψη λήψης για {requeued} με σφάλμα")
    download_pending(
        conn, client, settings, stats=stats,
        retail=retail, date_from=date_from, date_to=date_to,
        progress=progress, should_cancel=should_cancel,
    )
    if retail != "only":
        _auto_render_pass(
            conn, client, settings, stats=stats,
            date_from=date_from, date_to=date_to,
            progress=progress, should_cancel=should_cancel,
        )
    return stats


class AllBrowsersFailed(Exception):
    """Κανένας από τους διαθέσιμους browsers δεν άνοιξε."""


def _open_renderer_with_fallback(
    browsers, browser_idx, *, headed, should_cancel, progress, profile_dir=None,
    stealth_cls=None,
):
    """Ανοίγει renderer δοκιμάζοντας τους browsers με τη σειρά (Edge → Chrome).

    Επιστρέφει (renderer, νέος_δείκτης). Αν ο πρώτος δεν ξεκινά («σφάλμα
    browser»), δοκιμάζει τον επόμενο· έτσι ο χρήστης δεν κολλάει επειδή π.χ. ο
    Edge έχει πρόβλημα. Πετά ``HeadlessCancelled`` σε ακύρωση, ή
    ``AllBrowsersFailed`` αν κανένας δεν ανοίξει.

    ``profile_dir`` (προαιρετικό): μόνιμος φάκελος προφίλ ώστε να διατηρείται η
    σύνδεση του χρήστη στον πάροχο. Δίνεται ξεχωριστός υποφάκελος ανά browser,
    γιατί το ίδιο προφίλ δεν μοιράζεται ανάμεσα σε Edge και Chrome.
    """
    from .download.headless import HeadlessCancelled, HeadlessError, HeadlessRenderer

    # Stealth mode (undetected-chromedriver): one Chrome, no browser list — UC
    # launches/patches its own. On init failure treat as «σs all browsers failed».
    if stealth_cls is not None:
        try:
            per_profile = str(Path(profile_dir) / "uc") if profile_dir else None
            return stealth_cls(should_cancel=should_cancel,
                               profile_dir=per_profile), browser_idx
        except HeadlessCancelled:
            raise
        except HeadlessError as exc:
            log.warning("Stealth browser δεν άνοιξει: %s", exc)
            raise AllBrowsersFailed()

    idx = browser_idx
    while idx < len(browsers):
        try:
            per_browser_profile = (
                str(Path(profile_dir) / browsers[idx].stem) if profile_dir else None
            )
            renderer = HeadlessRenderer(
                browser=browsers[idx], headed=headed, should_cancel=should_cancel,
                profile_dir=per_browser_profile,
            )
            if idx > browser_idx:
                progress(f"  ↻ δοκιμή με {browsers[idx].name}")
            return renderer, idx
        except HeadlessCancelled:
            raise
        except HeadlessError as exc:
            log.warning("Ο browser %s δεν άνοιξε: %s", browsers[idx].name, exc)
            idx += 1
    raise AllBrowsersFailed()


def _is_epsilon_docviewer(host: str, url: str) -> bool:
    """Είναι Epsilon DocViewer (client-side PDF μέσω κουμπιού «Αποθήκευση ως PDF»);"""
    blob = f"{host or ''} {url or ''}".lower()
    return "epsilonnet.gr" in blob


def _split_epsilon(rows: list[sqlite3.Row]) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    """(Epsilon για stealth, υπόλοιπα). Χωρίς stealth (λείπει Chrome ή το
    πακέτο) όλα πάνε στον αόρατο browser, όπως πριν."""
    from .download.stealth import available as stealth_available

    eps = [r for r in rows
           if _is_epsilon_docviewer(r["provider_host"], r["downloading_invoice_url"])]
    if not eps or not stealth_available():
        return [], list(rows)
    marks = {r["mark"] for r in eps}
    return eps, [r for r in rows if r["mark"] not in marks]


def _render_target_url(url: str) -> str:
    """Ποιο URL να τυπώσει ο browser σε PDF για ένα «μόνο online» παραστατικό.

    Συνήθως το ίδιο το ``downloading_invoice_url``. Εξαίρεση η **eskap.gr**: η
    σελίδα του παραστατικού έχει μενού/κουμπιά και θα τυπωνόταν ολόκληρη· εκεί
    γυρίζουμε στην «καθαρή» εκτυπώσιμη σελίδα (``/invoice_print.php?…``) ώστε το
    PDF να είναι μόνο το τιμολόγιο. Αν κάτι αποτύχει, μένουμε στο αρχικό URL.
    """
    try:
        from .download.provider import eskap_print_url

        printable = eskap_print_url(url)
    except Exception:  # noqa: BLE001 — ποτέ δεν μπλοκάρει το render
        printable = None
    return printable or url


def _render_viewer_batch(
    conn: sqlite3.Connection,
    settings: Settings,
    rows: list[sqlite3.Row],
    *,
    headed: bool,
    patient: bool,
    timeout: float,
    progress: ProgressFn,
    should_cancel: Callable[[], bool] | None,
    on_done: Callable[[], None] | None = None,
    profile_dir: str | None = None,
    stealth_cls: Callable | None = None,
) -> tuple[int, int, list[sqlite3.Row]]:
    """Αποδίδει μια παρτίδα «μόνο online» **σειριακά, με έναν browser**.

    Επιστρέφει (αποθηκεύτηκαν, σφάλματα, όσα έμειναν κενά/ακυρώθηκαν).

    Σκόπιμα ΕΝΑΣ browser και σειριακά — όχι πολλοί παράλληλοι: κάθε headless
    Chrome/Edge είναι βαρύς (renderer + GPU + utility διεργασίες), και πέντε μαζί
    «πάγωναν» αδύναμα μηχανήματα. Ένας browser σε χαμηλή προτεραιότητα, που
    επαναχρησιμοποιείται σε όλες τις σελίδες, είναι σταθερός και αρκετά γρήγορος.

    Η ακύρωση γίνεται αισθητή σε <0.5s: ελέγχεται πριν από κάθε σελίδα και μέσα
    στην αναμονή απόδοσης (``render_pdf(should_cancel=…)`` -> ``HeadlessCancelled``).
    """
    from .download.headless import (
        HeadlessCancelled,
        HeadlessError,
        HeadlessRenderer,
        find_browsers,
    )

    saved = failed = 0
    remaining: list[sqlite3.Row] = []
    renderer: HeadlessRenderer | None = None
    # Fallback browsers: αν ο πρώτος (Edge) δεν ανοίγει — «σφάλμα browser» —
    # δοκιμάζουμε τον επόμενο (Chrome). Ο δείκτης προχωρά μόνιμα ώστε να μην
    # ξαναδοκιμάζουμε browser που ήδη απέτυχε να ξεκινήσει.
    browsers = [] if stealth_cls is not None else find_browsers()
    browser_idx = 0
    cancelled = False
    # Προσωρινός φάκελος όπου κατεβάζει ο browser τα PDF του κουμπιού του παρόχου
    # (Epsilon). Καθαρίζεται στο τέλος.
    download_dir = Path(tempfile.mkdtemp(prefix="tl_dl_"))
    try:
        for i, row in enumerate(rows):
            label = row["client_label"] or row["client_vat"]
            if cancelled or (should_cancel and should_cancel()):
                cancelled = True
                remaining.append(row)
                continue
            # Ο browser ανοίγει μόλις χρειαστεί (lazily) — αν όλα ακυρωθούν πριν
            # ξεκινήσουμε, δεν ανοίγει καθόλου. Η ίδια η εκκίνηση είναι ακυρώσιμη.
            try:
                if renderer is None:
                    progress(
                        "  … άνοιγμα browser"
                        + (" (ορατός)" if headed else " (αόρατος)")
                        + " — η πρώτη εκκίνηση μπορεί να αργήσει λίγο…"
                    )
                    renderer, browser_idx = _open_renderer_with_fallback(
                        browsers, browser_idx, headed=headed,
                        should_cancel=should_cancel, progress=progress,
                        profile_dir=profile_dir, stealth_cls=stealth_cls,
                    )
                raw_url = row["downloading_invoice_url"]
                # Τι γίνεται ΤΩΡΑ — αλλιώς το παράθυρο έμενε στο «άνοιγμα
                # browser» όσο φόρτωνε η σελίδα του πρώτου παραστατικού.
                progress(
                    f"  … {i + 1}/{len(rows)} {label}: φόρτωση σελίδας "
                    f"{row['provider_host'] or urlparse(raw_url).netloc}…"
                )
                if headed and _is_epsilon_docviewer(row["provider_host"], raw_url):
                    # Epsilon: το επίσημο PDF φτιάχνεται μέσα στον browser όταν
                    # πατηθεί το κουμπί «Αποθήκευση ως PDF». Το πατάμε εμείς (όπως
                    # ο χρήστης) στο ΟΡΑΤΟ παράθυρο και πιάνουμε το αρχείο. Αν δεν
                    # βρεθεί/δεν κατέβει, πέφτουμε στο print-to-PDF της σελίδας.
                    pdf = renderer.save_via_button(
                        raw_url, download_dir, render_timeout=timeout,
                        should_cancel=should_cancel,
                    )
                    if pdf is None and not (should_cancel and should_cancel()):
                        pdf = renderer.render_pdf(
                            _render_target_url(raw_url), patient=patient,
                            timeout=timeout, should_cancel=should_cancel,
                        )
                else:
                    pdf = renderer.render_pdf(
                        _render_target_url(raw_url),
                        patient=patient, timeout=timeout, should_cancel=should_cancel,
                    )
            except HeadlessCancelled:
                cancelled = True
                remaining.append(row)
                continue
            except AllBrowsersFailed:
                # Κανένας browser δεν άνοιξε — δεν έχει νόημα να δοκιμάσουμε τις
                # υπόλοιπες γραμμές. Μένουν «μόνο online».
                failed += 1
                if on_done is not None:
                    on_done()
                progress(f"  ✗ {label}: σφάλμα browser (δοκιμάστηκαν όλοι)")
                remaining.extend(rows[i + 1:])
                break
            except HeadlessError as exc:
                failed += 1
                if on_done is not None:
                    on_done()
                log.warning("Render απέτυχε (%s): %s", row["mark"], exc)
                progress(f"  ✗ {label}: σφάλμα browser")
                continue
            if pdf is None:
                remaining.append(row)
                continue
            doc = _doc_from_row(row)
            path = resolve_path(settings.storage_root, row["client_vat"], doc,
                                client_label=row["client_label"])
            size, sha = write_atomic(path, pdf)
            repo.mark_downloaded(
                conn, row["client_id"], row["mark"],
                str(path.relative_to(settings.storage_root)), size, sha,
            )
            conn.commit()
            saved += 1
            if on_done is not None:
                on_done()
            progress(f"  ✓ {label}: PDF ({size:,} B)")
    finally:
        if renderer is not None:
            try:
                renderer.close()
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(download_dir, ignore_errors=True)
    return saved, failed, remaining


def _direct_fetch_batch(
    conn: sqlite3.Connection,
    settings: Settings,
    rows: list[sqlite3.Row],
    *,
    progress: ProgressFn,
    should_cancel: Callable[[], bool] | None,
    on_done: Callable[[], None] | None = None,
) -> tuple[int, list[sqlite3.Row]]:
    """Δοκιμάζει **άμεση** λήψη PDF πριν καν ανοίξει browser.

    Κάποιοι πάροχοι που φαίνονται «μόνο online» έχουν στην πραγματικότητα άμεσο
    PDF endpoint — επιβεβαιωμένο στη **Megasoft** (``…/qr?QrCode=…/pdf`` ->
    application/pdf). Το κερδίζουμε εδώ γρήγορα, χωρίς browser. Ό,τι επιστρέφει
    HTML/σφάλμα (etimologiera, Epsilon…) πάει στα browser περάσματα.

    Επιστρέφει (αποθηκεύτηκαν, όσα έμειναν).
    """
    from .download.provider import is_auto_renderable

    saved = 0
    remaining: list[sqlite3.Row] = []
    # Όσοι πάροχοι ξέρουμε ότι δίνουν ΜΟΝΟ σελίδα (ΕΣΚΑΠ, Alpha Ψηφιακή) δεν
    # ρωτιούνται καν: πάνε κατευθείαν στον browser.
    probe = [r for r in rows if not is_auto_renderable(r["downloading_invoice_url"])]
    if len(probe) < len(rows):
        remaining.extend(r for r in rows if is_auto_renderable(r["downloading_invoice_url"]))
    if not probe:
        return 0, remaining
    progress(f"  … έλεγχος για άμεσο PDF στον πάροχο ({len(probe)} παραστατικά)…")

    def fetch(row: sqlite3.Row):
        # Ένα session ανά αίτημα: τα requests.Session δεν μοιράζονται με
        # ασφάλεια ανάμεσα σε threads.
        if should_cancel and should_cancel():
            return None
        downloader = ProviderDownloader(settings)
        try:
            return downloader.fetch_pdf(row["downloading_invoice_url"])
        except Exception:  # noqa: BLE001 — HTML/σφάλμα: δοκίμασε browser μετά
            return None
        finally:
            downloader.close()

    # Παράλληλα (μόνο το δίκτυο): σειριακά, 50 σελίδες × λίγα δευτερόλεπτα η
    # καθεμία κρατούσαν τον χρήστη μπροστά σε «άνοιγμα browser» για λεπτά. Η
    # εγγραφή στη βάση μένει εδώ, στο ίδιο thread.
    with ThreadPoolExecutor(max_workers=6) as pool:
        for n, (row, result) in enumerate(zip(probe, pool.map(fetch, probe)), 1):
            if n % 10 == 0 and n < len(probe):
                progress(f"  … έλεγχος για άμεσο PDF: {n}/{len(probe)}")
            if result is None:
                remaining.append(row)
                continue
            label = row["client_label"] or row["client_vat"]
            doc = _doc_from_row(row)
            path = resolve_path(settings.storage_root, row["client_vat"], doc,
                                client_label=row["client_label"])
            size, sha = write_atomic(path, result.payload)  # type: ignore[attr-defined]
            repo.mark_downloaded(
                conn, row["client_id"], row["mark"],
                str(path.relative_to(settings.storage_root)), size, sha,
            )
            conn.commit()
            saved += 1
            if on_done is not None:
                on_done()  # τερματικό: αυτό δεν πάει στα browser περάσματα
            progress(f"  ✓ {label}: PDF άμεσα από τον πάροχο ({size:,} B)")
    return saved, remaining


#: Καταστάσεις που μια λήψη «τώρα» μπορεί να τις κάνει PDF: σε αναμονή (π.χ.
#: έμειναν εκτός «Έξυπνης λήψης») ή αποτυχίες που αξίζει να ξαναδοκιμαστούν.
_FETCHABLE = (DocStatus.PENDING, DocStatus.FAILED_RETRYABLE, DocStatus.FAILED_PERMANENT)


def _renderable(row: sqlite3.Row) -> bool:
    from .download.provider import is_auto_renderable

    url = row["downloading_invoice_url"] or ""
    return bool(url) and (is_auto_renderable(url)
                          or _is_epsilon_docviewer(row["provider_host"] or "", url))


def downloadable_now(rows: Sequence[sqlite3.Row]) -> list[sqlite3.Row]:
    """Όσα από τα ``rows`` δεν έχουν ακόμη PDF αλλά μπορεί να το πάρουν τώρα.

    Σε αναμονή / αποτυχία με σύνδεσμο παρόχου, και «μόνο online» που γίνονται
    PDF μόνα τους (ΕΣΚΑΠ, Alpha Ψηφιακή, Epsilon). Όχι όσα δεν έχουν σύνδεσμο ή
    θέλουν τον χρήστη μπροστά σε browser.
    """
    out = []
    for r in rows:
        if r["local_path"]:
            continue
        status = r["status"]
        if status in _FETCHABLE and r["downloading_invoice_url"]:
            out.append(r)
        elif status == DocStatus.VIEWER_ONLY and _renderable(r):
            out.append(r)
    return out


def download_rows_now(
    conn: sqlite3.Connection,
    settings: Settings,
    rows: Sequence[sqlite3.Row],
    *,
    progress: ProgressFn = _noop,
    count: Callable[[int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> tuple[int, int]:
    """Κατεβάζει ΤΩΡΑ συγκεκριμένα παραστατικά (π.χ. τα επιλεγμένα για εκτύπωση).

    Πρώτα το PDF του παρόχου, γρήγορα και παράλληλα· ό,τι ο πάροχος δείχνει μόνο
    ως σελίδα και γίνεται PDF μόνο του, περνά από τον αόρατο browser (η Epsilon
    από τον κρυφό Chrome) — όπως στην κανονική λήψη. Επιστρέφει (πόσα έγιναν PDF,
    πόσα έμειναν χωρίς).
    """
    rows = downloadable_now(rows)
    total = len(rows)
    if not total:
        return 0, 0
    done = 0

    def tick() -> None:
        if count:
            count(done, total)

    tick()
    saved = 0
    direct = [r for r in rows if r["status"] in _FETCHABLE and not _renderable(r)]
    render = [r for r in rows if _renderable(r)]
    if direct:
        progress(f"Λήψη {len(direct)} PDF από τον πάροχο…")
        # Το ίδιο το δίκτυο σε νήματα· η βάση μόνο από ΑΥΤΟ το νήμα (sqlite).
        def fetch(row: sqlite3.Row):
            downloader = ProviderDownloader(settings)
            try:
                return row, downloader.fetch_pdf(row["downloading_invoice_url"]), None
            except Exception as exc:  # noqa: BLE001 — καταγράφεται ανά γραμμή
                return row, None, exc
            finally:
                downloader.close()

        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(fetch, r) for r in direct]
            for fut in as_completed(futures):
                row, result, exc = fut.result()
                done += 1
                if isinstance(exc, NotAPdf):
                    repo.mark_viewer_only(conn, row["client_id"], row["mark"])
                elif isinstance(exc, ProviderError):
                    repo.mark_failed(conn, row["client_id"], row["mark"],
                                     f"{exc.message_el}: {exc}", retryable=exc.retryable)
                elif exc is not None:
                    repo.mark_failed(conn, row["client_id"], row["mark"], str(exc),
                                     retryable=True)
                else:
                    doc = _doc_from_row(row)
                    path = resolve_path(settings.storage_root, row["client_vat"], doc,
                                        client_label=row["client_label"])
                    size, sha = write_atomic(path, result.payload)
                    repo.mark_downloaded(conn, row["client_id"], row["mark"],
                                         str(path.relative_to(settings.storage_root)),
                                         size, sha)
                    saved += 1
                conn.commit()
                tick()
                if should_cancel and should_cancel():
                    for f in futures:
                        f.cancel()
                    break
    if render and not (should_cancel and should_cancel()):
        from .download.headless import find_browser

        if find_browser() is None:
            progress(f"{len(render)} παραστατικά χρειάζονται Edge ή Chrome για να γίνουν PDF")
        else:
            eps, others = _split_epsilon(render)
            base = done
            if others:
                progress(f"{len(others)} παραστατικά γίνονται PDF από τη σελίδα τους…")
                s1, _f1, _left = _render_viewer_batch(
                    conn, settings, others, headed=False, patient=False, timeout=30.0,
                    progress=progress, should_cancel=should_cancel,
                )
                saved += s1
                done = base + len(others)
                tick()
            if eps and not (should_cancel and should_cancel()):
                from .download.stealth import StealthRenderer

                progress(f"{len(eps)} παραστατικά Epsilon: λήψη με κρυφό Chrome…")
                s2, _f2, _left = _render_viewer_batch(
                    conn, settings, eps, headed=False, patient=False, timeout=60.0,
                    progress=progress, should_cancel=should_cancel,
                    stealth_cls=functools.partial(StealthRenderer, hidden=True),
                )
                saved += s2
            done = total
            tick()
    if count:
        count(total, total)
    return saved, total - saved


def download_viewer_only(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    vats: list[str] | None = None,
    progress: ProgressFn = _noop,
    count: Callable[[int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    headed_fallback: bool = True,
    headed_profile: str | None = None,
    headed_patient: bool = True,
    headed_timeout: float = 150.0,
) -> tuple[int, int, int]:
    """Κατεβάζει τα «μόνο online» παραστατικά, σε τρία περάσματα.

    0. **Άμεση λήψη PDF** από τον πάροχο (χωρίς browser): πιάνει τη **Megasoft**,
       που έχει άμεσο ``/pdf`` endpoint παρότι δείχνει σελίδα QR.
    1. **Headless browser** (αόρατο): πιάνει τους παρόχους που στοιχειοθετούν το
       παραστατικό στη σελίδα χωρίς έλεγχο «είστε άνθρωπος» (π.χ. e-timologiera).
    2. **Ορατό (headed) browser** για όσα έμειναν (π.χ. Epsilon πίσω από
       Cloudflare Turnstile): ανοίγει ορατά παράθυρα ώστε ο χρήστης να περάσει ο
       ίδιος τον έλεγχο, και μετά τυπώνουμε τη σελίδα σε PDF. **Δεν παρακάμπτουμε
       κανέναν έλεγχο** — απλώς δεν κρύβουμε τον browser.

    Επιστρέφει (αποθηκεύτηκαν, παραλείφθηκαν, σφάλματα).
    """
    from .download.headless import find_browser

    rows = repo.viewer_only_documents(conn, vats)
    if not rows:
        return 0, 0, 0

    # Ποσοστό προόδου: κάθε γραμμή μετριέται μία φορά, όταν φύγει οριστικά από
    # τον αγωγό (αποθηκεύτηκε ή απέτυχε). Όσες μένουν «μόνο online» τις μετράμε
    # στο τέλος, ώστε η μπάρα να φτάνει στο 100% όταν ολοκληρωθεί η εργασία.
    total = len(rows)
    done = 0

    def bump() -> None:
        nonlocal done
        done += 1
        if count is not None:
            count(done, total)

    # Πέρασμα 0: άμεση λήψη PDF (Megasoft κ.ά.) — γρήγορο, χωρίς browser.
    saved, remaining = _direct_fetch_batch(
        conn, settings, rows, progress=progress, should_cancel=should_cancel,
        on_done=bump,
    )
    failed = 0
    if not remaining:
        if count is not None:
            count(total, total)
        return saved, 0, failed

    # Τα browser περάσματα χρειάζονται Edge/Chrome. Αν λείπει, ό,τι δεν πιάστηκε
    # άμεσα μένει «μόνο online» — δεν είναι σφάλμα.
    if find_browser() is None:
        for row in remaining:
            label = row["client_label"] or row["client_vat"]
            progress(f"  ⧉ {label}: παραμένει μόνο online (χωρίς Edge/Chrome)")
        if count is not None:
            count(total, total)
        return saved, len(remaining), failed

    # Πέρασμα 1: headless, σειριακά με έναν browser (σταθερό, χαμηλή προτεραιότητα).
    # Η Epsilon το προσπερνά όταν υπάρχει stealth (εκεί δεν περνά ποτέ).
    eps, others = _split_epsilon(remaining)
    s1, failed, remaining = _render_viewer_batch(
        conn, settings, others, headed=False, patient=False, timeout=30.0,
        progress=progress, should_cancel=should_cancel, on_done=bump,
    ) if others else (0, 0, [])
    remaining = eps + remaining
    saved += s1

    # Πέρασμα 1.5: «stealth» real browser (patched Chrome via
    # undetected-chromedriver, free/GitHub/MIT) for pages behind Cloudflare
    # interactive Turnstile (Epsilon DocViewer etc. without server PDF). The
    # patched real browser passes the risk check and — if needed — clicks the
    # checkbox via CDP where the user would. THIS WINDOW IS VISIBLE, so it runs
    # ONLY for the user-chosen visible pass (headed_fallback=True) and when the
    # package is installed; in the automatic/headless selection nothing visible
    # ever opens and such rows stay «μόνος online» — exactly as before.
    # Τρέχει ΚΑΙ στο «Αυτόματα (αόρατα)»: εκεί το παράθυρο ανοίγει εκτός οθόνης.
    if remaining and not (should_cancel and should_cancel()):
        from .download.stealth import StealthRenderer
        from .download.stealth import available as stealth_available

        if stealth_available():
            progress(
                f"  ▶ {len(remaining)} παραστατικά: πέρασμα «stealth» (patched real "
                "browser — Turnstile auto-pass)."
            )
            s15, f15, remaining = _render_viewer_batch(
                conn, settings, remaining, headed=True, patient=False,
                timeout=60.0, progress=progress, should_cancel=should_cancel,
                on_done=bump,
                stealth_cls=functools.partial(StealthRenderer, hidden=not headed_fallback),
            )
            saved += s15
            failed += f15
            cancelled = bool(should_cancel and should_cancel())

    cancelled = bool(should_cancel and should_cancel())

    # Πέρασμα 2: ορατός headed browser για όσα έμειναν, αν το θέλει ο χρήστης.
    # Δουλεύει και για παρόχους πίσω από έλεγχο «είστε άνθρωπος» (π.χ. Epsilon):
    # τον έλεγχο τον περνά ο ΙΔΙΟΣ ο χρήστης στο ορατό παράθυρο — ΔΕΝ τον
    # παρακάμπτουμε. Με μόνιμο προφίλ (headed_profile), αν έχει ήδη περάσει/
    # συνδεθεί μία φορά, η σελίδα φορτώνει και αποθηκεύεται αυτόματα (μέσω
    # print-to-PDF) μέσα στο σύντομο headed_timeout.
    cancelled = bool(should_cancel and should_cancel())
    if headed_fallback and remaining and not cancelled:
        if headed_patient:
            progress(
                f"  ▶ {len(remaining)} παραστατικά ανοίγουν σε ΟΡΑΤΟ browser, ένα-ένα "
                "— μόλις εμφανιστεί το καθένα αποθηκεύεται και ανοίγει το επόμενο."
            )
        else:
            progress(
                f"  ▶ {len(remaining)} παραστατικά: γρήγορη δοκιμή σε ΟΡΑΤΟ browser "
                f"(έως {int(headed_timeout)}s το καθένα)."
            )
        # Σειριακά (ένα ορατό παράθυρο): ανοίγει το επόμενο μόλις ολοκληρωθεί το
        # προηγούμενο — πιο ξεκάθαρο από πολλά παράθυρα μαζί.
        s2, f2, remaining = _render_viewer_batch(
            conn, settings, remaining, headed=True, patient=headed_patient,
            timeout=headed_timeout, progress=progress, should_cancel=should_cancel,
            on_done=bump, profile_dir=headed_profile,
        )
        saved += s2
        failed += f2

    for row in remaining:
        label = row["client_label"] or row["client_vat"]
        progress(f"  ⧉ {label}: παραμένει μόνο online")
    if count is not None:
        count(total, total)  # φτάνει στο 100% όταν ολοκληρωθεί η εργασία
    return saved, len(remaining), failed


def save_online_only_pdf(
    conn: sqlite3.Connection,
    settings: Settings,
    row: sqlite3.Row,
    pdf_bytes: bytes,
) -> tuple[Path, int]:
    """Αρχειοθετεί ένα PDF που κατέβασε ο ίδιος ο χρήστης από τον browser του.

    Για τα «μόνο online» παραστατικά που ο πάροχος δείχνει πίσω από έλεγχο
    ανθρώπου (π.χ. Cloudflare), ο χρήστης ανοίγει τη σελίδα, περνά τον έλεγχο ως
    άνθρωπος και αποθηκεύει/τυπώνει το PDF. Εδώ απλώς παίρνουμε το αρχείο που
    ήδη κατέβασε και το βάζουμε στο σωστό όνομα/φάκελο (το ίδιο σχήμα με την
    αυτόματη λήψη), σημειώνοντάς το ως «Ελήφθη». Καμία επικοινωνία με τον
    πάροχο — δουλεύουμε πάνω σε αρχείο που υπάρχει ήδη στον δίσκο.

    Το `row` προέρχεται από `repo.viewer_only_documents` (έχει client_id/vat/
    label). Επιστρέφει (τελική διαδρομή, μέγεθος). Σφάλμα αν δεν είναι PDF.
    """
    if not pdf_bytes.startswith(b"%PDF"):
        raise ValueError("Το αρχείο δεν είναι PDF")
    doc = _doc_from_row(row)
    path = resolve_path(
        settings.storage_root, row["client_vat"], doc,
        client_label=row["client_label"],
    )
    size, sha = write_atomic(path, pdf_bytes)
    repo.mark_downloaded(
        conn, row["client_id"], row["mark"],
        str(path.relative_to(settings.storage_root)), size, sha,
    )
    conn.commit()
    return path, size
