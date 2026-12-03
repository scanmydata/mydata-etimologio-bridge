"""Κύριο παράθυρο.

Ροή: Πελάτες (ποιοι) → Λήψη (πότε) → Παραστατικά (τι κατέβηκε). Ό,τι δεν είναι
αυτή η ροή ζει στο πλαϊνό μενού.
"""

from __future__ import annotations

import logging
import os
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QPropertyAnimation,
    QSettings,
    QSize,
    Qt,
    QThread,
    QTimer,
)
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QProgressDialog,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from PySide6.QtWidgets import QApplication, QCheckBox

from .. import demo, logs, presence, repo
from ..backup import backup_dir, create_backup, list_backups, restore
from ..config import (
    APP_VERSION,
    ROLE_LABELS_EL,
    autostart_vetoed,
    load_autostart,
    load_role,
    load_settings,
    load_start_minimized,
    refresh_autostart,
    save_autostart,
    save_start_minimized,
)
from ..coverage import to_gr, to_iso
from ..doctypes import counting_sql, expense_sql, income_sql, signed_sql
from ..fiscal import discovery_window, resolve_year, year_bounds_iso, year_choices
from .. import crypto as crypto_mod
from ..crypto import Crypto
from ..db import init_db
from ..download.storage import find_client_folder
from ..reports import _documents_rows, export_documents, export_documents_xlsx
from ..schedule import SyncSchedule
from ..schedule import from_dict as schedule_from_dict
from ..schedule import to_dict as schedule_to_dict
from .analysis_panel import AnalysisPanel
from .busy import BusyOverlay
from .client_dialog import ClientDialog
from .control_panel import ControlPanel
from .documents_view import (
    CLS_FILTERS,
    DEFAULT_FILTER,
    KIND_FILTERS,
    STATUS_FILTERS,
    DocumentsView,
    SortableItem,
    _gr_upper,
)
from .icons import icon, logo_pixmap
from .import_dialog import ImportDialog
from .manual import ensure_manual
from .side_menu import SideMenu
from .sync_page import SyncPage
from .theme import CURRENT, apply_theme, money, paint_title_bar
from .tour import Step, Tour
# Στο επίπεδο του αρχείου, ΟΧΙ μέσα στη συνάρτηση που στήνει τον πίνακα: το
# μενού δεξιού κλικ ζει σε άλλη μέθοδο, και ένα τοπικό import άφηνε εκεί
# NameError — που έριχνε ΟΛΟΚΛΗΡΟ το μενού, όχι μόνο τις νέες ενέργειες.
from .table_filter import cell_menu_actions
from .tray import Tray
from . import unlock, updater
from .widgets import GrDateEdit, resort, setup_columns
from .workers import HeadlessWorker, SyncWorker

log = logging.getLogger(__name__)

#: (επικεφαλίδα, πλάτος, tooltip). 0 = Stretch.
_COLUMN_SPEC: list[tuple[str, int, str]] = [
    ("", 30, "Επιλέξτε για ποιους πελάτες θα γίνει λήψη"),
    ("ΑΦΜ", 84, ""),
    ("Επωνυμία", 0, "Διπλό κλικ για τα παραστατικά του πελάτη"),
    ("Κατάσταση", 96, "Αν ο πελάτης έχει κλειδί myDATA API"),
    ("Παρ.", 54, "Σύνολο παραστατικών — στην επιλεγμένη χρήση"),
    ("PDF", 54, "Παραστατικά που κατέβηκαν ως PDF — στην επιλεγμένη χρήση"),
    ("Αχαρ.", 54, "Αχαρακτήριστα κατά το RequestE3Info — στην επιλεγμένη χρήση"),
    ("Έσοδα", 88, "Αξία όσων εξέδωσε ο πελάτης — στην επιλεγμένη χρήση"),
    ("Έξοδα", 88, "Αξία όσων εξέδωσαν άλλοι προς αυτόν — στην επιλεγμένη χρήση"),
    ("Τελευταία λήψη", 132, "Ημερομηνία και ώρα της τελευταίας επιτυχούς λήψης"),
]

#: Έκδοση περιεχομένου ξενάγησης. Αύξησέ το όταν προστίθεται ουσιαστικά νέο βήμα:
#: όσοι έχουν ήδη δει παλιότερη ξενάγηση την ξαναβλέπουν μία φορά — αλλά πάνω στα
#: **δικά τους** δεδομένα (χωρίς εικονικούς πελάτες, χωρίς σβήσιμο).
TOUR_VERSION = 4

#: Σύντομη ετικέτα: το «Λείπει κλειδί API» έτρωγε 110px για να πει το ίδιο.
_STATUS_READY = "Διαθέσιμος"
_STATUS_NO_KEY = "Χωρίς κλειδί"
#: Το κλειδί υπάρχει αλλά δεν ανοίγει με το `.enckey` αυτού του φακέλου.
_STATUS_LOCKED = "Κλειδί κλειδωμένο"
_COLUMNS = [c[0] for c in _COLUMN_SPEC]
_COL_CHECK, _COL_VAT, _COL_LABEL, _COL_STATUS = 0, 1, 2, 3
#: «Το παραστατικό ανήκει στην επιλεγμένη χρήση» — για τα μετρητά των Πελατών.
#: Μέσα στη χρήση — και ΟΧΙ οι παλιότερες διαβιβάσεις του ίδιου παραστατικού.
_IN_YEAR = "(d.issue_date >= :y0 AND d.issue_date <= :y1 AND d.superseded = 0)"
#: Έσοδα/έξοδα της λίστας πελατών — ο ίδιος κανόνας με την ανάλυση.
#: Δελτία αποστολής και αυτοπαραδόσεις δεν μετρούν στα ποσά.
_INCOME_SQL = (f'{income_sql("d.issuer_vat", "c.vat", "d.invoice_type")}'
               f' AND {counting_sql("d.invoice_type")}')
_EXPENSE_SQL = (f'{expense_sql("d.issuer_vat", "c.vat", "d.invoice_type")}'
                f' AND {counting_sql("d.invoice_type")}')
_COL_LAST = 9

_FILTERS = ["Όλοι", "Διαθέσιμοι", "Χωρίς κλειδί API", "Με αχαρακτήριστα"]

#: Η σειρά τους είναι η σειρά τους στο QStackedWidget.
# Η σειρά ΕΙΝΑΙ ο δείκτης στο QStackedWidget: κάθε νέα σελίδα μπαίνει στο
# ΤΕΛΟΣ, ώστε οι δείκτες των υπαρχουσών να μείνουν αμετάβλητοι.
_PAGES = ("clients", "sync", "documents", "control", "etimologio", "launcher",
          "schedule")

#: Πλάτος του δεξιού panel την **πρώτη** φορά. Από εκεί και πέρα μετρά ό,τι
#: άφησε ο χρήστης σέρνοντας το χώρισμα (`panel/width`).
_PANEL_W = 440

#: Και το ελάχιστο στο οποίο μπορεί να το μαζέψει. Ήταν 440 — δηλαδή ίσο με το
#: κανονικό πλάτος, που σημαίνει ότι το χώρισμα δεν σερνόταν καθόλου προς τα
#: δεξιά. Κάτω από ~240 ο πίνακας εσόδων/εξόδων γίνεται δυσανάγνωστος, οπότε
#: εκεί βάζουμε το κατώφλι· όποιος θέλει λιγότερο, κλείνει το panel.
_PANEL_MIN = 240



def _parse_stamp(value) -> datetime | None:
    """ISO κείμενο από το QSettings -> datetime, ανεκτικά."""
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except (TypeError, ValueError):
        return None


def schedule_keys() -> tuple[str, ...]:
    """Τα κλειδιά του QSettings που κρατούν το πρόγραμμα."""
    return tuple(schedule_to_dict(SyncSchedule()).keys())

class MainWindow(QMainWindow):
    def __init__(self, *, force_show: bool = False) -> None:
        super().__init__()
        # Μετά την εγκατάσταση ο installer μας τρέχει με --show: ακόμη κι αν έχει
        # επιλεγεί «εκκίνηση στο tray», η ΠΡΩΤΗ αυτή εμφάνιση γίνεται κανονικά,
        # ώστε ο χρήστης να δει το πρόγραμμα αντί να «εξαφανιστεί» στο tray.
        self._force_show = force_show
        self.setWindowTitle("Timologio Downloader — Λήψη Παραστατικών myDATA")
        # Αρχικό ΚΑΙ ελάχιστο μέγεθος, πάντα ΜΕΣΑ στα όρια της οθόνης. Το σταθερό
        # 1340×840 ξεπερνούσε το ύψος σε φορητούς/μικρές αναλύσεις: η γραμμή
        # κατάστασης και το κάτω μέρος του πλαϊνού μενού έβγαιναν κάτω από την
        # μπάρα εργασιών, κι έτσι «όλα φαίνονταν σωστά μόνο σε full-screen». Τώρα
        # κλείνουμε το μέγεθος στη διαθέσιμη περιοχή και κεντράρουμε το παράθυρο.
        # Το ελάχιστο (1206×700: κάτω από αυτό μπλέκουν πίνακας+ανάλυση) δεν
        # ξεπερνά ΠΟΤΕ την οθόνη· σε πολύ μικρές οθόνες εμφανίζεται μπάρα κύλισης
        # μέσα στον πίνακα — ανεκτό, το κάτω μέρος μένει πάντα ορατό.
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            self.setMinimumSize(min(1206, avail.width()), min(700, avail.height()))
            w = min(1340, avail.width())
            h = min(840, avail.height())
            self.resize(w, h)
            self.move(avail.x() + (avail.width() - w) // 2,
                      avail.y() + (avail.height() - h) // 2)
        else:
            self.resize(1340, 840)
            self.setMinimumSize(1206, 700)

        self.settings = load_settings()
        self._role = load_role()
        self.log_path = logs.setup(self.settings.data_dir)
        # Το τερματικό ελέγχει ΠΡΙΝ ανοίξει τη βάση: αν το share δεν απαντά, το
        # init_db θα έφτιαχνε μια δεύτερη, άδεια βάση σε λάθος μέρος — και ο
        # χρήστης θα έβλεπε «χάθηκαν οι πελάτες» αντί για «δεν βρίσκω τον server».
        self._connection_problem = self._check_terminal_connection()
        self.conn = init_db(self.settings.db_path)
        # Η χειροκίνητη ενεργοποίηση/απενεργοποίηση καταργήθηκε — ξεκολλάμε όσους
        # πελάτες τυχόν έμειναν «disabled» σε παλιότερη έκδοση.
        repo.normalize_disabled_clients(self.conn)
        self.crypto = Crypto(self.settings.enckey_path)
        #: ΑΦΜ με αποθηκευμένο κλειδί που ΔΕΝ ανοίγει με το `.enckey` του
        #: φακέλου. Υπολογίζεται σε κάθε `reload_clients` — είναι φθηνό (μια
        #: αποκρυπτογράφηση ανά πελάτη) και πρέπει να είναι πάντα φρέσκο.
        self._locked_vats: set[str] = set()
        self._prefs = QSettings("scanmydata", "TimologioDownloader")
        #: Η χρήση στην οποία δουλεύει ο χρήστης. Μια χειροκίνητη επιλογή
        #: ισχύει μέσα στο ημερολογιακό έτος που έγινε· με την αλλαγή του χρόνου
        #: η εφαρμογή περνά μόνη της στη νέα χρήση (δείτε fiscal.resolve_year).
        self._fiscal_year = resolve_year(
            self._prefs.value("fiscal/year", 0, type=int),
            self._prefs.value("fiscal/chosen_in", 0, type=int),
        )
        self._calendar_year = date.today().year
        #: Οι πελάτες και το διάστημα (ISO) της τελευταίας λήψης — για την
        #: ειδοποίηση «αχαρακτήριστα με παρακράτηση» στο τέλος της.
        self._sync_vats: list[str] = []
        #: Πελάτες που η ΑΑΔΕ δεν άφησε να ολοκληρωθούν: (ΑΦΜ, επωνυμία, γιατί).
        self._sync_problems: list[tuple[str, str, str]] = []
        #: Τι τρέχει: "sync" (κανονική λήψη), "backlog" (λήψη εκκρεμών) ή
        #: "retail" (οι αποδείξεις λιανικής μετά από ερώτηση).
        self._run_kind = ""
        #: Το διάστημα PDF (ISO) της τελευταίας κανονικής λήψης.
        self._sync_pdf_range: tuple[str, str] = ("", "")
        self._sync_window: tuple[str, str] = ("", "")
        #: Τι ανοίγει ένα κλικ στην ειδοποίηση των Windows (ΑΦΜ πελάτη).
        self._alert_vat: str | None = None
        #: Πότε έτρεξε τελευταία φορά ΠΡΟΓΡΑΜΜΑΤΙΣΜΕΝΗ λήψη. Επιβιώνει σε
        #: επανεκκίνηση: αλλιώς ένα άνοιγμα-κλείσιμο της εφαρμογής μετά την ώρα
        #: του ραντεβού θα ξανακατέβαζε τα πάντα, κάθε φορά.
        self._last_scheduled_run = _parse_stamp(
            self._prefs.value("sync_schedule/last_run", "")
        )
        self._thread: QThread | None = None
        self._worker: SyncWorker | None = None
        # Ξεχωριστό thread για τη λήψη «μόνο online» (headless browser).
        self._hl_thread: QThread | None = None
        self._hl_worker: HeadlessWorker | None = None
        self._hl_dialog: QProgressDialog | None = None
        self._checked: set[str] = set()
        self._pinned_vat: str | None = None
        self._last_totals: tuple[int, int, int, int, int] | None = None
        self._last_db_mtime: float = 0.0
        self._tooltips_on = True
        self._tour: Tour | None = None
        #: Θέλει ο χρήστης το δεξί panel; Διαβάζεται πριν χτιστεί η σελίδα
        #: πελατών, γιατί το κουμπί «Λεπτομέρειες» ξεκινά από αυτό.
        self._panel_wanted = bool(self._prefs.value("panel/open", True, type=bool))
        self._stale: set[str] = set()
        self._title_bar_done = False
        self._reload_timer: QTimer | None = None

        # Το θέμα εφαρμόζεται πριν χτιστούν τα widgets, ώστε τα εικονίδια να
        # βαφτούν σωστά από την πρώτη φορά. Προεπιλογή το σκούρο.
        theme = str(self._prefs.value("theme", "dark"))
        apply_theme(QApplication.instance(), theme)

        self._build_ui()
        self.menu.chk_light.blockSignals(True)
        self.menu.chk_light.setChecked(theme == "light")
        self.menu.chk_light.blockSignals(False)
        if self._prefs.value("menu_collapsed", False, type=bool):
            self.menu.set_collapsed(True, animate=False)
        self.busy = BusyOverlay(self)
        # Πρώτη εκκίνηση σε άδεια βάση: εικονικά δεδομένα, ώστε η ξενάγηση να
        # έχει τι να δείξει αντί για άδειους πίνακες. Σβήνονται μόλις ο χρήστης
        # ολοκληρώσει την ξενάγηση (δείτε _on_tour_finished).
        if demo.should_seed(self.conn):
            demo.seed(self.conn, self.crypto)
            log.info("Μπήκαν δεδομένα επίδειξης για την πρώτη εκκίνηση")
        self.reload_clients()
        self._start_presence()
        self._start_db_watch()
        self._setup_tray()
        # Το ρολόι της αυτόματης λήψης. Ένα λεπτό είναι αρκετά συχνά ώστε ένα
        # ραντεβού να μη χαθεί, και αρκετά αραιά ώστε ο έλεγχος (μια σύγκριση
        # ημερομηνιών) να μη φαίνεται πουθενά.
        self._sched_timer = QTimer(self)
        self._sched_timer.setInterval(60_000)
        self._sched_timer.timeout.connect(self._check_schedule)
        self._sched_timer.timeout.connect(self._check_fiscal_rollover)
        self._sched_timer.start()
        QTimer.singleShot(400, self._maybe_first_run_tour)
        if self._connection_problem:
            QTimer.singleShot(200, self._report_connection_problem)
        # Έλεγχος ενημερώσεων σε κάθε εκκίνηση — σιωπηλά, με καθυστέρηση ώστε να
        # μην ανταγωνίζεται το άνοιγμα. Ενοχλεί μόνο αν υπάρχει νεότερη έκδοση.
        QTimer.singleShot(2500, self._check_updates_on_startup)

    # -------------------------------------------------------------- δίκτυο
    def _check_terminal_connection(self) -> presence.Check | None:
        """Το πρώτο βήμα που απέτυχε, ή None αν όλα καλά.

        Τρέχει μόνο για τερματικά: σε αυτόνομο ή server ο φάκελος είναι τοπικός
        και ένα αποτυχημένο άνοιγμα είναι πραγματικό σφάλμα, όχι θέμα δικτύου.
        """
        if self._role != "terminal":
            return None
        health = presence.check_connection(self.settings.data_dir, self.settings.db_path)
        if health.ok:
            return None
        problem = health.first_problem
        log.warning("Πρόβλημα σύνδεσης τερματικού: %s — %s", problem.name, problem.detail)
        return problem

    def _report_connection_problem(self) -> None:
        problem = self._connection_problem
        if problem is None:
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Δεν βρέθηκε ο server")
        box.setText(f"<b>{problem.name}</b><br>{problem.detail}")
        box.setInformativeText(
            "Αυτός ο υπολογιστής είναι ρυθμισμένος ως τερματικό. Ελέγξτε ότι ο "
            "server είναι ανοιχτός και ο φάκελος κοινόχρηστος, και δοκιμάστε "
            "ξανά από τον Πίνακα ελέγχου."
        )
        open_panel = box.addButton("Πίνακας ελέγχου", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Κλείσιμο", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() == open_panel:
            self._show_page("control")

    def _start_presence(self) -> None:
        """Δηλώνει την παρουσία αυτού του υπολογιστή, τώρα και ανά HEARTBEAT."""
        presence.forget_old(self.conn)
        self._beat()
        self._presence_timer = QTimer(self)
        self._presence_timer.setInterval(presence.HEARTBEAT_SECONDS * 1000)
        self._presence_timer.timeout.connect(self._beat)
        self._presence_timer.start()

    def _beat(self) -> None:
        presence.heartbeat(
            self.conn,
            role=self._role,
            version=APP_VERSION,
            data_dir=self.settings.data_dir,
        )
        # Ο δικός μας παλμός αλλάζει το αρχείο· κρατάμε την ώρα ώστε ο watcher να
        # μην τον εκλάβει ως αλλαγή από άλλον και κάνει άσκοπη ανανέωση.
        self._last_db_mtime = self._db_mtime()

    # ----------------------------------------------------- ζωντανή ανανέωση
    def _db_mtime(self) -> float:
        # Σε WAL mode τα commit γράφονται στο αρχείο -wal, όχι απαραίτητα στο ίδιο
        # το .db (η ενοποίηση γίνεται στο checkpoint). Παίρνουμε το πιο πρόσφατο
        # και των δύο ώστε η ζωντανή ανανέωση να πιάνει τις αλλαγές αμέσως.
        newest = 0.0
        for path in (self.settings.db_path,
                     self.settings.db_path.with_name(self.settings.db_path.name + "-wal")):
            try:
                newest = max(newest, path.stat().st_mtime)
            except OSError:
                pass
        return newest

    def _start_db_watch(self) -> None:
        """Ανανεώνει τη λίστα όταν η βάση αλλάζει από άλλον υπολογιστή.

        Σε δικτυακό φάκελο δεν υπάρχει αξιόπιστη ειδοποίηση αλλαγής πάνω από
        SMB, οπότε ελέγχουμε την ώρα τροποποίησης του αρχείου. Είναι φθηνό και
        δουλεύει το ίδιο τοπικά και στο δίκτυο.
        """
        self._db_timer = QTimer(self)
        self._db_timer.setInterval(5000)
        self._db_timer.timeout.connect(self._poll_db)
        self._db_timer.start()

    def _poll_db(self) -> None:
        # Όσο τρέχει η δική μας λήψη ανανεώνουμε ήδη ανά πελάτη — μην μπλέκουμε.
        if self._thread is not None:
            return
        page = self._current_page()
        # Στον Πίνακα ελέγχου δεν αγγίζουμε πίνακες παραστατικών/πελατών.
        if page not in ("clients", "sync", "documents"):
            return
        mtime = self._db_mtime()
        if mtime and mtime != self._last_db_mtime:
            log.debug("Η βάση άλλαξε — ζωντανή ανανέωση (%s)", page)
            # Στη σελίδα Παραστατικών ανανεώνουμε τον πίνακα του πελάτη· αλλιώς
            # τη λίστα πελατών. (Και τα δύο ενημερώνουν έμμεσα το _last_db_mtime.)
            if page == "documents":
                self.docs.reload()
                self._last_db_mtime = mtime
            else:
                self.reload_clients()  # ενημερώνει και το _last_db_mtime

    # ---------------------------------------------------------------- tray
    def _setup_tray(self) -> None:
        self.tray = Tray(self, self.windowIcon(), ROLE_LABELS_EL.get(self._role, ""))
        self.tray.show()
        # Κλικ στην ειδοποίηση του τέλους της λήψης: ανοίγει ό,τι αναφέρει.
        self.tray.messageClicked.connect(self._on_tray_message_clicked)
        self._really_quit = False
        self._tray_notified = False
        self._tour_pending = False
        # Αυτόματη εκκίνηση στα Windows 10: η εφαρμογή ξεκινά ΠΡΙΝ ο explorer
        # στήσει τη γραμμή εργασιών, οπότε το εικονίδιο δεν έχει πού να μπει.
        # Το Qt το ξαναβάζει μόλις εμφανιστεί η μπάρα, αλλά αν το παράθυρο έχει
        # ήδη κρυφτεί ο χρήστης βλέπει ΤΙΠΟΤΑ: ούτε παράθυρο, ούτε εικονίδιο.
        # Γι' αυτό ξαναδοκιμάζουμε, και κρυβόμαστε μόνο όταν το εικονίδιο μπήκε.
        self._tray_tries = 0
        self._hide_when_tray_ready = False
        QTimer.singleShot(1500, self._ensure_tray_visible)
        # Στην πρώτη εμφάνιση μετά την εγκατάσταση (--show) δεν μαζευόμαστε στο
        # tray, ακόμη κι αν έτσι έχει ρυθμιστεί: ο χρήστης μόλις εγκατέστησε και
        # πρέπει να δει το πρόγραμμα. Από την επόμενη εκκίνηση ισχύει η ρύθμιση.
        if load_start_minimized() and not self._force_show:
            # Το hide() πρέπει να γίνει αφού το Qt δείξει το παράθυρο, αλλιώς σε
            # κάποια συστήματα εμφανίζεται μια στιγμή και μετά εξαφανίζεται.
            QTimer.singleShot(0, self._hide_to_tray_if_possible)

    def _hide_to_tray_if_possible(self) -> None:
        """Κρύβεται ΜΟΝΟ αν υπάρχει tray να μαζευτεί.

        Χωρίς αυτό, σε υπολογιστή όπου η περιοχή ειδοποιήσεων δεν είναι ακόμη
        (ή καθόλου) διαθέσιμη, η εφαρμογή γινόταν αόρατη: ούτε παράθυρο, ούτε
        εικονίδιο, και ο χρήστης την ξανάνοιγε ξανά και ξανά.
        """
        from PySide6.QtWidgets import QSystemTrayIcon

        if QSystemTrayIcon.isSystemTrayAvailable() and self.tray.isVisible():
            self.hide()
            return
        log.warning("Η περιοχή ειδοποιήσεων δεν είναι έτοιμη — το παράθυρο μένει ανοιχτό")
        self._hide_when_tray_ready = True

    def _ensure_tray_visible(self) -> None:
        """Ξαναβάζει το εικονίδιο όσο η γραμμή εργασιών στήνεται (έως ~15 δευτ.)."""
        from PySide6.QtWidgets import QSystemTrayIcon

        tray = getattr(self, "tray", None)
        if tray is None:
            return
        if QSystemTrayIcon.isSystemTrayAvailable():
            if not tray.isVisible():
                tray.show()
            if getattr(self, "_hide_when_tray_ready", False) and tray.isVisible():
                self._hide_when_tray_ready = False
                self.hide()
            return
        self._tray_tries += 1
        if self._tray_tries <= 10:
            QTimer.singleShot(1500, self._ensure_tray_visible)

    def _on_start_minimized(self, value: bool) -> None:
        save_start_minimized(value)
        log.info("Εκκίνηση στο tray: %s", "ναι" if value else "όχι")
        # «Ξεκίνα μαζεμένη» χωρίς «ξεκίνα με τα Windows» δεν ξεκινά ΤΙΠΟΤΑ: η
        # ρύθμιση ίσχυε μόνο αν άνοιγε κάποιος την εφαρμογή με το χέρι. Όποιος
        # ζητά το πρώτο, εννοεί και το δεύτερο.
        if value and not load_autostart():
            self._on_autostart(True)

    def _on_autostart(self, value: bool) -> None:
        save_autostart(value)
        log.info("Αυτόματη εκκίνηση με τα Windows: %s", "ναι" if value else "όχι")
        control = getattr(self, "control", None)
        if control is not None:
            control.set_autostart(load_autostart(), autostart_vetoed())

    # ------------------------------------------- χρονοπρογραμματισμός λήψης
    def _load_schedule(self) -> SyncSchedule:
        stored = {key: self._prefs.value(key) for key in schedule_keys()}
        return schedule_from_dict(stored)

    def _open_schedule(self) -> None:
        """Η σελίδα του προγράμματος, με φρέσκια λίστα πελατών."""
        self._refresh_schedule_clients()
        self.schedule_page.set_schedule(self._load_schedule())
        self._show_page("schedule")

    def _refresh_schedule_clients(self) -> None:
        """Μόνο όσοι έχουν κλειδί API: οι υπόλοιποι δεν κατεβάζουν ποτέ, και μια
        λίστα με ονόματα που δεν συμμετέχουν είναι σκέτη παραπλάνηση."""
        # Η στήλη λέγεται `label`. Ζητούσαμε `name` — που δεν υπάρχει — οπότε
        # κάθε πελάτης έπεφτε στο fallback και η λίστα έδειχνε το ΑΦΜ δύο
        # φορές. `sqlite3.Row` δεν έχει `.get()`, γι' αυτό ρωτάμε τα κλειδιά.
        rows = repo.list_clients(self.conn, only_ready=True)
        pairs = []
        for row in rows:
            keys = row.keys() if hasattr(row, "keys") else ()
            vat = str(row["vat"])
            name = ""
            for column in ("label", "name"):
                if column in keys and row[column]:
                    name = str(row[column])
                    break
            pairs.append((vat, name))
        self.schedule_page.set_clients(pairs)

    def _on_schedule_changed(self, schedule: SyncSchedule) -> None:
        """Αποθηκεύει το πρόγραμμα και δείχνει πότε χτυπά την επόμενη φορά.

        Οι «επιλεγμένοι» έρχονται από τη ΛΙΣΤΑ ΤΗΣ ΣΕΛΙΔΑΣ και μόνο. Παλιά τους
        διάβαζε από τα τσεκαρισμένα κουτάκια της οθόνης «Λήψη» — μια λίστα που ο
        χρήστης δεν έβλεπε από εδώ, και που άλλαζε με ένα κλικ αλλού.
        """
        if schedule.scope == "selected":
            ready = {r["vat"] for r in repo.list_clients(self.conn, only_ready=True)}
            schedule = replace(
                schedule, vats=tuple(sorted(v for v in schedule.vats if v in ready))
            )
        for key, value in schedule_to_dict(schedule).items():
            self._prefs.setValue(key, value)
        self.schedule_page.show_state(schedule, self._last_scheduled_run)
        log.info("Χρονοπρογραμματισμός λήψης: %s", schedule.describe())

    def _check_schedule(self) -> None:
        """Χτυπά το ρολόι; Καλείται μια φορά το λεπτό.

        Ο έλεγχος είναι φθηνός και δεν αγγίζει δίκτυο. Ό,τι κι αν πει, δεν
        ξεκινά δεύτερη λήψη όσο τρέχει μία (`_thread`).
        """
        if self._thread is not None:
            return
        schedule = self._load_schedule()
        if not schedule.is_due(datetime.now(), self._last_scheduled_run):
            return
        self._last_scheduled_run = datetime.now()
        self._prefs.setValue("sync_schedule/last_run", self._last_scheduled_run.isoformat())
        self._log("── Προγραμματισμένη λήψη")
        self._run_scheduled_sync()

    def _run_scheduled_sync(self) -> None:
        """Η ίδια λήψη με το κουμπί, αλλά με τους πελάτες του προγράμματος."""
        if self._thread is not None:
            self._log("Η προγραμματισμένη λήψη παραλείφθηκε: τρέχει ήδη λήψη.")
            return
        schedule = self._load_schedule()
        ready = [r["vat"] for r in repo.list_clients(self.conn, only_ready=True)]
        targets = schedule.targets(ready)
        if not targets:
            self._log("Προγραμματισμένη λήψη: κανένας πελάτης με κλειδί API.")
            return
        # Ίδια πόρτα με το κουμπί — μία διαδρομή λήψης, με τα ίδια backup, logs
        # και ειδοποιήσεις — αλλά με ρητή λίστα, ώστε να μην αλλάξει η επιλογή
        # που άφησε ο χρήστης στην οθόνη.
        self.on_sync(targets)

    def _on_start_minimized_requested(self, value: bool) -> None:
        """Η ίδια ρύθμιση, ζητημένη από τις Ρυθμίσεις του e-Τιμολόγιο.

        Ο διακόπτης του πίνακα ελέγχου ενημερώνεται κι αυτός: δύο οθόνες που
        δείχνουν την ίδια ρύθμιση δεν επιτρέπεται να λένε διαφορετικά πράγματα.
        """
        self._on_start_minimized(value)
        control = getattr(self, "control", None)
        if control is not None:
            control.set_start_minimized(value)

    def _check_updates_requested(self) -> None:
        """Έλεγχος ενημερώσεων — από όπου κι αν ζητηθεί.

        Τρία σημεία τον καλούν: το κουμπί του πίνακα ελέγχου, οι Ρυθμίσεις του
        e-Τιμολόγιο, και ο αριθμός έκδοσης (αρχική οθόνη + πλαϊνό μενού).
        Χρησιμοποιούν τον ΙΔΙΟ έλεγχο: ένας δεύτερος θα σήμαινε δεύτερο νήμα,
        δεύτερο παράθυρο και δύο απαντήσεις για την ίδια ερώτηση.
        """
        control = getattr(self, "control", None)
        if control is not None:
            control.check_updates()

    def _notify_done(self, title: str, body: str) -> None:
        """Στο τέλος μιας εργασίας: ειδοποίηση Windows (κάτω δεξιά) + αναβόσβημα
        του εικονιδίου στη γραμμή εργασιών — ώστε να το προσέξει ο χρήστης ακόμη
        κι αν κοιτάζει άλλο παράθυρο ή η εφαρμογή είναι μαζεμένη στο tray."""
        tray = getattr(self, "tray", None)
        if tray is not None:
            try:
                tray.notify(title, body)
            except Exception:  # noqa: BLE001 — η ειδοποίηση δεν πρέπει να σκάει
                pass
        # alert() αναβοσβήνει το εικονίδιο μέχρι να εστιαστεί το παράθυρο· δεν
        # κλέβει την εστίαση (δεν πετάγεται μπροστά ενώ δουλεύει ο χρήστης).
        if not self.isActiveWindow():
            QApplication.alert(self, 0)

    # ---------------------------------------------------------- ενημερώσεις
    def _check_updates_on_startup(self) -> None:
        self._updater = updater.Updater(self)
        self._chk_thread = QThread(self)
        self._chk_worker = updater.CheckWorker(APP_VERSION)
        self._chk_worker.moveToThread(self._chk_thread)
        self._chk_thread.started.connect(self._chk_worker.run)
        self._chk_worker.ok.connect(self._on_startup_update)
        self._chk_worker.failed.connect(
            lambda exc: log.info("Έλεγχος ενημερώσεων: %s", exc)
        )
        self._chk_thread.start()

    def _on_startup_update(self, info) -> None:
        self._chk_thread.quit()
        self._chk_thread.wait(3000)
        # Ποτέ στη μέση λήψης: μια ενημέρωση κλείνει την εφαρμογή.
        if info.is_newer and self._thread is None:
            self._updater.offer(info)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        shell = QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        self.menu = SideMenu()
        self.menu.triggered.connect(self._on_menu)
        self.menu.tooltips_toggled.connect(self._apply_tooltips)
        self.menu.theme_toggled.connect(self._on_theme)
        self.menu.version_clicked.connect(self._check_updates_requested)
        self.menu.collapsed_changed.connect(
            lambda value: self._prefs.setValue("menu_collapsed", value)
        )
        shell.addWidget(self.menu)

        right = QWidget()
        root = QVBoxLayout(right)
        root.setContentsMargins(12, 10, 12, 8)
        root.setSpacing(9)
        shell.addWidget(right, 1)

        # Ο ενεργός πελάτης, πάνω δεξιά και μόνιμα ορατός σε κάθε σελίδα — όχι
        # χαμένος στην κάτω-αριστερή γραμμή κατάστασης, όπου τον σκέπαζαν τα
        # μηνύματα προόδου.
        topbar = QHBoxLayout()
        topbar.setContentsMargins(2, 0, 2, 0)
        # Η χρήση, πάνω αριστερά και πάντα ορατή: ό,τι δείχνουν πελάτες,
        # παραστατικά και ανάλυση αφορά ΜΟΝΟ αυτήν.
        self.fiscal_caption = QLabel("ΧΡΗΣΗ")
        self.fiscal_caption.setObjectName("statLabel")
        topbar.addWidget(self.fiscal_caption)
        self.fiscal_combo = QComboBox()
        self.fiscal_combo.setObjectName("fiscalYear")
        self.fiscal_combo.setMinimumWidth(92)
        self.fiscal_combo.setToolTip(
            "Η χρήση (φορολογικό έτος) στην οποία δουλεύετε.\n\n"
            "Πελάτες, παραστατικά, ανάλυση και εξαγωγές δείχνουν μόνο αυτήν.\n"
            "Αλλάζει μόνη της με την αλλαγή του χρόνου· αλλάξτε την εδώ αν\n"
            "χρειάζεται να δουλέψετε σε προηγούμενη χρήση."
        )
        self.fiscal_combo.setStyleSheet("font-weight:700;")
        self._fill_fiscal_combo()
        self.fiscal_combo.currentIndexChanged.connect(self._on_fiscal_combo)
        topbar.addWidget(self.fiscal_combo)
        topbar.addStretch()
        self.active_client = QLabel("Κανένας πελάτης επιλεγμένος")
        self.active_client.setToolTip("Ο πελάτης στον οποίο δουλεύετε τώρα")
        self.active_client.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        topbar.addWidget(self.active_client)
        root.addLayout(topbar)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._clients_page())

        self.sync_page = SyncPage(self._prefs)
        self.sync_page.sync_requested.connect(self.on_sync)
        self.sync_page.cancel_requested.connect(self.on_cancel)
        self.sync_page.selection_changed.connect(self._on_sync_selection)
        self.sync_page.refresh_requested.connect(self.reload_clients)
        self.sync_page.fiscal_year_requested.connect(
            lambda year: self._set_fiscal_year(year, manual=True)
        )
        self.stack.addWidget(self.sync_page)

        self.docs = DocumentsView(self.settings, self._prefs)
        self.docs.back_requested.connect(lambda: self._show_page("clients"))
        self.docs.set_year(self._fiscal_year)
        self.sync_page.set_fiscal_year(self._fiscal_year)
        self._update_window_title()
        self.stack.addWidget(self.docs)

        self.control = ControlPanel(
            data_dir=self.settings.data_dir,
            db_path=self.settings.db_path,
            role=self._role,
            version=APP_VERSION,
            conn=self.conn,
        )
        self.control.set_start_minimized(load_start_minimized())
        # Μια καταχώρηση που δείχνει σε παλιά διαδρομή (μετά από μετακόμιση ή
        # επανεγκατάσταση αλλού) δεν ξεκινά τίποτα — και κανείς δεν το βλέπει.
        refresh_autostart()
        self.control.set_autostart(load_autostart(), autostart_vetoed())
        self.control.start_minimized_changed.connect(self._on_start_minimized)
        self.control.autostart_changed.connect(self._on_autostart)
        self.control.reconnect_requested.connect(self.reload_clients)
        self.stack.addWidget(self.control)

        # e-Τιμολόγιο Pro — δεύτερη εφαρμογή στο ίδιο παράθυρο. Το backend (PHP)
        # ξεκινά τεμπέλικα την πρώτη φορά που ανοίγει η ενότητα, ώστε να μην
        # επιβαρύνει την εκκίνηση του Downloader.
        # Το UI του e-Τιμολόγιο είναι **η ίδια** web εφαρμογή, μέσα σε
        # ενσωματωμένο browser πάνω στον τοπικό PHP server: μία υλοποίηση, καμία
        # απόκλιση από το web. Οι παλιές native σελίδες μένουν ως εφεδρεία για
        # εγκαταστάσεις χωρίς QtWebEngine.
        from ..etimologio.webshell import EtimologioWebShell, webengine_available

        if webengine_available():
            self.etimologio = EtimologioWebShell(self.settings.data_dir)
        else:
            from ..etimologio.shell import EtimologioShell

            log.warning("Λείπει το QtWebEngine — πτώση στις native σελίδες")
            self.etimologio = EtimologioShell(self.settings.data_dir)
        # Οι Ρυθμίσεις του e-Τιμολόγιο δείχνουν και τις ρυθμίσεις του ΙΔΙΟΥ ΤΟΥ
        # ΠΡΟΓΡΑΜΜΑΤΟΣ (tray, ενημερώσεις). Η σελίδα δεν τις ξέρει — τις ζητά
        # από εδώ και καταλήγουν στους ίδιους χειριστές με το πλαϊνό μενού, ώστε
        # η ρύθμιση να είναι μία, όπου κι αν την πειράξει ο χρήστης.
        for signal_name, handler in (
            ("start_minimized_changed", self._on_start_minimized_requested),
            ("update_check_requested", self._check_updates_requested),
        ):
            signal = getattr(self.etimologio, signal_name, None)
            if signal is not None:
                signal.connect(handler)
        self.stack.addWidget(self.etimologio)

        # Η αρχική οθόνη επιλογής εφαρμογής. Μπαίνει τελευταία στο stack ώστε οι
        # δείκτες των υπόλοιπων σελίδων να μείνουν αμετάβλητοι.
        from .launcher import Launcher

        self.launcher = Launcher(APP_VERSION)
        self.launcher.chosen.connect(self._choose_app)
        self.launcher.update_check_requested.connect(self._check_updates_requested)
        self.stack.addWidget(self.launcher)

        # Ο χρονοπρογραμματισμός: δική του σελίδα, με δική του λίστα πελατών.
        from .schedule_page import SchedulePage

        self.schedule_page = SchedulePage()
        self.schedule_page.schedule_changed.connect(self._on_schedule_changed)
        self.schedule_page.run_requested.connect(self._run_scheduled_sync)
        self.schedule_page.refresh_requested.connect(self._refresh_schedule_clients)
        self.stack.addWidget(self.schedule_page)
        root.addWidget(self.stack, 1)

        root.addWidget(self._progress_strip())

        self.status = self.statusBar()
        self._build_status_bar()
        # Ανοίγουμε στην επιλογή εφαρμογής και όχι κατευθείαν στη λίστα πελατών:
        # το πρόγραμμα είναι δύο εφαρμογές και ο χρήστης διαλέγει ποια θέλει.
        self.stack.setCurrentIndex(_PAGES.index("launcher"))
        self.menu.set_active("clients")
        self.menu.set_enabled_action("documents", False)
        self._chrome_for("launcher")

    # ---------------------------------------------------------------- χρήση
    def _fill_fiscal_combo(self) -> None:
        combo = self.fiscal_combo
        combo.blockSignals(True)
        combo.clear()
        years = year_choices(repo.document_years(self.conn))
        if self._fiscal_year not in years:
            years = sorted({*years, self._fiscal_year}, reverse=True)
        for year in years:
            combo.addItem(str(year), year)
        combo.setCurrentIndex(max(combo.findData(self._fiscal_year), 0))
        combo.blockSignals(False)

    def _update_window_title(self) -> None:
        self.setWindowTitle(
            f"Timologio Downloader — Λήψη Παραστατικών myDATA — Χρήση {self._fiscal_year}"
        )

    def _on_fiscal_combo(self, index: int) -> None:
        year = self.fiscal_combo.itemData(index)
        if year:
            self._set_fiscal_year(int(year), manual=True)

    def _set_fiscal_year(self, year: int, *, manual: bool) -> None:
        """Αλλάζει τη χρήση σε όλο το πρόγραμμα με μία κίνηση."""
        if manual:
            self._prefs.setValue("fiscal/year", year)
            self._prefs.setValue("fiscal/chosen_in", date.today().year)
        if year == self._fiscal_year and self.fiscal_combo.currentData() == year:
            return
        self._fiscal_year = year
        self._fill_fiscal_combo()
        self._update_window_title()
        # Όσο τρέχει λήψη το διάστημά της μένει ως έχει — αλλάζει στο τέλος.
        if self._thread is None:
            self.sync_page.set_fiscal_year(year)
        with self._busy(f"Χρήση {year}…"):
            self.docs.set_year(year)
            self.reload_clients()
            self._on_selection(animate=False)
        self._log(f"Χρήση {year}")

    def _check_fiscal_rollover(self) -> None:
        """Αλλαγή της μέρας και του χρόνου, ενώ η εφαρμογή μένει ανοιχτή.

        Μέρα: το «Έως» της λήψης που έδειχνε «σήμερα» προχωρά στη νέα μέρα —
        αλλιώς μια εφαρμογή που ζει εβδομάδες στο tray θα έκανε τις
        προγραμματισμένες λήψεις με το «Έως» της μέρας που ξεκίνησε.
        Χρόνος: η εφαρμογή περνά μόνη της στη νέα χρήση.
        """
        today = date.today()
        last = getattr(self, "_last_today", today)
        self._last_today = today
        if today != last and self._thread is None:
            if self.sync_page.date_to.gr() == last.strftime("%d/%m/%Y"):
                self.sync_page.date_to.set_gr(today.strftime("%d/%m/%Y"))
        if today.year == self._calendar_year:
            return
        self._calendar_year = today.year
        self._prefs.setValue("fiscal/year", today.year)
        self._prefs.setValue("fiscal/chosen_in", today.year)
        if self._fiscal_year != today.year:
            self._set_fiscal_year(today.year, manual=False)
            self._notify_done(
                f"Νέα χρήση {today.year}",
                "Η εφαρμογή πέρασε στη νέα χρήση. Η προηγούμενη μένει "
                "διαθέσιμη από την επιλογή «Χρήση» πάνω αριστερά.",
            )

    def _year_iso(self) -> tuple[str, str]:
        return year_bounds_iso(self._fiscal_year)

    def _build_status_bar(self) -> None:
        """Η γραμμή κατάστασης μένει για τα προσωρινά μηνύματα (showMessage).

        Ο ενεργός πελάτης μετακόμισε πάνω δεξιά (active_client), όπου δεν τον
        σκεπάζει η πρόοδος της λήψης.
        """
        self._set_status_client([])

    def _progress_strip(self) -> QWidget:
        """Ζει έξω από το stack, ώστε η πρόοδος να φαίνεται σε όποια σελίδα κι
        αν βρίσκεται ο χρήστης."""
        strip = QWidget()
        box = QVBoxLayout(strip)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(3)

        line = QHBoxLayout()
        self.progress_label = QLabel("")
        self.progress_label.setObjectName("muted")
        line.addWidget(self.progress_label, 1)
        self.progress_stats = QLabel("")
        self.progress_stats.setStyleSheet("font-weight:600;")
        line.addWidget(self.progress_stats)
        box.addLayout(line)

        self.progress = QProgressBar()
        self.progress.setFormat("%v / %m πελάτες")
        box.addWidget(self.progress)

        # Η τελευταία γραμμή του ιστορικού. Το πλήρες ιστορικό έφυγε από την
        # οθόνη· εδώ μένει μόνο το «τι κάνει τώρα», που είναι και το μόνο που
        # κοιτάει κανείς όσο τρέχει η λήψη.
        self.progress_detail = QLabel("")
        self.progress_detail.setObjectName("muted")
        self.progress_detail.setToolTip(
            "Η τελευταία ενέργεια. Το πλήρες ιστορικό γράφεται στο αρχείο "
            "καταγραφής (μενού: Βοήθεια → Αρχείο καταγραφής)."
        )
        box.addWidget(self.progress_detail)

        strip.setVisible(False)
        self._strip = strip
        return strip

    def _clients_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # Κλειδιά που δεν ανοίγουν: το μόνο πρόβλημα που δεν φαίνεται πουθενά
        # αλλού. Ο πίνακας έλεγε «Διαθέσιμος», η καρτέλα έδειχνε κενά πεδία, και
        # η λήψη αποτύγχανε — τρία συμπτώματα, καμία εξήγηση.
        self.lbl_locked = QLabel("")
        self.lbl_locked.setWordWrap(True)
        self.lbl_locked.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_locked.setStyleSheet(
            f"background:{CURRENT.panel_alt};border:1px solid {CURRENT.warn};"
            f"border-radius:8px;padding:9px 12px;color:{CURRENT.txt};"
        )
        self.lbl_locked.setVisible(False)
        layout.addWidget(self.lbl_locked)

        filters = QHBoxLayout()
        filters.setSpacing(7)
        self.combo_filter = QComboBox()
        self.combo_filter.addItems(_FILTERS)
        self.combo_filter.setFixedWidth(160)
        self.combo_filter.setToolTip("Ποιους πελάτες να δείχνει ο πίνακας")
        self.combo_filter.currentIndexChanged.connect(self._on_client_search)
        filters.addWidget(self.combo_filter)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Αναζήτηση σε όλες τις στήλες…")
        self.search.setToolTip(
            "Φιλτράρει τη λίστα καθώς πληκτρολογείτε. Ψάχνει σε ΚΑΘΕ στήλη: "
            "ΑΦΜ, επωνυμία, κατάσταση, πλήθη, ποσά και τελευταία λήψη."
        )
        self.search.textChanged.connect(self._on_client_search)
        filters.addWidget(self.search)

        # Κόκκινο, και ορατό μόνο όταν υπάρχει ενεργό φίλτρο (αναζήτηση, φίλτρο
        # κατάστασης ή φίλτρο στήλης) — αλλιώς δεν υπάρχει τίποτα να καθαριστεί.
        self.btn_clear_client_filters = QPushButton("  Καθαρισμός φίλτρων")
        self.btn_clear_client_filters.setObjectName("danger")
        self.btn_clear_client_filters.setIcon(icon("cancel", CURRENT.bad))
        self.btn_clear_client_filters.setToolTip(
            "Επαναφορά αναζήτησης και φίλτρων (κατάστασης και στηλών)"
        )
        self.btn_clear_client_filters.clicked.connect(self._clear_client_filters)
        filters.addWidget(self.btn_clear_client_filters)
        filters.addStretch()

        self.btn_clients_refresh = QPushButton("  Ανανέωση")
        self.btn_clients_refresh.setIcon(icon("refresh", CURRENT.muted))
        self.btn_clients_refresh.setToolTip("Ξαναδιαβάζει τη λίστα πελατών από τη βάση")
        self.btn_clients_refresh.clicked.connect(self.reload_clients)
        filters.addWidget(self.btn_clients_refresh)

        # Διακόπτης για το δεξί panel. Μέχρι τώρα άνοιγε και έκλεινε μόνο του με
        # την επιλογή πελάτη και ο χρήστης δεν είχε κανέναν τρόπο να πει «άσε με
        # να δω τον πίνακα ολόκληρο». Η επιλογή του θυμάται.
        #
        # Ζει σε ΑΥΤΗ τη γραμμή και όχι στη μπάρα επιλογής από κάτω: εκείνη έχει
        # ήδη τέσσερα κουμπιά και μια επεξήγηση, και όταν ο χρήστης στενεύει τον
        # πίνακα (κάτι που τώρα επιτρέπεται) τα κείμενα κόβονταν στη μέση.
        self.btn_panel = QPushButton("  Λεπτομέρειες")
        self.btn_panel.setCheckable(True)
        self.btn_panel.setChecked(self._panel_wanted)
        self.btn_panel.setIcon(icon("info", CURRENT.muted))
        self.btn_panel.setToolTip(
            "Δείχνει ή κρύβει το πλαϊνό panel με τα στοιχεία του πελάτη.\n"
            "Το πλάτος του αλλάζει σέρνοντας το χώρισμα και το θυμάται η εφαρμογή."
        )
        self.btn_panel.toggled.connect(self._on_panel_toggled)
        filters.addWidget(self.btn_panel)
        layout.addLayout(filters)

        # --- μπάρα επιλογής, ακριβώς πάνω από τον πίνακα
        selbar = QHBoxLayout()
        selbar.setSpacing(7)
        self.lbl_selcount = QLabel("")
        self.lbl_selcount.setToolTip("Πόσοι πελάτες είναι επιλεγμένοι για λήψη")
        selbar.addWidget(self.lbl_selcount)
        selbar.addStretch()

        hint = QLabel("Κλικ στο κουτάκι για επιλογή · διπλό κλικ: επιλογή/αποεπιλογή")
        hint.setObjectName("muted")
        # Η επεξήγηση δίνει χώρο πρώτη. Τώρα που ο πίνακας μπορεί να στενέψει
        # (το χώρισμα με το panel σέρνεται), χωρίς αυτό το Qt μοίραζε τη ζημιά
        # στα κουμπιά και το «Αποεπιλογή όλων» έβγαινε «ποεπιλογή όλω».
        hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        selbar.addWidget(hint)

        self.btn_check_all = QPushButton("Επιλογή όλων")
        self.btn_check_all.setToolTip("Επιλέγει όσους πελάτες δείχνει ο πίνακας")
        self.btn_check_all.clicked.connect(lambda: self._check_shown(True))
        selbar.addWidget(self.btn_check_all)

        self.btn_check_none = QPushButton("Αποεπιλογή όλων")
        self.btn_check_none.setToolTip("Καθαρίζει όλες τις επιλογές")
        self.btn_check_none.clicked.connect(lambda: self._check_shown(False))
        selbar.addWidget(self.btn_check_none)

        self.btn_delete_clients = QPushButton("  Διαγραφή επιλεγμένων")
        self.btn_delete_clients.setObjectName("danger")
        self.btn_delete_clients.setIcon(icon("delete", CURRENT.bad))
        self.btn_delete_clients.setToolTip(
            "Διαγράφει τους επιλεγμένους πελάτες (ίδιο με το πλήκτρο Delete)"
        )
        self.btn_delete_clients.clicked.connect(self._delete_selected)
        selbar.addWidget(self.btn_delete_clients)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        # Ο πίνακας μπαίνει σε δικό του container μαζί με τη μπάρα επιλογής,
        # ώστε η μπάρα να κάθεται ΑΚΡΙΒΩΣ πάνω από τον πίνακα και όχι πάνω από
        # ολόκληρο το splitter (που θα σκέπαζε και το panel ανάλυσης).
        table_holder = QWidget()
        # Ρητό (μικρό) ελάχιστο: αλλιώς το QSplitter σέβεται το minimumSizeHint
        # του πίνακα με τις δέκα στήλες, που ξεπερνά τα χίλια pixel — και τότε
        # το χώρισμα δεν σέρνεται καθόλου προς τα αριστερά, όσο κι αν το τραβά ο
        # χρήστης. Ο πίνακας έχει δική του οριζόντια μπάρα κύλισης.
        table_holder.setMinimumWidth(320)
        holder_box = QVBoxLayout(table_holder)
        holder_box.setContentsMargins(0, 0, 0, 0)
        holder_box.setSpacing(6)
        holder_box.addLayout(selbar)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        # Γρήγορα φίλτρα στην κεφαλίδα (ΑΦΜ, Επωνυμία, Κατάσταση), όπως στα
        # παραστατικά. Πρέπει να μπει ΠΡΙΝ το setup_columns (που ρυθμίζει την
        # κεφαλίδα), γι' αυτό κρατάμε αναφορά ώστε να μην τον μαζέψει ο GC.
        from .table_filter import TableColumnFilter
        self._client_col_filter = TableColumnFilter(
            self.table, (_COL_VAT, _COL_LABEL, _COL_STATUS)
        )
        self._client_col_filter.filtersChanged.connect(self._update_client_filter_ui)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setSortingEnabled(True)
        setup_columns(self.table, _COLUMN_SPEC, self._prefs, "clients")
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.doubleClicked.connect(self._on_double_click)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        # Πλήκτρο Delete. Ήταν δεμένο στον πίνακα, οπότε λειτουργούσε μόνο όταν
        # ο πίνακας είχε την εστίαση — και μετά από ένα κλικ σε checkbox ή στην
        # αναζήτηση δεν έκανε τίποτα. Τώρα ακούει σε όλο το παράθυρο και
        # φιλτράρει μόνο του πού επιτρέπεται (δείτε _delete_selected).
        delete_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self)
        delete_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        delete_shortcut.activated.connect(self._delete_selected)
        # Και το Backspace: στα φορητά χωρίς πλήκτρο Delete είναι ο μόνος τρόπος.
        backspace = QShortcut(QKeySequence(Qt.Key.Key_Backspace), self)
        backspace.setContext(Qt.ShortcutContext.WindowShortcut)
        backspace.activated.connect(self._delete_selected)
        # Το κουτάκι επιλογής αλλάζει με άμεσο κλικ πάνω του, με τα κουμπιά
        # «Επιλογή/Αποεπιλογή όλων», ή με διπλό κλικ στη γραμμή (γρήγορος τρόπος).
        holder_box.addWidget(self.table)
        splitter.addWidget(table_holder)

        self.analysis = AnalysisPanel()
        self.analysis.filter_requested.connect(self._open_documents_filtered)
        self.analysis.supplier_requested.connect(self._open_documents_supplier)
        self.analysis.type_requested.connect(self._open_documents_type)
        self.analysis.fill_gaps_requested.connect(self._fill_gap)
        splitter.addWidget(self.analysis)
        # Ο πίνακας παίρνει τη μερίδα του λέοντος: με 9 στήλες, ό,τι δώσουμε στην
        # ανάλυση το πληρώνει η στήλη της επωνυμίας.
        splitter.setSizes([840, self._panel_width()])
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        # Το πλάτος που θα διαλέξει ο χρήστης σέρνοντας το χώρισμα είναι δικό
        # του και επιβιώνει: αλλιώς κάθε άνοιγμα το επανέφερε στα 440.
        self._panel_splitter = splitter
        splitter.splitterMoved.connect(lambda *_: self._remember_panel_width())
        layout.addWidget(splitter)

        # Κλειστό μέχρι να επιλεγεί πελάτης: χωρίς επιλογή δεν έχει τι να δείξει,
        # και ένα άδειο panel απλώς τρώει 440 pixel από τον πίνακα.
        self.analysis.setVisible(False)
        self._panel_open = False
        self._panel_anim: QPropertyAnimation | None = None
        return page

    # ------------------------------------------------------------- tooltips
    def _apply_tooltips(self, enabled: bool) -> None:
        """Ανάβει/σβήνει όλα τα βοηθητικά μηνύματα.

        Το αρχικό κείμενο αποθηκεύεται τη στιγμή που το συναντάμε, όχι μία φορά
        στην εκκίνηση: τα πλακίδια και οι γραμμές των πινάκων φτιάχνονται ξανά
        συνέχεια, οπότε μια εφάπαξ συλλογή θα τα έχανε.
        """
        self._tooltips_on = enabled
        for w in self.findChildren(QWidget):
            stored = w.property("help_text")
            if not stored and w.toolTip():
                stored = w.toolTip()
                w.setProperty("help_text", stored)
            if stored:
                w.setToolTip(stored if enabled else "")
            # Οι επεξηγηματικές γραμμές κάτω από τους τίτλους των σελίδων —
            # το αντίστοιχο των `<p class="sub">` του web — ακολουθούν τον ίδιο
            # διακόπτη: «Βοηθητικά μηνύματα» σημαίνει όλες τις επεξηγήσεις.
            if w.property("help_line"):
                w.setVisible(enabled)
        # Η ενσωματωμένη σελίδα του e-Τιμολόγιο έχει τα δικά της βοηθητικά
        # μηνύματα: ο διακόπτης πρέπει να τα σβήνει κι εκεί, αλλιώς μισή
        # εφαρμογή τα δείχνει και η άλλη μισή όχι.
        self._etim_call("set_tooltips", enabled)

    def _etim_call(self, name: str, *args) -> None:
        """Προωθεί μια ρύθμιση στο κέλυφος του e-Τιμολόγιο, αν υπάρχει.

        Το κέλυφος φτιάχνεται τεμπέλικα και σε εγκατάσταση χωρίς QtWebEngine
        είναι το παλιό, native — γι' αυτό τίποτα δεν θεωρείται δεδομένο.
        """
        shell = getattr(self, "etimologio", None)
        handler = getattr(shell, name, None)
        if callable(handler):
            try:
                handler(*args)
            except Exception:  # noqa: BLE001 — μια ρύθμιση δεν ρίχνει την εφαρμογή
                log.debug("Η ρύθμιση «%s» δεν πέρασε στο e-Τιμολόγιο", name)

    def _refresh_tooltips(self) -> None:
        if not self._tooltips_on:
            self._apply_tooltips(False)

    # --------------------------------------------------- φίλτρα λίστας πελατών
    def _client_filters_active(self) -> bool:
        return bool(
            self.search.text().strip()
            or self.combo_filter.currentIndex() != 0
            or self._client_col_filter.has_filters()
        )

    def _update_client_filter_ui(self) -> None:
        self.btn_clear_client_filters.setVisible(self._client_filters_active())

    def _clear_client_filters(self) -> None:
        self._client_col_filter.clear()
        self.combo_filter.setCurrentIndex(0)
        self.search.clear()  # πυροδοτεί _on_client_search
        self._update_client_filter_ui()

    def _refresh_locked_notice(self) -> None:
        """Ποιων πελατών το κλειδί δεν ανοίγει — και τι να κάνει ο χρήστης."""
        try:
            self._locked_vats = set(repo.unreadable_clients(self.conn, self.crypto))
        except Exception:  # noqa: BLE001 — μια ένδειξη δεν ρίχνει την οθόνη
            self._locked_vats = set()
        label = getattr(self, "lbl_locked", None)
        if label is None:
            return
        count = len(self._locked_vats)
        label.setVisible(bool(count))
        if not count:
            return
        label.setText(
            f"🔑 <b>{count} πελάτες έχουν κλειδί API που δεν ανοίγει.</b> "
            "Το κλειδί κρυπτογράφησης αυτού του φακέλου (<code>.enckey</code>) "
            "δεν είναι αυτό με το οποίο αποθηκεύτηκαν — συμβαίνει όταν γίνει "
            "επαναφορά βάσης σε φάκελο που στήθηκε από την αρχή. Τα υπόλοιπα "
            "δεδομένα τους είναι ακέραια· μόνο τα διαπιστευτήρια δεν "
            "διαβάζονται, οπότε η λήψη δεν μπορεί να τρέξει.<br>"
            "<b>Λύση:</b> «Πελάτες → Εισαγωγή από Excel» με το αρχείο κωδικών, "
            "ή γράψτε ξανά το κλειδί σε όποιον χρειάζεται. "
            "Αν έχετε αντίγραφο ασφαλείας μαζί με το <code>.enckey</code> του, "
            "η «Επαναφορά» το βάζει πλέον μόνη της."
        )

    def _client_haystack(self, row, stats: dict, last_dl: dict) -> str:
        """Ό,τι ΒΛΕΠΕΙ ο χρήστης σε μια γραμμή, ως ένα πεζό κείμενο.

        Η αναζήτηση κοίταζε μόνο ΑΦΜ και επωνυμία, ενώ ο πίνακας δείχνει δέκα
        στήλες: το «διαθέσιμος», ο αριθμός παραστατικών ή η ημερομηνία της
        τελευταίας λήψης ήταν μπροστά στα μάτια του χρήστη και δεν βρίσκονταν.
        Τα ποσά μπαίνουν και όπως εμφανίζονται και ακατέργαστα, ώστε το «1234»
        να βρίσκει και το «1.234,56».
        """
        s = stats.get(row["id"])
        income = (s["income"] if s else 0.0) or 0.0
        expense = (s["expense"] if s else 0.0) or 0.0
        parts = [
            row["vat"], row["label"] or "",
            _STATUS_READY if row["status"] == "ready" else _STATUS_NO_KEY,
            str((s["c"] if s else 0) or 0),
            str((s["dn"] if s else 0) or 0),
            str((s["u"] if s else 0) or 0),
            money(income), f"{income:.2f}",
            money(expense), f"{expense:.2f}",
            last_dl.get(row["id"], ("—", 0.0))[0],
            # Και η αληθινή κατάσταση: «κλειδωμένο» πρέπει να βρίσκεται.
            _STATUS_LOCKED if row["vat"] in self._locked_vats else "",
        ]
        return " ".join(parts).lower()

    # ------------------------------------------------------------- δεδομένα
    def reload_clients(self) -> None:
        """Ξαναδιαβάζει τους πελάτες από τη βάση και ξαναγεμίζει τη λίστα."""
        self._update_client_filter_ui()
        self._refresh_locked_notice()
        self._load_client_data()
        self._render_clients()
        all_rows = self._client_data[0]
        ready = sum(1 for r in all_rows if r["status"] == "ready")
        self._set_counts_status(
            f"{len(all_rows)} πελάτες · {ready} διαθέσιμοι · "
            f"{len(all_rows) - ready} χωρίς κλειδί API · "
            f"{len(self._checked)} επιλεγμένοι για λήψη"
        )
        self.sync_page.checked = set(self._checked)
        self.sync_page.load_clients(self.conn)
        self._update_selcount()
        self._refresh_tooltips()
        # Σημειώνουμε την τρέχουσα κατάσταση του αρχείου: ο watcher ανανεώνει
        # μόνο όταν αλλάξει από ΑΛΛΟΝ (δείτε _poll_db).
        self._last_db_mtime = self._db_mtime()

    def _on_client_search(self, *_args) -> None:
        """Αναζήτηση / φίλτρο «Εμφάνιση»: ΜΟΝΟ φιλτράρισμα στη μνήμη.

        Κάθε πλήκτρο ξανάτρεχε όλο το `reload_clients`: τα σύνολα της χρήσης
        πάνω σε όλα τα παραστατικά (δεκάδες χιλιάδες), τον έλεγχο κλειδιών, τη
        λίστα της Λήψης. Στη βάση του χρήστη (88.000 παραστατικά, 262 πελάτες)
        κάθε γράμμα «κολλούσε». Τα δεδομένα δεν αλλάζουν όσο γράφει.
        """
        self._update_client_filter_ui()
        if getattr(self, "_client_data", None) is None:
            self.reload_clients()
            return
        self._render_clients()

    def _load_client_data(self) -> None:
        """Το ακριβό κομμάτι: πελάτες, σύνολα χρήσης, ό,τι ψάχνει η αναζήτηση."""
        all_clients = repo.list_clients(self.conn)
        stats = {
            r["client_id"]: r
            for r in self.conn.execute(
                # Τα μετρητά αφορούν τη χρήση (το «iy»)· η τελευταία λήψη όχι —
                # είναι γεγονός του υπολογιστή, όχι της χρήσης.
                f"""SELECT d.client_id, SUM({_IN_YEAR}) c,
                          SUM({_IN_YEAR} AND d.status='downloaded') dn,
                          SUM({_IN_YEAR} AND d.classification='unclassified') u,
                          COALESCE(SUM(CASE WHEN {_IN_YEAR} AND {_INCOME_SQL}
                                            THEN {signed_sql('d.total_value', 'd.invoice_type')}
                                                 - d.asset_sale_amount ELSE 0 END),0) income,
                          COALESCE(SUM(CASE WHEN {_IN_YEAR} AND {_EXPENSE_SQL}
                                            THEN {signed_sql('d.total_value', 'd.invoice_type')} ELSE 0 END),0) expense,
                          MAX(CASE WHEN d.status='downloaded'
                                   THEN d.updated_at END) last_dl
                   FROM documents d JOIN clients c ON c.id = d.client_id
                   GROUP BY d.client_id""",
                dict(zip(("y0", "y1"), self._year_iso())),
            )
        }
        # Ώρα τελευταίας λήψης ανά ΑΦΜ, έτοιμη για εμφάνιση/ταξινόμηση.
        last_dl: dict[int, tuple[str, float]] = {}
        for cid, s in stats.items():
            last_dl[cid] = _fmt_last_download(s["last_dl"])
        haystacks = {r["id"]: self._client_haystack(r, stats, last_dl) for r in all_clients}
        self._client_data = (all_clients, stats, last_dl, haystacks)

    def _render_clients(self) -> None:
        """Φιλτράρει τα αποθηκευμένα δεδομένα και γεμίζει τον πίνακα (χωρίς βάση)."""
        all_clients, stats, last_dl, haystacks = self._client_data
        rows = list(all_clients)
        # Κρατάμε την τρέχουσα επιλογή ΚΑΤΑ ΑΦΜ, όχι κατά index: μετά το resort ο
        # ίδιος index δείχνει άλλον πελάτη — γι' αυτό «άλλαζε μόνος του» ο ενεργός
        # πελάτης μετά τη λήψη. Την επαναφέρουμε στο τέλος (_reselect_vats).
        keep_selected = set(self._selected_vats(only_ready=False))
        needle = self.search.text().strip().lower()
        mode = self.combo_filter.currentText()

        if mode == "Διαθέσιμοι":
            rows = [r for r in rows if r["status"] == "ready"]
        elif mode == "Χωρίς κλειδί API":
            rows = [r for r in rows if r["status"] != "ready"]
        elif mode == "Με αχαρακτήριστα":
            rows = [r for r in rows
                    if stats.get(r["id"]) and (stats[r["id"]]["u"] or 0) > 0]
        if needle:
            rows = [r for r in rows if needle in haystacks.get(r["id"], "")]

        # Ο ενεργός / μόλις προστεθείς πελάτης πάει στην κορυφή, εφόσον ο
        # χρήστης δεν έχει διαλέξει δική του ταξινόμηση (τότε σεβόμαστε αυτήν).
        pin = self._pinned_vat
        if pin and not getattr(self.table, "_sort_chosen", False):
            rows = sorted(rows, key=lambda r: r["vat"] != pin)

        self.table.blockSignals(True)
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            s = stats.get(row["id"])
            total = (s["c"] if s else 0) or 0
            done = (s["dn"] if s else 0) or 0
            uncls = (s["u"] if s else 0) or 0
            income = (s["income"] if s else 0.0) or 0.0
            expense = (s["expense"] if s else 0.0) or 0.0
            client_status = row["status"]
            is_ready = client_status == "ready"
            # «Διαθέσιμος» σημαίνει «μπορεί να κατεβάσει». Όταν το κλειδί δεν
            # αποκρυπτογραφείται δεν μπορεί — και το να το λέει «Διαθέσιμο»
            # στέλνει τον χρήστη να ψάχνει τη λήψη αντί για το κλειδί.
            is_locked = is_ready and row["vat"] in self._locked_vats
            status_label = (_STATUS_LOCKED if is_locked
                            else _STATUS_READY if is_ready else _STATUS_NO_KEY)

            check = QTableWidgetItem()
            # Επιλέξιμοι ΟΛΟΙ, ακόμη κι όσοι δεν έχουν κλειδί: το τσεκάρισμα
            # χρησιμεύει και για μαζική διαγραφή, όχι μόνο για λήψη. Όσοι δεν
            # έχουν κλειδί απλώς παραλείπονται από την ίδια τη λήψη (on_sync).
            check.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
            )
            check.setCheckState(
                Qt.CheckState.Checked if row["vat"] in self._checked
                else Qt.CheckState.Unchecked
            )
            check.setData(Qt.ItemDataRole.UserRole, row["vat"])
            if not is_ready:
                check.setToolTip(
                    "Χωρίς κλειδί API: δεν κατεβάζει, αλλά επιλέγεται για "
                    "διαγραφή ή άλλες μαζικές ενέργειες"
                )
            self.table.setItem(i, _COL_CHECK, check)

            last_text, last_key = last_dl.get(row["id"], ("—", 0.0))
            cells = {
                _COL_VAT: row["vat"],
                _COL_LABEL: row["label"] or "",
                _COL_STATUS: status_label,
                4: str(total), 5: str(done), 6: str(uncls),
                7: money(income) if income else "—",
                8: money(expense) if expense else "—",
                _COL_LAST: last_text,
            }
            sort_keys: dict[int, float] = {4: total, 5: done, 6: uncls,
                                           7: income, 8: expense,
                                           _COL_LAST: last_key}
            for col, text in cells.items():
                if col in sort_keys:
                    item = SortableItem(text, sort_keys[col])
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight
                                          | Qt.AlignmentFlag.AlignVCenter)
                else:
                    item = QTableWidgetItem(text)
                if col == _COL_STATUS:
                    item.setForeground(QColor(
                        CURRENT.warn if is_locked
                        else CURRENT.ok if is_ready else CURRENT.bad))
                    if is_locked:
                        item.setToolTip(
                            "Το κλειδί API υπάρχει αποθηκευμένο αλλά ΔΕΝ ανοίγει με "
                            "το κλειδί κρυπτογράφησης αυτού του φακέλου (.enckey).\n"
                            "Συμβαίνει όταν γίνει επαναφορά βάσης σε φάκελο που "
                            "στήθηκε από την αρχή.\n"
                            "Λύση: ξανακάντε εισαγωγή του Excel κωδικών, ή γράψτε "
                            "ξανά το κλειδί στην καρτέλα του πελάτη."
                        )
                if col == 5 and done:
                    item.setForeground(QColor(CURRENT.ok))
                if col == 6 and uncls:
                    item.setForeground(QColor(CURRENT.warn))
                if col == 7 and income:
                    item.setForeground(QColor(CURRENT.ok))
                if col == 8 and expense:
                    item.setForeground(QColor(CURRENT.warn))
                self.table.setItem(i, col, item)

        self.table.setSortingEnabled(True)
        resort(self.table)
        self._highlight_pinned()
        self._reselect_vats(keep_selected)
        self.table.blockSignals(False)

    def _reselect_vats(self, vats: set[str]) -> None:
        """Επαναφέρει την επιλογή του πίνακα κατά ΑΦΜ μετά από rebuild.

        Καλείται με μπλοκαρισμένα signals, ώστε να μην πυροδοτηθεί το
        _on_selection κατά την ανανέωση — η επιλογή απλώς «ακολουθεί» τον ίδιο
        πελάτη αντί να μένει σε σταθερή γραμμή.
        """
        if not vats:
            return
        from PySide6.QtCore import QItemSelectionModel

        sel = self.table.selectionModel()
        sel.clearSelection()
        flag = (QItemSelectionModel.SelectionFlag.Select
                | QItemSelectionModel.SelectionFlag.Rows)
        model = self.table.model()
        for i in range(self.table.rowCount()):
            vit = self.table.item(i, _COL_VAT)
            if vit is not None and vit.text() in vats:
                sel.select(model.index(i, 0), flag)

    def _set_pinned(self, vat: str | None) -> None:
        """Ορίζει τον πελάτη που «κρατιέται» στην κορυφή και φωτίζεται.

        Χρησιμοποιείται για τον μόλις προστεθέντα (ώστε να μη χαθεί μέσα στη
        λίστα) και για τον ενεργό. Δεν φιλτράρει — απλώς φέρνει στην κορυφή.
        """
        self._pinned_vat = vat or None

    def _highlight_pinned(self) -> None:
        """Βρίσκει τη γραμμή του καρφιτσωμένου πελάτη, τη φωτίζει και κυλά ως εκεί."""
        vat = self._pinned_vat
        if not vat:
            return
        for i in range(self.table.rowCount()):
            item = self.table.item(i, _COL_VAT)
            if item is not None and item.text() == vat:
                self.table.scrollToItem(item,
                                        QAbstractItemView.ScrollHint.PositionAtCenter)
                for col in range(self.table.columnCount()):
                    cell = self.table.item(i, col)
                    if cell is not None:
                        cell.setBackground(QColor(CURRENT.chip))
                return

    def _on_double_click(self, index) -> None:
        """Διπλό κλικ σε γραμμή πελάτη: επιλογή/αποεπιλογή (checkbox) του πελάτη.

        Το checkbox ορίζει ποιοι μπαίνουν στις μαζικές ενέργειες (λήψη/διαγραφή).
        Το διπλό κλικ είναι ο γρήγορος τρόπος να τον βάλει/βγάλει χωρίς να
        σημαδέψει το μικρό κουτάκι.

        Δεύτερο διπλό κλικ στον **ίδιο** πελάτη σημαίνει «πάρ' τον από πάνω
        μου»: έφευγε μόνο το τικ, αλλά η γραμμή έμενε φωτισμένη και πάνω δεξιά
        συνέχιζε να γράφει «Ενεργός πελάτης», οπότε η επόμενη ενέργεια αφορούσε
        ακόμη αυτόν.
        """
        row = index.row()
        item = self.table.item(row, _COL_CHECK)
        was_checked = item is not None and item.checkState() is Qt.CheckState.Checked
        self._toggle_checked({row})
        if not was_checked:
            return
        vat_item = self.table.item(row, _COL_VAT)
        vat = vat_item.text() if vat_item is not None else ""
        self.table.clearSelection()
        if self._pinned_vat == vat:
            self._set_pinned(None)
        self._on_selection(animate=False)

    def _toggle_checked(self, rows: set[int]) -> None:
        self.table.blockSignals(True)
        for row in rows:
            item = self.table.item(row, _COL_CHECK)
            if item is None or not (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                continue
            checked = item.checkState() is Qt.CheckState.Checked
            item.setCheckState(
                Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked
            )
            vat = item.data(Qt.ItemDataRole.UserRole)
            if checked:
                self._checked.discard(vat)
            else:
                self._checked.add(vat)
        self.table.blockSignals(False)
        self._sync_checked()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != _COL_CHECK:
            return
        vat = item.data(Qt.ItemDataRole.UserRole)
        if not vat:
            return
        if item.checkState() is Qt.CheckState.Checked:
            self._checked.add(vat)
        else:
            self._checked.discard(vat)
        self._sync_checked()

    def _sync_checked(self) -> None:
        """Οι δύο λίστες (Πελάτες / Λήψη) δείχνουν την ίδια επιλογή."""
        self.sync_page.set_checked(self._checked)
        self._update_selcount()
        self._set_counts_status(
            f"{len(self._checked)} πελάτες επιλεγμένοι για λήψη"
            if self._checked else "Κανένας επιλεγμένος — η λήψη θα γίνει για όλους"
        )

    def _update_selcount(self) -> None:
        n = len(self._checked)
        if not n:
            self.lbl_selcount.setText("Κανένας επιλεγμένος — θα κατέβουν όλοι οι διαθέσιμοι")
            self.lbl_selcount.setStyleSheet(f"color:{CURRENT.muted};")
            return
        ready = {r["vat"] for r in repo.list_clients(self.conn, only_ready=True)}
        no_key = sum(1 for v in self._checked if v not in ready)
        if no_key:
            # Κάποιοι επιλεγμένοι δεν έχουν κλειδί: δεν κατεβαίνουν, αλλά μετρούν
            # για μαζική διαγραφή. Το λέμε ρητά ώστε να μη μπερδευτεί ο αριθμός.
            self.lbl_selcount.setText(
                f"✓ {n} επιλεγμένοι ({n - no_key} για λήψη, {no_key} χωρίς κλειδί)"
            )
        else:
            self.lbl_selcount.setText(f"✓ {n} επιλεγμένοι για λήψη")
        self.lbl_selcount.setStyleSheet(f"color:{CURRENT.accent}; font-weight:600;")

    def _on_sync_selection(self, _: int) -> None:
        """Η επιλογή άλλαξε από τη σελίδα Λήψης."""
        if self._checked != self.sync_page.checked:
            self._checked = set(self.sync_page.checked)
            self.reload_clients()

    def _check_shown(self, checked: bool) -> None:
        if not checked:
            # «Αποεπιλογή όλων» σημαίνει ΚΑΝΕΝΑΣ — και ο ενεργός πελάτης είναι
            # κι αυτός επιλογή: έμενε φωτισμένος πάνω δεξιά και η Λήψη συνέχιζε
            # να λέει «1 επιλεγμένος», ενώ ο χρήστης μόλις τα είχε καθαρίσει όλα.
            self.table.clearSelection()
            self._set_pinned(None)
        self.table.blockSignals(True)
        for i in range(self.table.rowCount()):
            item = self.table.item(i, _COL_CHECK)
            if item is None or not (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                continue
            item.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            vat = item.data(Qt.ItemDataRole.UserRole)
            if checked:
                self._checked.add(vat)
            else:
                self._checked.discard(vat)
        self.table.blockSignals(False)
        ready_vats = {r["vat"] for r in repo.list_clients(self.conn, only_ready=True)}
        downloadable = len(self._checked & ready_vats)
        self.sync_page.set_target(downloadable, len(ready_vats))
        self._update_selcount()
        self.reload_clients()
        if not checked:
            # Μετά το ξαναχτίσιμο του πίνακα: η ετικέτα «Ενεργός πελάτης», το
            # panel ανάλυσης και τα μενού ακολουθούν την άδεια επιλογή.
            self.table.clearSelection()
            self._on_selection(animate=False)

    def _selected_vats(self, only_ready: bool = True) -> list[str]:
        """Οι *φωτισμένες* γραμμές — για ανάλυση και εξαγωγές.

        Διαφορετικό από το _checked, που ορίζει ποιοι θα κατέβουν.
        """
        rows = {i.row() for i in self.table.selectedIndexes()}
        out: list[str] = []
        for r in sorted(rows):
            vat_item = self.table.item(r, _COL_VAT)
            status_item = self.table.item(r, _COL_STATUS)
            if not vat_item or not status_item:
                continue
            if only_ready and status_item.text() != _STATUS_READY:
                continue
            out.append(vat_item.text())
        return out

    def _label_for(self, vat: str) -> str:
        row = self.conn.execute("SELECT label FROM clients WHERE vat=?", (vat,)).fetchone()
        return (row["label"] if row else "") or vat

    def _on_selection(self, animate: bool = True) -> None:
        vats = self._selected_vats(only_ready=False)
        # Όχι πρόσβαση στα Παραστατικά όσο τρέχει λήψη (η βάση αλλάζει συνεχώς).
        self.menu.set_enabled_action(
            "documents", len(vats) == 1 and self._thread is None
        )
        # Ο ενεργός πελάτης (μονή επιλογή) γίνεται ο καρφιτσωμένος, ώστε στην
        # επόμενη ανανέωση να εμφανίζεται στην κορυφή. Δεν ανανεώνουμε τώρα —
        # θα ήταν ενοχλητικό να πηδά η γραμμή κάτω από το ποντίκι.
        self._pinned_vat = vats[0] if len(vats) == 1 else self._pinned_vat
        if vats:
            if len(vats) == 1:
                self.analysis.show_client(self.conn, vats[0], self._fiscal_year)
            else:
                self.analysis.show_placeholder(f"{len(vats)} πελάτες επιλεγμένοι.")
            already = self._panel_open
            # Αν ο χρήστης το έκλεισε ρητά, μια νέα επιλογή ΔΕΝ του το ξαναρίχνει
            # στα μούτρα: ο διακόπτης είναι δικός του.
            self._set_panel_open(self._panel_wanted, animate=animate)
            if already and animate and self._panel_wanted:
                self._nudge_panel()
        else:
            # Καμία επιλογή: το panel κλείνει αντί να δείχνει άδειο κουτί.
            self._set_panel_open(False, animate=animate)
        self._set_status_client(vats)
        self._refresh_tooltips()

    def _set_status_client(self, vats: list[str]) -> None:
        if len(vats) == 1:
            self.active_client.setText(
                f"● Ενεργός πελάτης: {self._label_for(vats[0])} · {vats[0]}"
            )
            self.active_client.setStyleSheet(
                f"color:{CURRENT.accent}; font-weight:600;"
            )
        else:
            self.active_client.setText(
                f"{len(vats)} πελάτες επιλεγμένοι" if vats
                else "Κανένας πελάτης επιλεγμένος"
            )
            self.active_client.setStyleSheet(f"color:{CURRENT.muted};")

    def _panel_width(self) -> int:
        """Το πλάτος που άφησε ο χρήστης — ή το προεπιλεγμένο την πρώτη φορά."""
        try:
            saved = int(self._prefs.value("panel/width", _PANEL_W))
        except (TypeError, ValueError):
            saved = _PANEL_W
        return max(_PANEL_MIN, min(saved, 1200))

    def _remember_panel_width(self) -> None:
        """Κρατά το πλάτος μόνο όταν το panel είναι όντως ανοιχτό.

        Χωρίς τον έλεγχο, το κλείσιμο (πλάτος 0) θα γραφόταν ως προτίμηση και το
        panel δεν θα ξανάνοιγε ποτέ σε ορατό μέγεθος.
        """
        if self._panel_anim is not None or not self.analysis.isVisible():
            return
        width = self.analysis.width()
        if width >= _PANEL_MIN:
            self._prefs.setValue("panel/width", width)

    def _on_panel_toggled(self, checked: bool) -> None:
        """Ο χρήστης πάτησε «Λεπτομέρειες»."""
        self._panel_wanted = checked
        self._prefs.setValue("panel/open", checked)
        if checked:
            # Ανοίγει μόνο αν υπάρχει κάτι να δείξει· αλλιώς περιμένει επιλογή.
            if self._selected_vats(only_ready=False):
                self._set_panel_open(True)
        else:
            self._set_panel_open(False)

    def _set_panel_open(self, open_: bool, *, animate: bool = True) -> None:
        """Ανοίγει/κλείνει το δεξί panel με συρόμενο εφέ.

        Το εφέ είναι πλάτος και όχι διαφάνεια: το fade έκανε το panel να
        τρεμοπαίζει στη θέση του χωρίς να λέει ότι άνοιξε κάτι, ενώ το σύρσιμο
        δείχνει από πού ήρθε.

        Το minimumWidth μηδενίζεται όσο τρέχει η κίνηση — αλλιώς το layout θα
        κρατούσε το panel στα 440 pixel και η «κίνηση» θα ήταν ένα αναπήδημα.
        """
        if self._panel_anim is not None:
            self._panel_anim.stop()
            self._panel_anim = None
        if open_ == self._panel_open and self.analysis.isVisible() == open_:
            return
        self._panel_open = open_

        target = self._panel_width()
        if not animate:
            self.analysis.setVisible(open_)
            self.analysis.setMinimumWidth(_PANEL_MIN if open_ else 0)
            self.analysis.setMaximumWidth(16777215 if open_ else 0)
            return

        self.analysis.setMinimumWidth(0)
        start = self.analysis.width() if self.analysis.isVisible() else 0
        if open_:
            self.analysis.setMaximumWidth(0)
            self.analysis.setVisible(True)
            start = 0

        animation = QPropertyAnimation(self.analysis, b"maximumWidth", self)
        animation.setDuration(200)
        animation.setStartValue(start)
        animation.setEndValue(target if open_ else 0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.finished.connect(lambda: self._panel_settled(open_))
        self._panel_anim = animation
        animation.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def _panel_settled(self, open_: bool) -> None:
        self._panel_anim = None
        if open_:
            # Ξεκλειδώνουμε το πλάτος ώστε ο χρήστης να σύρει το χώρισμα όπως
            # θέλει. Το κατώφλι είναι το ελάχιστο αναγνώσιμο — όχι το πλήρες
            # πλάτος: με 440 ως ελάχιστο, το χώρισμα ΔΕΝ σερνόταν προς τα δεξιά
            # και το panel ήταν στην πράξη κλειδωμένο σε ένα μέγεθος.
            self.analysis.setMaximumWidth(16777215)
            self.analysis.setMinimumWidth(_PANEL_MIN)
            # Και ρητά το πλάτος στο splitter: μόλις ξεκλειδώσει το maximumWidth,
            # το splitter μοιράζει ξανά τον χώρο με βάση ό,τι θυμάται — και
            # θυμάται μηδέν, από όσο ήταν κλειστό. Χωρίς αυτό το panel «άνοιγε»
            # και αμέσως μάζευε στο ελάχιστο.
            target = self._panel_width()
            total = self._panel_splitter.width()
            self._panel_splitter.setSizes([max(0, total - target), target])
        else:
            self.analysis.setVisible(False)

    def _nudge_panel(self) -> None:
        """Σύντομο «σπρώξιμο» όταν αλλάζει πελάτης με το panel ήδη ανοιχτό.

        Το panel ξαναχτίζεται σε κάθε επιλογή· χωρίς ένδειξη η αλλαγή περνά
        απαρατήρητη και δεν φαίνεται ότι αφορά τη γραμμή που μόλις πατήθηκε.
        """
        if self._panel_anim is not None:
            return
        width = self.analysis.width()
        if width < 40:
            return
        self.analysis.setMinimumWidth(0)
        animation = QPropertyAnimation(self.analysis, b"maximumWidth", self)
        animation.setDuration(150)
        animation.setStartValue(int(width * 0.88))
        animation.setEndValue(width)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.finished.connect(lambda: self._panel_settled(True))
        self._panel_anim = animation
        animation.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def _go_sync(self) -> None:
        """Πηγαίνει στη σελίδα λήψης φέρνοντας τον ενεργό (καρφιτσωμένο) πελάτη
        αυτόματα **επιλεγμένο και τσεκαρισμένο** — ώστε να μη χρειάζεται να τον
        ξαναδιαλέξει ο χρήστης. Δεν αγγίζει τυχόν άλλες υπάρχουσες επιλογές."""
        if self._pinned_vat:
            self._select_and_check_vat(self._pinned_vat)
        self._show_page("sync")

    def _select_and_check_vat(self, vat: str) -> None:
        """Επιλέγει (φωτίζει) και τσεκάρει τη γραμμή του πελάτη, αν είναι
        διαθέσιμος (έχει κλειδί). Όσοι δεν έχουν κλειδί δεν κατεβαίνουν."""
        for i in range(self.table.rowCount()):
            vit = self.table.item(i, _COL_VAT)
            sit = self.table.item(i, _COL_STATUS)
            if not vit or vit.text() != vat:
                continue
            if sit is None or sit.text() != _STATUS_READY:
                return
            self.table.selectRow(i)
            check = self.table.item(i, _COL_CHECK)
            if check is not None and check.checkState() is not Qt.CheckState.Checked:
                # Το setCheckState πυροδοτεί _on_item_changed → μπαίνει στα _checked.
                check.setCheckState(Qt.CheckState.Checked)
            return

    # ---------------------------------------------------------- πλοήγηση
    def _show_page(self, name: str) -> None:
        self.stack.setCurrentIndex(_PAGES.index(name))
        self.menu.set_active(name)
        self._chrome_for(name)
        self._restyle_page(name)

    def _chrome_for(self, name: str) -> None:
        """Τι από το κέλυφος ταιριάζει σε κάθε σελίδα.

        Στην οθόνη επιλογής εφαρμογής δεν έχει νόημα τίποτα από τα δύο: ούτε το
        μενού μιας εφαρμογής που δεν έχεις ακόμη διαλέξει, ούτε ο «ενεργός
        πελάτης». Και ο ενεργός πελάτης είναι έννοια **της Λήψης Παραστατικών**
        — στο e-Τιμολόγιο η αντίστοιχη έννοια είναι η εταιρεία, που έχει δική
        της μπάρα.
        """
        self._chrome_page = name
        chooser = name == "launcher"
        self.menu.setVisible(not chooser)
        self.active_client.setVisible(not chooser and name != "etimologio")
        # Η χρήση αφορά όλη τη Λήψη Παραστατικών — όχι την οθόνη επιλογής ούτε
        # το e-Τιμολόγιο, που έχει δικές του περιόδους.
        downloader = not chooser and name != "etimologio"
        self.fiscal_caption.setVisible(downloader)
        self.fiscal_combo.setVisible(downloader)
        # Η γραμμή κατάστασης μετρά ΠΕΛΑΤΕΣ ΤΗΣ ΛΗΨΗΣ («155 πελάτες · 40
        # διαθέσιμοι · …»). Μέσα στο e-Τιμολόγιο δεν σημαίνει τίποτα και έμενε
        # εκεί σαν υπόλειμμα άλλης εφαρμογής — τη σβήνουμε και την επαναφέρουμε
        # στην επιστροφή.
        if name in ("etimologio", "launcher"):
            self._status_saved = self.status.currentMessage() or getattr(self, "_status_saved", "")
            self.status.clearMessage()
        elif getattr(self, "_status_saved", ""):
            self.status.showMessage(self._status_saved)

    def _set_counts_status(self, text: str) -> None:
        """Η μέτρηση των πελατών της Λήψης — ΜΟΝΟ όπου σημαίνει κάτι.

        Το `_chrome_for` την έσβηνε στην οθόνη επιλογής εφαρμογής, αλλά η λίστα
        πελατών φορτώνει ΜΕΤΑ την εκκίνηση: το «168 πελάτες · 62 διαθέσιμοι…»
        έγραφε από πάνω της και καθόταν κάτω-κάτω στην αρχική οθόνη, μιλώντας
        για μια εφαρμογή που ο χρήστης δεν είχε καν διαλέξει. Κρατιέται και
        επανέρχεται μόλις γυρίσει στη Λήψη.
        """
        self._status_saved = text
        if getattr(self, "_chrome_page", "") in ("etimologio", "launcher"):
            self.status.clearMessage()
            return
        self.status.showMessage(text)

    def _current_page(self) -> str:
        return _PAGES[self.stack.currentIndex()]

    def _open_etimologio(self) -> None:
        """Switch to e-Τιμολόγιο Pro, starting its backend on first open.

        Ολόκληρο το κέλυφος αλλάζει — μενού, λογότυπο και τίτλος παραθύρου —
        ώστε να είναι σαφές ότι δουλεύεις σε άλλη εφαρμογή και να μην
        ανακατεύονται οι ενέργειες των δύο.
        """
        self.etimologio.start()
        # Το e-Τιμολόγιο ανοίγει με το θέμα και τα βοηθητικά μηνύματα που έχει
        # ήδη επιλέξει ο χρήστης στο μενού — όχι με τις δικές του προεπιλογές.
        self._etim_call("set_theme", self._prefs.value("theme", "dark") == "light")
        self._etim_call("set_tooltips", self._tooltips_on)
        self._etim_call("set_desktop_prefs", load_start_minimized(), APP_VERSION)
        self.menu.set_mode("etimologio")
        self.setWindowTitle("e-Τιμολόγιο Pro — Έκδοση Παραστατικών ΑΑΔΕ")
        self._set_mode_icon(etimologio=True)
        self._show_page("etimologio")

    def _leave_etimologio(self) -> None:
        """Επιστροφή στον Timologio Downloader."""
        self.menu.set_mode("downloader")
        self._update_window_title()
        self._set_mode_icon(etimologio=False)
        self._show_page("clients")

    def _set_mode_icon(self, *, etimologio: bool) -> None:
        """Το εικονίδιο του παραθύρου ακολουθεί την ενεργή εφαρμογή.

        Ο τίτλος και το μενού άλλαζαν ήδη· το εικονίδιο έμενε του Downloader,
        οπότε στη γραμμή εργασιών και στο alt-tab οι δύο εφαρμογές ήταν
        δυσδιάκριτες.
        """
        from .icons import logo_pixmap

        icon = QIcon()
        for size in (16, 24, 32, 48, 64, 128):
            pixmap = logo_pixmap(size, etimologio=etimologio)
            if not pixmap.isNull():
                icon.addPixmap(pixmap)
        if not icon.isNull():
            self.setWindowIcon(icon)

    def _choose_app(self, which: str) -> None:
        """Επιλογή από την αρχική οθόνη."""
        if which == "etimologio":
            self._open_etimologio()
        else:
            self._leave_etimologio()

    def open_client_in_etimologio(self, vat: str) -> None:
        """Jump from a Downloader client straight to their e-Τιμολόγιο card."""
        self._open_etimologio()
        self.etimologio.focus_customer(vat)

    def _open_documents(self) -> None:
        self._open_documents_filtered("all")

    def _current_doc_client(self) -> str | None:
        vats = self._selected_vats(only_ready=False)
        return vats[0] if len(vats) == 1 else None

    def _open_documents_filtered(self, filter_key: str) -> None:
        self._open_documents_with(filter_key=filter_key)

    def _open_documents_supplier(self, supplier_vat: str) -> None:
        self._open_documents_with(supplier_vat=supplier_vat)

    def _open_documents_type(self, invoice_type: str) -> None:
        self._open_documents_with(invoice_type=invoice_type)

    def _open_documents_with(
        self, *, filter_key: str = "all", supplier_vat: str = "", invoice_type: str = ""
    ) -> None:
        vat = self._current_doc_client()
        if vat is None:
            return
        # Ένας πελάτης με τρεις χιλιάδες παραστατικά χρειάζεται αισθητό χρόνο
        # για να στηθεί ο πίνακας — χωρίς πέπλο μοιάζει με κόλλημα.
        with self._busy("Φόρτωση παραστατικών…"):
            self.docs.show_client(
                self.conn, vat, self._label_for(vat), filter_key,
                supplier_vat=supplier_vat, invoice_type=invoice_type,
            )
            self._show_page("documents")
            self._refresh_tooltips()

    def _on_menu(self, action: str) -> None:
        handlers = {
            "clients": lambda: self._show_page("clients"),
            "sync": self._go_sync,
            "documents": self._open_documents,
            "add_client": self.on_add_client,
            "import": self.on_import,
            "folder": self.on_open_folder,
            "csv": self.on_export,
            "online_pdf": self.on_download_viewer_only,
            "pending_pdf": self.on_download_backlog,
            "backup": self.on_backup,
            "restore": self.on_restore,
            "wipe": lambda: self.on_wipe(),
            "password": self.on_password,
            "control": lambda: self._show_page("control"),
            "schedule": self._open_schedule,
            "etimologio": self._open_etimologio,
            "downloader": self._leave_etimologio,
            "tour": self.start_tour,
            "manual": self.on_manual,
            "logfile": self.on_open_log,
        }
        # Οι ενότητες του e-Τιμολόγιο έχουν πρόθεμα και πάνε όλες στο shell του.
        if action.startswith("etim_"):
            self._open_etimologio()
            key = action[len("etim_"):]
            # Η ΒΟΗΘΕΙΑ δεν είναι σελίδα: ξενάγηση και εγχειρίδιο του
            # e-Τιμολόγιο, ξεχωριστά από αυτά του Downloader.
            if key == "tour":
                self.etimologio.start_tour()
            elif key == "manual":
                self.etimologio.open_manual()
            elif key == "assistant":
                self.etimologio.toggle_assistant()
            else:
                self.etimologio.open_section(key)
                # Το μενού πρέπει να δείχνει πού βρίσκεται ο χρήστης· οι
                # ενότητες του e-Τιμολόγιο δεν περνούν από το `_show_page`.
                self.menu.set_active(action)
            return
        handler = handlers.get(action)
        if handler:
            handler()

    # ---------------------------------------------------------- θέμα
    def _on_theme(self, light: bool) -> None:
        """Αλλαγή θέματος — μόνο για ό,τι φαίνεται.

        Πριν, κάθε εναλλαγή ξανάχτιζε και τους τρεις πίνακες: τρία ερωτήματα στη
        βάση και εκατοντάδες κελιά, από τα οποία ο χρήστης έβλεπε το ένα τρίτο.
        Τώρα ξαναχτίζεται η τρέχουσα σελίδα και οι άλλες σημειώνονται ως
        ξεπερασμένες — πληρώνονται όταν και αν ανοίξουν.
        """
        name = "light" if light else "dark"
        apply_theme(QApplication.instance(), name)
        self._prefs.setValue("theme", name)
        for window in QApplication.topLevelWidgets():
            if window.isWindow():
                paint_title_bar(window, not light)
        # Τα εικονίδια είναι bitmaps βαμμένα σε χρώμα και οι πίνακες βάφουν
        # κελιά προγραμματιστικά — τίποτα από τα δύο δεν αλλάζει μόνο του από
        # το νέο stylesheet.
        self.menu.restyle()
        self.sync_page.restyle()  # φθηνό: εικονίδια, χωρίς ξαναγέμισμα
        self._set_status_client(self._selected_vats(only_ready=False))
        self._stale = {"clients", "documents"}
        self._restyle_page(self._current_page())
        self._refresh_tooltips()
        # Το e-Τιμολόγιο είναι σελίδα, όχι widget: το stylesheet του Qt δεν την
        # αγγίζει. Ο ίδιος διακόπτης πρέπει να της το πει.
        self._etim_call("set_theme", light)
        self._repaint_everything()

    def _repaint_everything(self) -> None:
        """Αναγκάζει κάθε widget να ξαναζωγραφιστεί με το νέο θέμα.

        Το setStyleSheet ζητά από μόνο του update() σε όλο το δέντρο, αλλά όσα
        widgets δεν τα αγγίζει ο χρήστης κρατούσαν τα παλιά pixel: το πλαϊνό
        μενού έμενε σκούρο πάνω σε φωτεινή εφαρμογή μέχρι να περάσει από πάνω
        του το ποντίκι. Ο πίνακας «διορθωνόταν» μόνος του απλώς επειδή τον
        σκροllάρει κανείς.

        Είναι φθηνό: το update() σημειώνει, δεν ζωγραφίζει.
        """
        for widget in self.findChildren(QWidget):
            widget.update()
        self.update()

    @contextmanager
    def _busy(self, text: str):
        """Πέπλο αναμονής γύρω από δουλειά που κρατά αισθητά.

        Δεν κάνει τη δουλειά πιο γρήγορη — λέει όμως ότι γίνεται, και μπλοκάρει
        τα κλικ ώστε ένα ανυπόμονο διπλό κλικ να μην την ξεκινήσει δεύτερη φορά.
        """
        self.busy.start(text)
        try:
            yield
        finally:
            self.busy.stop()

    def _restyle_page(self, name: str) -> None:
        """Ξαναχτίζει μια σελίδα μόνο αν την έχει ακουμπήσει αλλαγή θέματος."""
        if name not in self._stale:
            return
        self._stale.discard(name)
        if name == "clients":
            self.reload_clients()
            self._on_selection(animate=False)
        elif name == "documents":
            self.docs.restyle()

    # -------------------------------------------------------------- actions
    def _context_menu(self, point) -> None:
        row = self.table.rowAt(point.y())
        if row < 0:
            return
        vat_item = self.table.item(row, _COL_VAT)
        if vat_item is None:
            return
        vat = vat_item.text()
        selected = self._selected_vats(only_ready=False)
        if vat not in selected:
            selected = [vat]

        menu = QMenu(self)
        edit = QAction(icon("edit", CURRENT.muted), "Επεξεργασία…", self)
        edit.triggered.connect(lambda: self.on_edit_client(vat))
        edit.setEnabled(len(selected) == 1)
        menu.addAction(edit)

        docs = QAction(icon("pdf", CURRENT.muted), "Παραστατικά", self)
        docs.triggered.connect(self._open_documents)
        docs.setEnabled(len(selected) == 1)
        menu.addAction(docs)

        etim = QAction(icon("etimologio", CURRENT.muted), "Άνοιγμα στο e-Τιμολόγιο Pro", self)
        etim.setEnabled(len(selected) == 1)
        etim.triggered.connect(lambda: self.open_client_in_etimologio(selected[0]))
        menu.addAction(etim)

        menu.addSeparator()

        wipe = QAction(icon("wipe", CURRENT.warn), "Εκκαθάριση ληφθέντων", self)
        wipe.triggered.connect(lambda: self.on_wipe(selected))
        menu.addAction(wipe)

        label = ("Διαγραφή πελάτη" if len(selected) == 1
                 else f"Διαγραφή {len(selected)} πελατών")
        delete = QAction(icon("delete", CURRENT.bad), label, self)
        delete.triggered.connect(lambda: self.on_delete_clients(selected))
        menu.addAction(delete)

        # Μαζική διαγραφή όσων έχει τσεκάρει ο χρήστης — ο φυσικός τρόπος να
        # επιλέξει πολλούς. Εμφανίζεται μόνο όταν οι επιλεγμένοι είναι άλλοι
        # από τη γραμμή που δείχνει το δεξί κλικ, ώστε να μην διπλασιάζεται.
        checked = sorted(self._checked)
        if checked and set(checked) != set(selected):
            bulk = QAction(
                icon("delete", CURRENT.bad),
                f"Διαγραφή {len(checked)} επιλεγμένων πελατών", self,
            )
            bulk.triggered.connect(lambda: self.on_delete_clients(checked))
            menu.addAction(bulk)
        # Και οι ενέργειες ΤΟΥ ΚΕΛΙΟΥ: αντιγραφή της τιμής, φίλτρο με αυτή.
        cell_menu_actions(menu, self.table, point, self._client_col_filter)
        menu.exec(self.table.viewport().mapToGlobal(point))

    def on_edit_client(self, vat: str) -> None:
        client = repo.get_client(self.conn, vat, self.crypto)
        if client is None:
            return
        dialog = ClientDialog(self.conn, existing=client, parent=self)
        if not dialog.exec() or dialog.client is None:
            return
        create_backup(self.settings.db_path, reason="edit-client")
        repo.upsert_client(self.conn, dialog.client, self.crypto)
        repo.seed_suppliers_from_clients(self.conn)
        self.conn.commit()
        self.reload_clients()
        self._log(f"Ενημερώθηκε ο πελάτης {vat}")

    def _delete_selected(self) -> None:
        """Το πλήκτρο Delete σβήνει τους ΕΠΙΛΕΓΜΕΝΟΥΣ πελάτες — ο φυσικός
        τρόπος να επιλέξει κανείς πολλούς. Αν κανείς δεν είναι επιλεγμένος με
        checkbox, σβήνει τους φωτισμένους. Χωρίς καμία επιλογή δεν κάνει
        τίποτα, ώστε ένα κατά λάθος Delete να μη σβήσει «όλους»."""
        if self._current_page() != "clients":
            return
        # Μέσα σε πεδίο κειμένου το Delete ανήκει στο κείμενο, όχι στους
        # πελάτες: αλλιώς μια διόρθωση στην αναζήτηση θα ζητούσε διαγραφή.
        focused = QApplication.focusWidget()
        if isinstance(focused, (QLineEdit, QComboBox)):
            return
        targets = sorted(self._checked) or self._selected_vats(only_ready=False)
        self.on_delete_clients(targets)

    def on_delete_clients(self, vats: list[str]) -> None:
        if not vats:
            return
        docs = self.conn.execute(
            f"""SELECT COUNT(*) c FROM documents WHERE client_id IN
                (SELECT id FROM clients WHERE vat IN ({",".join("?" * len(vats))}))""",
            vats,
        ).fetchone()["c"]
        who = self._label_for(vats[0]) if len(vats) == 1 else f"{len(vats)} πελάτες"
        answer = QMessageBox.warning(
            self, "Διαγραφή πελατών",
            f"Διαγραφή: {who}\n\n"
            f"Θα σβηστούν και {docs} εγγραφές παραστατικών από τη βάση.\n"
            "Τα αρχεία PDF στον δίσκο ΔΕΝ διαγράφονται.\n\n"
            "Η ενέργεια δεν αναιρείται (υπάρχει όμως αντίγραφο ασφαλείας).",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self._refuse_running_delete(vats):
            return
        with self._busy("Διαγραφή…"):
            create_backup(self.settings.db_path, reason="delete-clients")
            count = repo.delete_clients(self.conn, vats)
            self.conn.commit()
            self._checked -= set(vats)
            self.reload_clients()
            self._set_panel_open(False, animate=False)
        self._log(f"Διαγράφηκαν {count} πελάτες")

    def _refuse_running_delete(self, vats) -> bool:
        """Πελάτης που κατεβαίνει ΤΩΡΑ δεν σβήνεται: η λήψη θα έγραφε σε πελάτη
        που δεν υπάρχει. Οι υπόλοιποι σβήνονται κανονικά."""
        busy = sorted(set(vats) & getattr(self, "_running_vats", set()))
        if not busy or self._thread is None:
            return False
        who = ", ".join(self._label_for(v) for v in busy[:3])
        if len(busy) > 3:
            who += f" και άλλοι {len(busy) - 3}"
        QMessageBox.information(
            self, "Εκτελείται λήψη",
            f"Κατεβαίνει τώρα: {who}.\n\n"
            "Περιμένετε να τελειώσει η λήψη (ή ακυρώστε την) και ξαναδοκιμάστε.",
        )
        return True

    def on_wipe(self, vats: list[str] | None = None) -> None:
        """Σβήνει τα ληφθέντα και, προαιρετικά, τους ίδιους τους πελάτες.

        Δύο επιλογές μέσα στο ίδιο παράθυρο: διαγραφή και των αρχείων από τον
        δίσκο, και **μαζική διαγραφή των πελατών** (όχι μόνο των παραστατικών
        τους). Χωρίς επιλογή πελατών αφορά όλους· με επιλεγμένους, μόνο αυτούς.
        """
        vats = vats or self._selected_vats(only_ready=False)
        # Οι πραγματικοί στόχοι για μαζική διαγραφή: οι επιλεγμένοι ή, χωρίς
        # επιλογή, όλοι οι πελάτες.
        targets = vats or [r["vat"] for r in repo.list_clients(self.conn)]
        if not targets:
            QMessageBox.information(self, "Εκκαθάριση", "Δεν υπάρχουν πελάτες.")
            return
        scope = (
            self._label_for(vats[0]) if len(vats) == 1
            else f"{len(vats)} πελάτες" if vats
            else "ΟΛΟΥΣ τους πελάτες"
        )
        docs = self.conn.execute(
            "SELECT COUNT(*) c FROM documents" if not vats else
            f"""SELECT COUNT(*) c FROM documents WHERE client_id IN
                (SELECT id FROM clients WHERE vat IN ({",".join("?" * len(vats))}))""",
            vats or [],
        ).fetchone()["c"]

        proceed, delete_files, delete_clients = self._ask_wipe(scope, docs, len(targets))
        if not proceed:
            return
        if self._refuse_running_delete(targets if delete_clients else (vats or targets)):
            return

        with self._busy("Εκκαθάριση…"):
            create_backup(self.settings.db_path, reason="wipe")
            removed_files = self._delete_files(vats) if delete_files else 0
            count = repo.wipe_documents(self.conn, vats or None)
            deleted_clients = 0
            if delete_clients:
                deleted_clients = repo.delete_clients(self.conn, targets)
                self._checked -= set(targets)
            self.conn.commit()
            self.reload_clients()
            # Και ο πίνακας Παραστατικών: αν ο χρήστης τον έβλεπε, έδειχνε ακόμη
            # τα μόλις-σβησμένα/μηδενισμένα παραστατικά μέχρι να πατήσει Ανανέωση.
            self.docs.reload()
            # Το reload καθαρίζει την επιλογή με μπλοκαρισμένα signals, οπότε το
            # _on_selection δεν τρέχει· χωρίς αυτό το panel θα έμενε ανοιχτό
            # δείχνοντας αριθμούς που μόλις σβήστηκαν.
            self._set_panel_open(False, animate=False)

        parts = [f"{count} εγγραφές"]
        if removed_files:
            parts.append(f"{removed_files} αρχεία")
        if deleted_clients:
            parts.append(f"{deleted_clients} πελάτες")
        summary = ", ".join(parts)
        self._log(f"Εκκαθάριση: {summary}")
        QMessageBox.information(
            self, "Η εκκαθάριση ολοκληρώθηκε", f"Σβήστηκαν: {summary}."
        )

    def _ask_wipe(self, scope: str, docs: int, n_targets: int) -> tuple[bool, bool, bool]:
        """Παράθυρο επιβεβαίωσης εκκαθάρισης με δύο επιλογές.

        Το QMessageBox δέχεται ένα μόνο checkbox, οπότε φτιάχνουμε δικό μας
        παράθυρο για να χωρέσουν και οι δύο (αρχεία + μαζική διαγραφή πελατών).
        Επιστρέφει (προχώρα, διαγραφή αρχείων, διαγραφή πελατών).
        """
        dialog = QDialog(self)
        dialog.setWindowTitle("Εκκαθάριση ληφθέντων")
        dialog.setMinimumWidth(440)
        root = QVBoxLayout(dialog)
        root.setSpacing(10)

        header = QHBoxLayout()
        mark = QLabel()
        mark.setPixmap(icon("wipe", CURRENT.warn, 26).pixmap(QSize(26, 26)))
        header.addWidget(mark)
        title = QLabel(f"Εκκαθάριση για: {scope}")
        title.setObjectName("h1")
        title.setWordWrap(True)
        header.addWidget(title, 1)
        root.addLayout(header)

        info = QLabel(
            f"Θα σβηστούν {docs} εγγραφές παραστατικών και θα μηδενιστεί το "
            "ιστορικό λήψης, ώστε η επόμενη λήψη να τα ξαναφέρει όλα.\n\n"
            "Από προεπιλογή οι πελάτες και τα κλειδιά τους παραμένουν."
        )
        info.setWordWrap(True)
        info.setObjectName("muted")
        root.addWidget(info)

        chk_files = QCheckBox("Διαγραφή και των αρχείων PDF/XML από τον δίσκο")
        chk_clients = QCheckBox(
            "Διαγραφή και των ίδιων των πελατών από τη βάση (μαζική διαγραφή)"
        )
        root.addWidget(chk_files)
        root.addWidget(chk_clients)

        warn = QLabel("")
        warn.setWordWrap(True)
        warn.setStyleSheet(f"color:{CURRENT.bad}; font-weight:600;")
        root.addWidget(warn)

        def _update_warn() -> None:
            if chk_clients.isChecked():
                warn.setText(
                    f"⚠ Θα διαγραφούν ΟΛΟΚΛΗΡΩΤΙΚΑ {n_targets} πελάτες μαζί με τα "
                    "κλειδιά τους. Η ενέργεια δεν αναιρείται (υπάρχει όμως "
                    "αντίγραφο ασφαλείας)."
                )
            else:
                warn.setText("")

        chk_clients.toggled.connect(_update_warn)

        buttons = QDialogButtonBox()
        buttons.addButton("Εκκαθάριση", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Άκυρο", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        root.addWidget(buttons)

        if not dialog.exec():
            return False, False, False
        return True, chk_files.isChecked(), chk_clients.isChecked()

    def _delete_files(self, vats: list[str]) -> int:
        """Διαγράφει τα αρχεία των πελατών από τον δίσκο.

        Μόνο μέσα στον φάκελο του κάθε πελάτη — ποτέ ολόκληρη τη ρίζα, ώστε ένα
        λάθος εδώ να μη σβήσει δεδομένα άλλων.
        """
        root = self.settings.storage_root
        targets = vats or [r["vat"] for r in repo.list_clients(self.conn)]
        removed = 0
        for vat in targets:
            folder = find_client_folder(root, vat, self._label_for(vat))
            if not folder.exists() or not folder.is_relative_to(root):
                continue
            for path in sorted(folder.rglob("*"), key=lambda p: len(p.parts), reverse=True):
                try:
                    if path.is_file():
                        path.unlink()
                        removed += 1
                    else:
                        path.rmdir()
                except OSError:
                    pass
        return removed

    def _drop_demo_if_present(self) -> None:
        """Τα δείγματα φεύγουν μόλις μπουν αληθινά δεδομένα.

        Χωρίς αυτό, όποιος παρέλειπε την ξενάγηση και έκανε κατευθείαν εισαγωγή
        θα κατέληγε με τους εικονικούς πελάτες ανακατεμένους με τους δικούς
        του — και θα προσπαθούσε να κατεβάσει παραστατικά για ΑΦΜ που δεν
        υπάρχουν.
        """
        if not demo.has_demo(self.conn):
            return
        removed = demo.clear(self.conn)
        self._log(f"Διαγράφηκαν τα δεδομένα επίδειξης ({removed} πελάτες)")

    def on_add_client(self) -> None:
        dialog = ClientDialog(self.conn, parent=self)
        if not dialog.exec():
            return
        if dialog.excel_path:
            self._import_excel(Path(dialog.excel_path))
            return
        if dialog.client is None:
            return
        create_backup(self.settings.db_path, reason="manual-client")
        self._drop_demo_if_present()
        repo.upsert_client(self.conn, dialog.client, self.crypto)
        repo.seed_suppliers_from_clients(self.conn)
        self.conn.commit()
        self._log(f"Προστέθηκε ο πελάτης {dialog.client.vat} {dialog.client.label}")
        self._show_page("clients")
        # Δεν φιλτράρουμε τη λίστα στον νέο πελάτη (θα έκρυβε όλους τους
        # άλλους): τον φέρνουμε στην κορυφή και τον φωτίζουμε, αφήνοντας τη
        # λίστα ολόκληρη. Καθαρίζουμε τυχόν αναζήτηση που θα τον έκρυβε.
        self._set_pinned(dialog.client.vat)
        self.search.clear()  # μπορεί να πυροδοτήσει reload — έχει ήδη οριστεί το pin
        self.reload_clients()

    def on_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Επιλέξτε αρχείο Excel", "", "Excel (*.xlsx)"
        )
        if path:
            self._import_excel(Path(path))

    def _import_excel(self, path: Path) -> None:
        dialog = ImportDialog(Path(path), self.conn, self)
        if dialog.preview is None or not dialog.exec():
            return
        with self._busy(f"Εισαγωγή {len(dialog.preview.rows)} πελατών…"):
            create_backup(self.settings.db_path, reason="import")
            self._drop_demo_if_present()
            for row in dialog.preview.rows:
                repo.upsert_client(self.conn, row.client, self.crypto)
            repo.seed_suppliers_from_clients(self.conn)
            self.conn.commit()
            self.reload_clients()
        self._log(
            f"Εισήχθησαν {len(dialog.preview.rows)} πελάτες από {Path(path).name} "
            f"({dialog.preview.ready} έτοιμοι, {dialog.preview.missing_key} χωρίς κλειδί)."
        )

    def _fill_gap(self, spec: str) -> None:
        start, _, end = spec.partition("|")
        self.sync_page.date_from.set_gr(to_gr(start))
        self.sync_page.date_to.set_gr(to_gr(end))
        vat = self._current_doc_client()
        if vat:
            self._checked = {vat}
            self.reload_clients()
        self._show_page("sync")
        self._log(f"Συμπλήρωση κενού {to_gr(start)} – {to_gr(end)}")
        self.on_sync()

    def on_sync(self, only: list[str] | None = None) -> None:
        if self._thread is not None:
            return
        # Οι επιλεγμένοι μπορεί να περιλαμβάνουν και πελάτες χωρίς κλειδί (είναι
        # επιλέξιμοι για διαγραφή)· η λήψη κρατά μόνο όσους έχουν κλειδί.
        ready = {r["vat"] for r in repo.list_clients(self.conn, only_ready=True)}
        if only is not None:
            # Ρητή λίστα (προγραμματισμένη λήψη): ΔΕΝ πειράζουμε τα τσεκαρισμένα
            # του χρήστη. Μια αυτόματη λήψη στις επτά το πρωί δεν επιτρέπεται να
            # αλλάξει την επιλογή που άφησε χθες ανοιχτή στην οθόνη.
            vats = [v for v in only if v in ready]
        else:
            vats = [v for v in sorted(self._checked) if v in ready]
            if not vats:
                vats = sorted(ready)
        if not vats:
            QMessageBox.information(
                self, "Κανένας πελάτης",
                "Δεν υπάρχουν πελάτες με κλειδί API.\n\n"
                "Προσθέστε πελάτη ή κάντε εισαγωγή από Excel.",
            )
            return

        directions = self.sync_page.directions()
        if not directions:
            QMessageBox.information(
                self, "Τίποτα να κατέβει",
                "Επιλέξτε αν θα κατέβουν έσοδα, έξοδα ή και τα δύο.",
            )
            self._show_page("sync")
            return

        create_backup(self.settings.db_path, reason="sync")
        self._sync_vats = list(vats)
        self._sync_problems = []
        self._run_kind = "sync"
        self._sync_pdf_range = (
            to_iso(self.sync_page.date_from.gr()), to_iso(self.sync_page.date_to.gr())
        )
        wide_from, wide_to = discovery_window(
            self.sync_page.date_from.gr(), self.sync_page.date_to.gr()
        )
        self._sync_window = (to_iso(wide_from), to_iso(wide_to))
        self._set_running(True, len(vats), vats)
        self._show_page("sync")
        self._log(
            f"── Έναρξη λήψης για {len(vats)} πελάτες "
            f"({', '.join(d.value for d in directions)}) "
            f"{self.sync_page.date_from.gr()} – {self.sync_page.date_to.gr()}"
        )

        self._thread = QThread(self)
        self._worker = SyncWorker(
            vats,
            self.sync_page.date_from.gr(),
            self.sync_page.date_to.gr(),
            self.sync_page.chk_full.isChecked(),
            directions,
            unclassified_expenses_only=self.sync_page.smart_expenses_only(),
        )
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.message.connect(self._log)
        self._worker.client_started.connect(self._on_client_started)
        self._worker.client_finished.connect(self._on_client_finished)
        self._worker.totals.connect(self._on_totals)
        self._worker.finished.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.busy.connect(self._on_busy)
        self._worker.problem.connect(self._on_client_problem)
        self._thread.start()

    # ------------------------------------------------- η ουρά που ξεχάστηκε
    def on_download_backlog(self) -> None:
        """Κατεβάζει ό,τι έμεινε «σε αναμονή», χωρίς να ξαναρωτήσει την ΑΑΔΕ.

        Η ουρά μάζευε σιωπηλά: μια ακύρωση στη μέση, ένα κλείσιμο, ή «έξυπνη
        λήψη» που αφήνει απ' έξω τα χαρακτηρισμένα. Τα παραστατικά φαίνονταν
        κανονικά στη λίστα — απλώς δεν είχαν ποτέ PDF, και κανείς δεν τα
        ξαναζητούσε.
        """
        if self._thread is not None or getattr(self, "_hl_thread", None) is not None:
            QMessageBox.information(
                self, "Εκτελείται ήδη",
                "Περιμένετε να ολοκληρωθεί η τρέχουσα εργασία.",
            )
            return

        # Φωτίζεται ΜΕ ΤΟ ΠΑΤΗΜΑ, όχι όταν ξεκινήσει η λήψη: ο χρήστης θέλει να
        # βλέπει πού βρίσκεται όσο διαβάζει τον διάλογο. Σβήνει σε κάθε έξοδο
        # που δεν καταλήγει σε λήψη.
        self.menu.set_action_busy("pending_pdf", True)
        rows = repo.pending_backlog(self.conn)
        total = sum(int(row["n"]) for row in rows)
        if not total:
            self.menu.set_action_busy("pending_pdf", False)
            QMessageBox.information(
                self, "Λήψη εκκρεμών",
                "Δεν εκκρεμεί κανένα PDF — όλα τα παραστατικά με σύνδεσμο "
                "παρόχου έχουν κατέβει.",
            )
            return

        # Όσοι είναι ήδη επιλεγμένοι (τικ ή φωτισμένη γραμμή) μπορούν να
        # κατέβουν ΜΟΝΟΙ ΤΟΥΣ: με 2.000 εκκρεμή σε 23 πελάτες, το «όλοι» είναι
        # ώρες — ενώ ο λογιστής συνήθως θέλει τον πελάτη που δουλεύει τώρα.
        picked = sorted(self._checked) or self._online_only_vats() or []
        picked_rows = [r for r in rows if str(r["vat"]) in set(picked)]
        chosen = self._ask_backlog(rows, total, picked_rows, picked)
        if chosen is None:
            self.menu.set_action_busy("pending_pdf", False)
            return
        rows = chosen
        vats = [str(row["vat"]) for row in rows]
        create_backup(self.settings.db_path, reason="backlog")
        self._run_kind = "backlog"
        self._sync_problems = []
        self._set_running(True, len(vats), vats)
        self._show_page("sync")
        self._log(
            f"── Λήψη {sum(int(r['n']) for r in rows)} εκκρεμών PDF "
            f"για {len(vats)} πελάτες"
        )
        self.menu.set_action_busy("pending_pdf", True)

        self._thread = QThread(self)
        self._worker = SyncWorker(vats, "", "", False, backlog_only=True)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.message.connect(self._log)
        self._worker.client_started.connect(self._on_client_started)
        self._worker.client_finished.connect(self._on_client_finished)
        self._worker.totals.connect(self._on_totals)
        self._worker.finished.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.busy.connect(self._on_busy)
        self._worker.problem.connect(self._on_client_problem)
        self._thread.start()

    def _ask_backlog(self, rows, total: int, picked_rows=None, picked_vats=None):
        """Η λίστα των πελατών με εκκρεμότητες, σε κανονικό πίνακα που κυλά.

        Επιστρέφει τις γραμμές που θα κατέβουν, ή ``None`` αν ο χρήστης ακύρωσε.

        Παλιά ήταν κείμενο μέσα σε `<pre>`: γραμματοσειρά μηχανής γραφής που δεν
        ταίριαζε πουθενά αλλού, κομμένη στους οκτώ πρώτους και με ένα «… και
        άλλοι 15 πελάτες» που δεν έλεγε ποιοι. Και ήταν «όλοι ή τίποτα».
        """
        picked_rows = list(picked_rows or [])
        picked_total = sum(int(r["n"]) for r in picked_rows)

        box = QDialog(self)
        box.setWindowTitle("Λήψη εκκρεμών")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        head = QLabel(
            f"<b>{total}</b> PDF εκκρεμούν σε <b>{len(rows)}</b> πελάτες.<br>"
            "Θα ζητηθούν μόνο από τους παρόχους — <b>καμία</b> νέα κλήση στην ΑΑΔΕ."
        )
        head.setWordWrap(True)
        layout.addWidget(head)

        # Το κουτάκι φαίνεται όποτε ΥΠΑΡΧΕΙ επιλογή — ακόμη κι όταν οι
        # επιλεγμένοι δεν έχουν εκκρεμή. Κρυμμένο, έμοιαζε σαν να μην υπάρχει
        # καθόλου η δυνατότητα, και ο χρήστης κατέβαζε όλη την ουρά.
        chosen_count = len(picked_vats if picked_vats is not None else picked_rows)
        only_picked = QCheckBox(
            f"Μόνο οι επιλεγμένοι πελάτες ({chosen_count}) — {picked_total} PDF"
            if picked_rows else
            f"Οι επιλεγμένοι πελάτες ({chosen_count}) δεν έχουν εκκρεμή PDF"
        )
        only_picked.setToolTip(
            "Κατεβάζει τα εκκρεμή μόνο για όσους έχεις επιλέξει (τικ ή "
            "φωτισμένη γραμμή) στους Πελάτες"
        )
        only_picked.setChecked(bool(picked_rows))
        only_picked.setEnabled(bool(picked_rows))
        only_picked.setVisible(bool(chosen_count))
        layout.addWidget(only_picked)

        table = QTableWidget(len(rows), 2)
        table.setObjectName("backlogTable")
        table.setHorizontalHeaderLabels(["Πελάτης", "PDF"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table.setAlternatingRowColors(True)
        for i, row in enumerate(rows):
            name = QTableWidgetItem(str(row["label"] or row["vat"]))
            name.setToolTip(f"ΑΦΜ {row['vat']}")
            count = QTableWidgetItem(str(row["n"]))
            count.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            table.setItem(i, 0, name)
            table.setItem(i, 1, count)
        table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        # Ύψος για ~8 γραμμές: από εκεί και πέρα κυλά, αντί να γίνει το παράθυρο
        # τρία μέτρα ή να κρυφτούν οι μισοί πελάτες.
        table.setMinimumHeight(240)
        layout.addWidget(table, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.Cancel
        )
        yes = buttons.button(QDialogButtonBox.StandardButton.Yes)
        yes.setText("Λήψη τώρα")
        yes.setObjectName("primary")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Άκυρο")
        buttons.accepted.connect(box.accept)
        buttons.rejected.connect(box.reject)
        layout.addWidget(buttons)

        def repaint_rows() -> None:
            """Ο πίνακας δείχνει ΤΙ θα κατέβει: τονίζει ή σβήνει τους υπόλοιπους."""
            wanted = {str(r["vat"]) for r in (picked_rows if only_picked.isChecked() else rows)}
            for i, row in enumerate(rows):
                dim = str(row["vat"]) not in wanted
                for col in (0, 1):
                    cell = table.item(i, col)
                    if cell is not None:
                        cell.setForeground(
                            QColor(CURRENT.line if dim else CURRENT.txt)
                        )

        only_picked.toggled.connect(lambda _on: repaint_rows())
        repaint_rows()

        box.resize(560, 440)
        if box.exec() != QDialog.DialogCode.Accepted:
            return None
        return picked_rows if only_picked.isChecked() else rows

    def on_cancel(self) -> None:
        if self._worker:
            self._worker.cancel()
            self.sync_page.btn_cancel.setEnabled(False)

    def on_open_folder(self) -> None:
        root = self.settings.storage_root
        root.mkdir(parents=True, exist_ok=True)
        _reveal(root)

    # -------------------------------------------------- λήψη «μόνο online»
    def on_download_viewer_only(self) -> None:
        """Κατεβάζει με headless browser όσα παραστατικά ο πάροχος δείχνει
        μόνο online (SPA προβολές που δεν δίνουν PDF στο downloadingInvoiceUrl).

        Η γραμμή του μενού φωτίζεται με το πάτημα και σβήνει σε κάθε έξοδο που
        δεν καταλήγει σε λήψη — ο χρήστης βλέπει πού βρίσκεται.
        """
        self.menu.set_action_busy("online_pdf", True)
        # Αυτο-επούλωση: αν έμεινε αναφορά σε παλιό thread που έχει ήδη τελειώσει
        # (π.χ. μετά από ακύρωση), την καθαρίζουμε ώστε η επανεκκίνηση να δουλέψει
        # αντί να κολλήσει σε ψεύτικο «εκτελείται ήδη».
        hl = getattr(self, "_hl_thread", None)
        if hl is not None and not hl.isRunning():
            self._teardown_headless()
            hl = None
        if self._thread is not None or hl is not None:
            QMessageBox.information(
                self, "Εκτελείται ήδη",
                "Περιμένετε να ολοκληρωθεί η τρέχουσα εργασία.",
            )
            # Αν τρέχει ΑΥΤΗ η λήψη, η γραμμή της μένει φωτισμένη — αλλιώς θα
            # έσβηνε ακριβώς τη στιγμή που ο χρήστης ρωτά «τι τρέχει;».
            if hl is None:
                self.menu.set_action_busy("online_pdf", False)
            return

        # Οι μόνο-online ενέργειες αφορούν τον επιλεγμένο (ενεργό) πελάτη.
        vats = self._online_only_vats()
        if vats:
            placeholders = ",".join("?" * len(vats))
            n = self.conn.execute(
                f"SELECT COUNT(*) c FROM documents d JOIN clients c ON c.id=d.client_id "
                f"WHERE d.status='viewer_only' AND d.downloading_invoice_url <> '' "
                f"AND c.vat IN ({placeholders})", vats
            ).fetchone()["c"]
        else:
            n = self.conn.execute(
                "SELECT COUNT(*) c FROM documents "
                "WHERE status='viewer_only' AND downloading_invoice_url <> ''"
            ).fetchone()["c"]
        if not n:
            QMessageBox.information(
                self, "Λήψη μόνο-online",
                "Δεν υπάρχουν παραστατικά «μόνο online» για τον επιλεγμένο πελάτη."
                if vats else
                "Δεν υπάρχουν παραστατικά «μόνο online» προς λήψη.\n\n"
                "Αυτά εμφανίζονται όταν ένας πάροχος δείχνει το παραστατικό μόνο "
                "στη σελίδα του, χωρίς αρχείο PDF.",
            )
            self.menu.set_action_busy("online_pdf", False)
            return

        # Δύο δρόμοι: (α) μέσω του browser του χρήστη — δουλεύει και για
        # παρόχους πίσω από έλεγχο ανθρώπου (Cloudflare), γιατί τον έλεγχο τον
        # περνά ο ίδιος· (β) αυτόματα με αόρατο browser — γρήγορο, αλλά μόνο για
        # παρόχους χωρίς τέτοιο έλεγχο.
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Λήψη μόνο-online")
        box.setText(
            f"<b>{n}</b> παραστατικά εμφανίζονται μόνο online στον πάροχο. "
            "Πώς θέλετε να τα κατεβάσετε;"
        )
        box.setInformativeText(
            "<b>Μέσω του browser σας</b> (προτείνεται): ανοίγουν στον browser "
            "σας, τα αποθηκεύετε ως PDF και η εφαρμογή τα αρχειοθετεί μόνη της. "
            "Δουλεύει και για παρόχους πίσω από έλεγχο «είστε άνθρωπος» "
            "(π.χ. Epsilon, Megasoft).<br><br>"
            "<b>Αυτόματα (αόρατα)</b>: μόνο με <b>αόρατο</b> browser (γρήγορα, "
            "παράλληλα) — δεν ανοίγει παράθυρο. Πιάνει όσα δεν έχουν έλεγχο "
            "«είστε άνθρωπος», και την Epsilon με Chrome εκτός οθόνης.<br><br>"
            "<b>Αυτόματα (ορατός browser)</b>: ανοίγει ένα <b>ορατό</b> παράθυρο "
            "και δοκιμάζει να αποθηκεύσει μόνο του. Την <b>πρώτη φορά</b> ίσως "
            "χρειαστεί να συνδεθείτε στον πάροχο ή να περάσετε τον έλεγχο «είστε "
            "άνθρωπος» μέσα στο παράθυρο — η σύνδεση θυμάται, ώστε οι επόμενες "
            "φορές να είναι αυτόματες. <b>Δεν παρακάμπτουμε κανέναν έλεγχο.</b>"
        )
        btn_browser = box.addButton("Μέσω του browser μου", QMessageBox.ButtonRole.AcceptRole)
        btn_auto = box.addButton("Αυτόματα (αόρατα)", QMessageBox.ButtonRole.ActionRole)
        btn_auto_headed = box.addButton(
            "Αυτόματα (ορατός browser)", QMessageBox.ButtonRole.ActionRole
        )
        box.addButton("Άκυρο", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_browser)
        box.exec()
        clicked = box.clickedButton()
        if clicked == btn_browser:
            self._open_online_only_browser(vats)
            return
        if clicked not in (btn_auto, btn_auto_headed):
            self.menu.set_action_busy("online_pdf", False)
            return

        from ..download import headless

        if not headless.available():
            QMessageBox.warning(
                self, "Χρειάζεται Microsoft Edge ή Google Chrome",
                "Για την αυτόματη λήψη των «μόνο online» παραστατικών χρειάζεται "
                "ένας browser (Edge ή Chrome) εγκατεστημένος στον υπολογιστή.\n\n"
                "Το Microsoft Edge υπάρχει προεγκατεστημένο σε κάθε Windows "
                "10/11· αν λείπει, εγκαταστήστε τον Edge ή τον Chrome — ή "
                "χρησιμοποιήστε την επιλογή «Μέσω του browser μου».",
            )
            self.menu.set_action_busy("online_pdf", False)
            return

        self._start_headless_worker(vats, n, headed=clicked == btn_auto_headed)

    def _browser_profile_dir(self) -> str:
        """Μόνιμος, ΤΟΠΙΚΟΣ φάκελος προφίλ για τον ορατό browser της λήψης.

        Ξεχωριστός από το πραγματικό προφίλ του Chrome/Edge του χρήστη — εδώ
        απλώς θυμόμαστε τη δική μας συνεδρία στον πάροχο. Τοπικός (LOCALAPPDATA)
        και όχι στον φάκελο δεδομένων, που μπορεί να είναι δικτυακός.
        """
        base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
        return str(Path(base) / "TimologioDownloader" / "browser_profile")

    def _start_headless_worker(
        self, vats: list[str] | None, n: int, *, headed: bool
    ) -> None:
        create_backup(self.settings.db_path, reason="headless")
        self._hl_counts = (0, n)
        self._hl_step = "Προετοιμασία…"
        self._hl_started = time.monotonic()
        self._hl_dialog = QProgressDialog(
            self._headless_label(), "Ακύρωση", 0, n, self
        )
        self._hl_dialog.setMinimumWidth(520)
        # Το ρολόι προχωρά κάθε δευτερόλεπτο, και όσο ξεκινά ο browser: φαίνεται
        # ότι η δουλειά τρέχει, όχι ότι κόλλησε.
        tick = QTimer(self._hl_dialog)
        tick.setInterval(1000)
        tick.timeout.connect(
            lambda: self._hl_dialog is not None
            and self._hl_dialog.setLabelText(self._headless_label())
        )
        tick.start()
        self._hl_dialog.setWindowTitle("Λήψη μόνο-online")
        self._hl_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self._hl_dialog.setMinimumDuration(0)
        self._hl_dialog.setAutoClose(False)
        self._hl_dialog.setValue(0)

        self.menu.set_action_busy("online_pdf", True)
        self._hl_thread = QThread(self)
        if headed:
            # Ορατό πέρασμα με μόνιμο προφίλ: ο χρήστης περνά ο ίδιος τυχόν έλεγχο
            # «είστε άνθρωπος» στο ορατό παράθυρο· μετά η σελίδα αποθηκεύεται
            # αυτόματα (print-to-PDF) και η συνεδρία θυμάται για τις επόμενες.
            self._hl_worker = HeadlessWorker(
                vats, headed_fallback=True,
                headed_profile=self._browser_profile_dir(),
                headed_patient=True, headed_timeout=60.0,
            )
        else:
            # Αυτόματα = μόνο αόρατος browser. Τα Cloudflare-gated μένουν «μόνο online».
            self._hl_worker = HeadlessWorker(vats, headed_fallback=False)
        self._hl_worker.moveToThread(self._hl_thread)
        self._hl_thread.started.connect(self._hl_worker.run)
        self._hl_worker.message.connect(self._on_headless_message)
        self._hl_worker.progress.connect(self._on_headless_progress)
        self._hl_worker.finished.connect(self._on_headless_finished)
        self._hl_worker.failed.connect(self._on_headless_failed)
        self._hl_dialog.canceled.connect(self._on_headless_cancel)
        self._hl_thread.start()

    def _on_headless_progress(self, done: int, total: int) -> None:
        """Ποσοστό στην μπάρα του popup της αυτόματης μόνο-online λήψης."""
        dialog = getattr(self, "_hl_dialog", None)
        if dialog is None:
            return
        dialog.setMaximum(total)
        dialog.setValue(done)
        self._hl_counts = (done, total)
        dialog.setLabelText(self._headless_label())

    def _headless_label(self) -> str:
        """Μετρητής ΚΑΙ τι γίνεται τώρα (φάση, παραστατικό, χρόνος): μόνο το
        «Άνοιγμα browser…» έμενε για λεπτά χωρίς να λέει τίποτα."""
        done, total = getattr(self, "_hl_counts", (0, 0))
        pct = int(done * 100 / total) if total else 0
        secs = int(time.monotonic() - getattr(self, "_hl_started", time.monotonic()))
        return (
            f"Λήψη μόνο-online…  {done} / {total}  ({pct}%) · {secs // 60}:{secs % 60:02d}"
            f"\n\n{getattr(self, '_hl_step', '')}"
        )

    def _on_headless_cancel(self) -> None:
        """Ακύρωση της μόνο-online λήψης — γίνεται αισθητή σε <1s."""
        if getattr(self, "_hl_worker", None) is not None:
            self._hl_worker.cancel()
        if getattr(self, "_hl_dialog", None) is not None:
            self._hl_dialog.setLabelText("Ακύρωση… κλείσιμο browser.")

    def _online_only_vats(self) -> list[str] | None:
        """Οι μόνο-online ενέργειες αφορούν τον επιλεγμένο (ενεργό) πελάτη.

        Επιστρέφει τα ΑΦΜ των επιλεγμένων· αν δεν υπάρχει επιλογή, τον ενεργό
        (καρφιτσωμένο). ``None`` σημαίνει «όλοι» (καμία επιλογή/ενεργός).
        """
        vats = self._selected_vats(only_ready=False)
        if not vats and self._pinned_vat:
            vats = [self._pinned_vat]
        return vats or None

    def _open_online_only_browser(self, vats: list[str] | None = None) -> None:
        """Καθοδηγούμενη λήψη μέσω του browser του χρήστη + αυτόματη αρχειοθέτηση.

        Ο χρήστης περνά ο ίδιος τυχόν έλεγχο «είστε άνθρωπος» στον πάροχο· εμείς
        απλώς αρχειοθετούμε το PDF που κατεβάζει. Καμία παράκαμψη ελέγχου.
        """
        from ..gui.online_only import OnlineOnlyDialog

        rows = repo.viewer_only_documents(self.conn, vats)
        if not rows:
            self.menu.set_action_busy("online_pdf", False)
            return
        dialog = OnlineOnlyDialog(self.conn, self.settings, rows, self)
        dialog.exec()
        # Η καθοδηγούμενη λήψη τελείωσε μαζί με το παράθυρο.
        self.menu.set_action_busy("online_pdf", False)
        if dialog.changed:
            self.reload_clients()
            self._on_selection()
            if dialog.filed_count:
                self._log(
                    f"Αρχειοθετήθηκαν {dialog.filed_count} μόνο-online "
                    "παραστατικά μέσω του browser"
                )

    def _on_headless_message(self, text: str) -> None:
        # Η μπάρα/ποσοστό έρχονται από το _on_headless_progress· το μήνυμα
        # μπαίνει στη δεύτερη γραμμή της ίδιας ετικέτας («τι γίνεται τώρα»).
        self._log(text)
        self._hl_step = text.strip().lstrip("…✓✗⧉▶ ").strip() or self._hl_step
        dialog = getattr(self, "_hl_dialog", None)
        if dialog is not None:
            dialog.setLabelText(self._headless_label())

    def _teardown_headless(self) -> None:
        self.menu.set_action_busy("online_pdf", False)
        if getattr(self, "_hl_thread", None) is not None:
            self._hl_thread.quit()
            self._hl_thread.wait(5000)
        self._hl_thread = None
        self._hl_worker = None
        if getattr(self, "_hl_dialog", None) is not None:
            self._hl_dialog.close()
            self._hl_dialog.deleteLater()    # μαζί και το ρολόι του
            self._hl_dialog = None

    def _on_headless_finished(self, saved: int, skipped: int, failed: int) -> None:
        self._teardown_headless()
        self.reload_clients()
        self._on_selection()
        self.docs.reload()  # να φανούν αμέσως τα «κατέβηκε» στα Παραστατικά
        lines = [f"<b>{saved}</b> κατέβηκαν ως PDF"]
        if skipped:
            lines.append(
                f"{skipped} παρέμειναν μόνο online (ο πάροχος δεν τα "
                "στοιχειοθετεί σε headless browser)"
            )
        if failed:
            lines.append(
                f'<span style="color:{CURRENT.bad};">{failed} με σφάλμα</span>'
            )
        body = f"{saved} κατέβηκαν ως PDF"
        if skipped:
            body += f" · {skipped} μόνο online"
        self._notify_done("Η λήψη μόνο-online ολοκληρώθηκε", body)
        QMessageBox.information(
            self, "Η λήψη μόνο-online ολοκληρώθηκε",
            "Ολοκληρώθηκε.<br><br>" + "<br>".join(lines),
        )

    def _on_headless_failed(self, detail: str) -> None:
        self._teardown_headless()
        QMessageBox.warning(
            self, "Η λήψη μόνο-online δεν ολοκληρώθηκε",
            f"{detail.splitlines()[0]}",
        )

    def on_open_log(self) -> None:
        if not self.log_path.exists():
            QMessageBox.information(
                self, "Αρχείο καταγραφής", "Δεν έχει γραφτεί ακόμη τίποτα."
            )
            return
        _reveal(self.log_path)

    def on_manual(self) -> None:
        """Ανοίγει το εγχειρίδιο· αν λείπει από το bundle, το φτιάχνει τώρα."""
        try:
            path = ensure_manual(self.settings.data_dir)
        except Exception as exc:  # noqa: BLE001
            log.exception("Το εγχειρίδιο δεν δημιουργήθηκε")
            QMessageBox.warning(
                self, "Εγχειρίδιο",
                f"Το εγχειρίδιο δεν μπόρεσε να ανοίξει.\n\n{exc}",
            )
            return
        _reveal(path)

    # ------------------------------------------------------------- ξενάγηση
    def _tour_steps(self) -> list[Step]:
        return [
            Step(
                "Καλώς ήρθατε",
                "Η εφαρμογή κατεβάζει τα παραστατικά των πελατών σας από το "
                "myDATA και τα αποθηκεύει ως PDF στον υπολογιστή σας.\n\n"
                "Η ροή είναι τρία βήματα: Πελάτες → Λήψη → Παραστατικά.",
                lambda: self.menu,
            ),
            Step(
                "1. Νέος πελάτης",
                "Ξεκινήστε εδώ. Γράψτε μόνο το ΑΦΜ: μόλις συμπληρωθεί το 9ο "
                "ψηφίο, η επωνυμία έρχεται μόνη της — δεν χρειάζεται να πατήσετε "
                "τίποτα. Αν το ΑΦΜ το ξέρουμε ήδη, μπαίνει ακαριαία· αλλιώς "
                "ρωτιέται το VIES.\n\n"
                "Μετά συμπληρώστε το myDATA REST API key και πατήστε «Δοκιμή»: "
                "ρωτάμε την ΑΑΔΕ επιτόπου (σύνολα εξόδων του τρέχοντος μήνα) και "
                "σας λέμε αμέσως αν τα διαπιστευτήρια περνούν. Χρήσιμο γιατί το "
                "«Api myData» και το «Subscription key e-timologio» μοιάζουν ίδια "
                "(32 χαρακτήρες) — και το λάθος φαινόταν ώρες αργότερα, μέσα σε "
                "μια μαζική λήψη.\n\n"
                "Στο ίδιο παράθυρο υπάρχει και η μαζική εισαγωγή από Excel.",
                lambda: self.menu.button("add_client"),
            ),
            Step(
                "2. Οι πελάτες σας",
                "Τσεκάρετε στο πρώτο κουτάκι όσους πελάτες θέλετε — αυτή είναι "
                "η επιλογή σας και για τη λήψη και για μαζικές ενέργειες.\n\n"
                "Για να σβήσετε πολλούς μαζί: τσεκάρετέ τους και πατήστε "
                "Delete, ή δεξί κλικ → «Διαγραφή N επιλεγμένων πελατών».\n\n"
                "Διπλό κλικ σε πελάτη τον επιλέγει· δεύτερο διπλό κλικ στον "
                "ίδιο τον αφήνει εντελώς — φεύγει και το τικ και ο «ενεργός "
                "πελάτης» πάνω δεξιά. Το ίδιο κάνει το «Αποεπιλογή όλων».\n\n"
                "Με δεξί κλικ: επεξεργασία, εκκαθάριση ή διαγραφή — και οι "
                "ενέργειες του κελιού (αντιγραφή τιμής ή γραμμής, φίλτρο με "
                "αυτή την τιμή).",
                lambda: self.table,
                lambda: self._show_page("clients"),
            ),
            Step(
                "Η χρήση",
                "Πάνω αριστερά φαίνεται η χρήση (φορολογικό έτος) στην οποία "
                "δουλεύετε. Όλο το πρόγραμμα μετρά μέσα σε αυτήν: πελάτες, "
                "λεπτομέρειες του πελάτη, παραστατικά, εξαγωγές και λήψη.\n\n"
                "Αλλάζει μόνη της με την αλλαγή του χρόνου. Για να δουλέψετε σε "
                "προηγούμενη χρήση, διαλέξτε τη από τη λίστα.",
                lambda: self.fiscal_combo,
                lambda: self._show_page("clients"),
            ),
            Step(
                "3. Φτιάξτε τους πίνακες όπως θέλετε",
                "Σε κάθε πίνακα της εφαρμογής:\n\n"
                "• Σύρετε το όριο μιας επικεφαλίδας για να αλλάξετε πλάτος.\n"
                "• Σύρετε την ίδια την επικεφαλίδα για να αλλάξετε σειρά.\n"
                "• Κλικ στην επικεφαλίδα ταξινομεί.\n"
                "• Περνώντας πάνω από μια επικεφαλίδα (ΑΦΜ, επωνυμία, "
                "κατάσταση…) εμφανίζεται ένα χωνί: πατήστε το για γρήγορο "
                "φίλτρο με λίστα τιμών — όπως στο Excel.\n"
                "• Δεξί κλικ σε κελί: αντιγραφή της τιμής ή ολόκληρης της "
                "γραμμής (επικολλάται σε Excel) και «Φίλτρο: στήλη = τιμή».\n\n"
                "Στα πεδία ημερομηνίας γράφετε ελεύθερα: 12102026, 12/10/26, "
                "1/2/26 ή 12/10 — οι κάθετοι μπαίνουν μόνες τους.\n\n"
                "Ό,τι ρυθμίσετε αποθηκεύεται και σας περιμένει την επόμενη φορά. "
                "Η στήλη της επωνυμίας γεμίζει μόνη της τον χώρο που περισσεύει, "
                "μέχρι να της δώσετε εσείς πλάτος.",
                lambda: self.table.horizontalHeader(),
                lambda: self._show_page("clients"),
            ),
            Step(
                "4. Η ανάλυση",
                "Για τον επιλεγμένο πελάτη βλέπετε έσοδα, έξοδα, τι κατέβηκε "
                "και τι έμεινε αχαρακτήριστο — για την επιλεγμένη χρήση, μαζί "
                "με τις παρακρατήσεις/κρατήσεις και τα κενά της χρήσης που δεν "
                "έχουν ζητηθεί ακόμη («Λήψη κενού»).\n\n"
                "Κάθε πλακίδιο είναι κουμπί: πατήστε το και ο πίνακας "
                "παραστατικών ανοίγει φιλτραρισμένος σε αυτό ακριβώς.\n\n"
                "Το panel είναι δικό σας: το κουμπί «Λεπτομέρειες» πάνω από τον "
                "πίνακα το ανοιγοκλείνει, και σέρνοντας το χώρισμα του δίνετε "
                "όποιο πλάτος θέλετε. Και τα δύο τα θυμάται η εφαρμογή.",
                lambda: self.analysis,
                self._tour_show_analysis,
            ),
            Step(
                "5. Η λήψη",
                "Διαλέξτε περίοδο, αν θέλετε έσοδα, έξοδα ή και τα δύο, και "
                "ποιοι πελάτες θα κατέβουν. Ο ενεργός πελάτης έρχεται εδώ "
                "αυτόματα επιλεγμένος και τσεκαρισμένος.\n\n"
                "Η περίοδος ορίζει ποια PDF κατεβαίνουν. Τα στοιχεία (ποσά, "
                "χαρακτηρισμός, παρακρατήσεις) έρχονται πάντα για ΟΛΗ τη χρήση "
                "ως σήμερα, ώστε τα σύνολα να είναι σωστά. Αν κάποιος πελάτης "
                "έχει αχαρακτήριστα με παρακρατούμενο φόρο, η σύνοψη στο τέλος "
                "το λέει με σύνδεσμο «Εμφάνιση».\n\n"
                "Οι αποδείξεις λιανικής που εξέδωσε ο ίδιος ο πελάτης μένουν σε "
                "αναμονή· στο τέλος η εφαρμογή ρωτά αν θέλετε να κατέβουν.\n\n"
                "Η εφαρμογή ζητά μόνο ό,τι είναι νεότερο από την προηγούμενη "
                "φορά, οπότε η δεύτερη λήψη είναι σχεδόν ακαριαία.\n\n"
                "Βιάζεστε; Με την «Έξυπνη λήψη» κατεβαίνουν PDF μόνο για τα "
                "αχαρακτήριστα έξοδα του διαστήματος — ό,τι χρειάζεστε για να "
                "χαρακτηρίσετε — και η λήψη τελειώνει πολύ πιο γρήγορα.\n\n"
                "Για παραστατικά που ο πάροχος δείχνει «μόνο online», το «Λήψη "
                "μόνο-online» δίνει δύο τρόπους: «Αυτόματα» (αόρατα, χωρίς να "
                "ανοίγει παράθυρο, με μπάρα προόδου και ποσοστό) και «Μέσω του "
                "browser σας» (οδηγός για όσα ζητούν έλεγχο «είστε άνθρωπος»).",
                lambda: self.sync_page,
                self._go_sync,
            ),
            Step(
                "6. Τα παραστατικά",
                "Ο πίνακας ανοίγει στα αχαρακτήριστα — αυτά που θέλουν δουλειά "
                "από εσάς. Η μπλε ταινία σας το θυμίζει· «Καθαρισμός» για όλα.\n\n"
                "Τα φίλτρα συνδυάζονται: π.χ. έξοδα ΚΑΙ ελήφθησαν PDF.\n\n"
                "Η στήλη «Παρακρ./Κρατ.» δείχνει παρακρατούμενους φόρους και "
                "κρατήσεις (ανάλυση στο tooltip)· στον «Χαρακτηρισμό» υπάρχει "
                "και το φίλτρο «Αχαρακτ. με παρακράτηση».\n\n"
                "Τσεκάρετε παραστατικά (η επιλογή μετράει ακόμη κι αν ένα φίλτρο "
                "τα κρύβει) και: «Εξαγωγή σε ZIP» για να τα πακετάρετε, ή "
                "«Μαζική εκτύπωση» που ανοίγει προεπισκόπηση και τυπώνει από εκεί.\n\n"
                "Όσα ο πάροχος δείχνει «μόνο online» δεν έχουν PDF: με το εικονίδιο "
                "συνδέσμου ανοίγει οδηγός που τα κατεβάζει μέσω του browser σας και "
                "τα αρχειοθετεί μόνος του.\n\n"
                "Η στήλη «Τύπος» δείχνει τον κωδικό myDATA μαζί με την ονομασία "
                "του («2.1 Τιμολόγιο Παροχής Υπηρεσιών»), και η αναζήτηση τον "
                "βρίσκει και με τις δύο μορφές: «2.1» ή «υπηρεσι».\n\n"
                "Η «Ανανέωση» ελέγχει τον ΦΑΚΕΛΟ του πελάτη, όχι μόνο τη βάση: "
                "ό,τι έχει ήδη κατέβει αλλά δείχνει «σε αναμονή» διορθώνεται "
                "επιτόπου.\n\n"
                "Συμβουλές: διπλό κλικ σε γραμμή «σε αναμονή» την κατεβάζει "
                "επιτόπου· και κάθε στήλη έχει γρήγορο φίλτρο (το χωνί στην "
                "επικεφαλίδα) για να δείτε π.χ. μόνο έναν προμηθευτή ή μία ημερομηνία.",
                lambda: self.menu.button("documents"),
            ),
            Step(
                "6β. Ό,τι δεν κατέβηκε με τη μία",
                "Δύο ενέργειες στο μενού ΔΕΔΟΜΕΝΑ, για ό,τι μένει πίσω:\n\n"
                "• «Λήψη εκκρεμών»: παραστατικά που βρέθηκαν αλλά δεν πρόλαβαν "
                "να κατέβουν (ακύρωση στη μέση, κλείσιμο, ή «Έξυπνη λήψη» που "
                "αφήνει απ' έξω τα χαρακτηρισμένα). Ζητά τα αρχεία μόνο από τους "
                "παρόχους — καμία νέα κλήση στην ΑΑΔΕ — για όλους ή μόνο για "
                "τους επιλεγμένους πελάτες.\n\n"
                "• «Λήψη μόνο-online»: για παρόχους που δείχνουν το παραστατικό "
                "σε σελίδα αντί για αρχείο PDF. Όσο τρέχει μία από τις δύο, η "
                "γραμμή της στο μενού μένει φωτισμένη.",
                lambda: self.menu.button("pending_pdf"),
            ),
            Step(
                "7. Πίνακας ελέγχου",
                "ΣΥΣΤΗΜΑ → «Πίνακας ελέγχου»: δείχνει τον ρόλο του υπολογιστή, "
                "τον φάκελο δεδομένων, το μέγεθος της βάσης και ποιος κατεβάζει "
                "τώρα.\n\n"
                "Ο πίνακας «Συνδέσεις» δείχνει κάθε υπολογιστή που μοιράζεται την "
                "ίδια βάση (πράσινο = ενεργός τώρα). Το «Έλεγχος σύνδεσης» "
                "επιβεβαιώνει φάκελο, δικαιώματα και βάση, και λέει τι φταίει.\n\n"
                "Το «Δοκιμή browser» ανοίγει αόρατα τον Edge/Chrome και ελέγχει "
                "ότι η αυτόματη λήψη «μόνο online» θα δουλέψει στο μηχάνημά σας.\n\n"
                "Εδώ είναι και οι δύο διακόπτες της εκκίνησης: «Εκκίνηση στο "
                "tray» και «Αυτόματη εκκίνηση με τα Windows» — ο πρώτος ανάβει "
                "και τον δεύτερο, γιατί χωρίς αυτόν δεν ξεκινά τίποτα μόνο του.",
                lambda: self.menu.button("control"),
                lambda: self._show_page("control"),
            ),
            Step(
                "8. Αυτόματη λήψη σε ώρα που δεν ενοχλεί",
                "«Χρονοπρογραμματισμός» στο μενού: ορίστε ώρα και ημέρες, και η "
                "λήψη ξεκινά μόνη της.\n\n"
                "«Όλοι με κλειδί API», ή «μόνο οι επιλεγμένοι» — και τότε "
                "τσεκάρετε ΠΟΙΟΥΣ, εδώ, σε λίστα με αναζήτηση. Η επιλογή ανήκει "
                "στο πρόγραμμα: δεν αλλάζει από τα κουτάκια της οθόνης «Λήψη». "
                "Πελάτης χωρίς κλειδί δεν εμφανίζεται καν.\n\n"
                "Η λήψη τρέχει ΜΕΣΑ στην εφαρμογή: το πρόγραμμα ισχύει όσο αυτή "
                "είναι ανοιχτή — γι' αυτό υπάρχει η «Εκκίνηση στο tray» στον "
                "Πίνακα ελέγχου. Ραντεβού που χάθηκε με τον υπολογιστή κλειστό "
                "εκτελείται μόλις ανοίξει, την ίδια μέρα. Το «Λήψη τώρα» το "
                "δοκιμάζει αμέσως.",
                lambda: self.schedule_page.chk_enabled,
                lambda: self._open_schedule(),
            ),
            Step(
                "Ασφάλεια και βοήθεια",
                "Πριν από κάθε επικίνδυνη ενέργεια κρατιέται αντίγραφο της "
                "βάσης, οπότε η «Επαναφορά» σας γυρίζει πίσω.\n\n"
                "Η «Εκκαθάριση» μηδενίζει το ιστορικό λήψης ώστε η επόμενη λήψη "
                "να τα ξαναφέρει όλα· μέσα στο ίδιο παράθυρο μπορείτε προαιρετικά "
                "να διαγράψετε και τα αρχεία PDF/XML από τον δίσκο, αλλά και τους "
                "ίδιους τους πελάτες (μαζική διαγραφή). Χωρίς επιλογή αφορά όλους· "
                "με επιλεγμένους, μόνο αυτούς.\n\n"
                "Το «Εγχειρίδιο PDF» τα εξηγεί όλα αναλυτικά. Καλή δουλειά!",
                lambda: self.menu,
            ),
        ]

    def _tour_show_analysis(self) -> None:
        """Ανοίγει το panel για να έχει τι να δείξει η ξενάγηση.

        Το panel είναι πλέον κλειστό όσο δεν υπάρχει επιλεγμένος πελάτης, οπότε
        το βήμα θα φώτιζε το τίποτα. Διαλέγουμε τον πρώτο πελάτη και ανοίγουμε
        ακαριαία: μια κίνηση 200ms θα τελείωνε αφού η ξενάγηση είχε ήδη μετρήσει
        πού να ζωγραφίσει το πλαίσιο.
        """
        self._show_page("clients")
        if not self._selected_vats(only_ready=False) and self.table.rowCount():
            self.table.selectRow(0)
        if self._panel_anim is not None:
            self._panel_anim.stop()
            self._panel_anim = None
        if self.table.rowCount():
            self._panel_open = True
            # Η ξενάγηση δείχνει το panel ακόμη κι αν ο χρήστης το έχει κλειστό —
            # αλλιώς το βήμα θα μιλούσε για κάτι αόρατο. Ο διακόπτης ακολουθεί,
            # ώστε να μη λέει «κλειστό» ενώ είναι ανοιχτό.
            self._panel_wanted = True
            self.btn_panel.blockSignals(True)
            self.btn_panel.setChecked(True)
            self.btn_panel.blockSignals(False)
            self.analysis.setVisible(True)
            self._panel_settled(True)

    def start_tour(self) -> None:
        self._tour_pending = False
        # Η ξενάγηση δείχνει widget της Λήψης Παραστατικών. Από την οθόνη
        # επιλογής εφαρμογής (όπου το μενού είναι κρυμμένο) θα φώτιζε αέρα, οπότε
        # μπαίνουμε πρώτα στην εφαρμογή που περιγράφει.
        if self._current_page() == "launcher":
            self._leave_etimologio()
        if self._tour is not None:
            self._tour.deleteLater()
        self._tour = Tour(self, self._tour_steps())
        self._tour.finished.connect(self._on_tour_finished)
        self._tour.start()
        self._tour.setFocus()

    def _on_tour_finished(self, completed: bool) -> None:
        """Τέλος ξενάγησης — και τέλος των δεδομένων επίδειξης.

        Σβήνουμε μόνο αν ο χρήστης έφτασε ως το τέλος: όποιος πατήσει
        «Παράλειψη» δεν έχει δει ακόμη τι κάνει η εφαρμογή, οπότε θα ήταν άδικο
        να μείνει με άδεια οθόνη — τα δείγματα φεύγουν την επόμενη φορά.
        """
        repo.set_meta(self.conn, "tour_seen", "1")
        repo.set_meta(self.conn, "tour_version", str(TOUR_VERSION))
        if not completed or not demo.has_demo(self.conn):
            return
        removed = demo.clear(self.conn)
        # Οι εικονικοί πελάτες μόλις έφυγαν: καθάρισε κάθε επιλογή και τον ενεργό
        # πελάτη, ώστε να μη μείνει «ενεργός»/τσεκαρισμένος ένας που δεν υπάρχει
        # πια (αλλιώς η ανάλυση/η λήψη κρατούσαν ένα φάντασμα δείγματος).
        self._checked.clear()
        self._pinned_vat = None
        self.table.clearSelection()
        self.reload_clients()
        self._sync_checked()
        self._set_panel_open(False, animate=False)
        self._log(f"Διαγράφηκαν τα δεδομένα επίδειξης ({removed} πελάτες)")
        QMessageBox.information(
            self, "Τέλος ξενάγησης",
            "Οι πελάτες που είδατε ήταν <b>εικονικά δεδομένα επίδειξης</b> "
            "και μόλις διαγράφηκαν.<br><br>"
            "Για να δουλέψει η εφαρμογή, προσθέστε τώρα τους <b>δικούς σας</b> "
            "πελάτες:<br>"
            "• <b>Νέος πελάτης</b> για έναν-έναν, ή<br>"
            "• <b>Εισαγωγή από Excel…</b> για μαζική εισαγωγή από τα αρχεία "
            "«Κωδικοί Υπόχρεων» / «Κωδικοί Υπηρεσιών μέσω Internet» της ΑΑΔΕ."
            "<br><br>Η ξενάγηση είναι πάντα διαθέσιμη από το μενού.",
        )
        # Τα δικά του δεδομένα είναι πραγματικά διαπιστευτήρια πελατών: η στιγμή
        # να προταθεί προστασία είναι εδώ, πριν μπει το πρώτο ΑΦΜ, όχι αφού
        # γεμίσει η βάση.
        unlock.offer(self.settings.enckey_path, self)
        self.on_add_client()

    def _maybe_first_run_tour(self) -> None:
        """Μία φορά, στην πρώτη εκκίνηση σε αυτόν τον φάκελο δεδομένων.

        Η κατάσταση ζει στη βάση (meta) και όχι στο μητρώο: το μητρώο επιβίωνε
        των εγκαταστάσεων, οπότε μια ολοκαίνουρια εγκατάσταση πάνω σε παλιό
        προφίλ ΔΕΝ έδειχνε ποτέ την ξενάγηση — ακριβώς το πρόβλημα που
        αναφέρθηκε. Η βάση ταξιδεύει με τον φάκελο, άρα «καινούριος φάκελος»
        σημαίνει «δείξε ξενάγηση».
        """
        seen = repo.get_meta(self.conn, "tour_seen") == "1"
        seen_version = int(repo.get_meta(self.conn, "tour_version") or 0)
        # Ήδη ιδωμένη ΚΑΙ ενημερωμένη έκδοση ξενάγησης -> τίποτα. Αν όμως προστέθηκε
        # νέο περιεχόμενο (TOUR_VERSION μεγαλύτερο), την ξαναδείχνουμε μία φορά —
        # πάνω στα δεδομένα του χρήστη (demo.should_seed είναι ήδη False όταν
        # υπάρχουν πραγματικοί πελάτες, οπότε δεν μπαίνουν εικονικά).
        if seen and seen_version >= TOUR_VERSION:
            return
        # Μετάβαση από την παλιά αποθήκευση στο μητρώο: όποιος έχει ήδη δει την
        # ξενάγηση δεν την ξαναβλέπει — εκτός αν άλλαξε το περιεχόμενο.
        if not seen and self._prefs.value("tour_seen", False, type=bool):
            repo.set_meta(self.conn, "tour_seen", "1")
            repo.set_meta(self.conn, "tour_version", str(TOUR_VERSION))
            return
        # Νέα εγκατάσταση με «εκκίνηση στο tray»: στην πρώτη εκκίνηση το παράθυρο
        # κρύβεται (_setup_tray) πριν προλάβει να τρέξει αυτό. Ξεκινώντας την
        # ξενάγηση πάνω σε κρυμμένο παράθυρο, η επικάλυψη ζωγραφιζόταν σε αόρατο
        # γονέα και «καιγόταν» άδεια. Δεν τη σημειώνουμε ως ιδωμένη· μένει
        # εκκρεμής και ξεκινά την πρώτη φορά που ανοίγει το παράθυρο από το tray
        # (Tray.show_window -> notify_shown).
        if not self.isVisible():
            self._tour_pending = True
            return
        self.start_tour()

    def bring_to_front(self) -> None:
        """Φέρνει το παράθυρο μπροστά: από το tray ή όταν ο χρήστης προσπαθεί να
        ανοίξει δεύτερο αντίγραφο από τη συντόμευση (single instance).

        Το ``showNormal`` ξεμαζεύει τυχόν minimized/hidden παράθυρο· το
        ``activateWindow`` του δίνει την εστίαση πάνω από τα υπόλοιπα.
        """
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.notify_shown()

    def notify_shown(self) -> None:
        """Το παράθυρο μόλις έγινε ορατό από το tray — δείξε εκκρεμή ξενάγηση.

        Καλείται από το Tray.show_window. Ο φρουρός στο _maybe_first_run_tour
        (meta + ορατότητα) το κάνει idempotent: αφού ιδωθεί η ξενάγηση, το
        tour_seen μπαίνει και δεν ξαναεμφανίζεται.
        """
        if not getattr(self, "_tour_pending", False):
            return
        # Μικρή καθυστέρηση ώστε το παράθυρο να έχει ζωγραφιστεί και τα widgets
        # να έχουν έγκυρη γεωμετρία για τον φωτισμό των βημάτων.
        QTimer.singleShot(300, self._maybe_first_run_tour)

    def on_password(self) -> None:
        was = crypto_mod.is_protected(self.settings.enckey_path)
        unlock.manage(self.settings.enckey_path, self)
        now = crypto_mod.is_protected(self.settings.enckey_path)
        if was != now:
            self._log(
                "Ενεργοποιήθηκε κύριος κωδικός" if now else "Αφαιρέθηκε ο κύριος κωδικός"
            )

    def on_backup(self) -> None:
        path = create_backup(self.settings.db_path, reason="manual")
        if path is None:
            QMessageBox.warning(self, "Αντίγραφο", "Δεν υπάρχει βάση για αντίγραφο.")
            return
        self._log(f"Αντίγραφο ασφαλείας: {path.name}")
        QMessageBox.information(
            self, "Αντίγραφο ασφαλείας",
            f"Δημιουργήθηκε:\n{path}\n\nΚρατούνται τα 10 πιο πρόσφατα ανά είδος.",
        )

    def on_restore(self) -> None:
        backups = list_backups(self.settings.data_dir)
        if not backups:
            # Κανένα αντίγραφο στον φάκελο: αντί για αδιέξοδο μήνυμα, αφήνουμε τον
            # χρήστη να δείξει ένα αρχείο βάσης που κρατά αλλού (π.χ. σε USB ή
            # άλλον υπολογιστή) — χρήσιμο σε καθαρή/άδεια εγκατάσταση.
            answer = QMessageBox.question(
                self, "Επαναφορά",
                "Δεν βρέθηκαν αντίγραφα στον φάκελο δεδομένων.\n\n"
                "Θέλετε να επιλέξετε εσείς ένα αρχείο βάσης (.db) για επαναφορά;",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer == QMessageBox.StandardButton.Yes:
                self._restore_from_chosen_file()
            return
        newest, when, size = backups[0]
        answer = QMessageBox.question(
            self, "Επαναφορά βάσης",
            f"Επαναφορά από το πιο πρόσφατο αντίγραφο;\n\n"
            f"{newest.name}\n{when:%d/%m/%Y %H:%M} · {size/1024:.0f} KB\n\n"
            "Η τρέχουσα βάση θα κρατηθεί ως αντίγραφο «pre-restore», "
            "οπότε η ενέργεια είναι αναστρέψιμη.\n\n"
            "«Άλλο αρχείο…» για να επιλέξετε δικό σας αρχείο βάσης.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Open,
        )
        if answer == QMessageBox.StandardButton.Open:
            self._restore_from_chosen_file()
            return
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._do_restore(newest)

    def _restore_from_chosen_file(self) -> None:
        """Επαναφορά από αρχείο βάσης που δείχνει ο χρήστης (file picker)."""
        start_dir = str(backup_dir(self.settings.data_dir))
        path, _ = QFileDialog.getOpenFileName(
            self, "Επιλέξτε αρχείο βάσης για επαναφορά", start_dir,
            "Βάση SQLite (*.db);;Όλα τα αρχεία (*.*)",
        )
        if not path:
            return
        chosen = Path(path)
        if chosen.resolve() == self.settings.db_path.resolve():
            QMessageBox.warning(
                self, "Επαναφορά",
                "Επιλέξατε την τρέχουσα βάση — δεν έχει νόημα η επαναφορά από τον "
                "εαυτό της.",
            )
            return
        answer = QMessageBox.question(
            self, "Επαναφορά βάσης",
            f"Επαναφορά από:\n{chosen.name}\n\n"
            "Η τρέχουσα βάση θα κρατηθεί ως αντίγραφο «pre-restore», οπότε η "
            "ενέργεια είναι αναστρέψιμη. Συνέχεια;",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._do_restore(chosen)

    def _do_restore(self, source: Path) -> None:
        try:
            with self._busy("Επαναφορά βάσης…"):
                self.conn.close()
                restore(source, self.settings.db_path)
                self.conn = init_db(self.settings.db_path)
                self.reload_clients()
        except Exception as exc:  # noqa: BLE001 — δείξε το σφάλμα, μη σκας
            # Ξαναανοίγουμε τη βάση ώστε η εφαρμογή να μη μείνει χωρίς σύνδεση.
            self.conn = init_db(self.settings.db_path)
            QMessageBox.critical(
                self, "Απέτυχε η επαναφορά",
                f"Η επαναφορά δεν ολοκληρώθηκε:\n\n{exc}",
            )
            return
        self._log(f"Έγινε επαναφορά από {source.name}")
        QMessageBox.information(
            self, "Επαναφορά", f"Έγινε επαναφορά από:\n{source.name}"
        )

    def on_export(self) -> None:
        """Εξαγωγή σε Excel (.xlsx, με ταξινομήσιμο πίνακα) ή CSV.

        Απαιτεί ρητά επιλεγμένο πελάτη: μια σιωπηλή εξαγωγή «όλων» δεν είναι ό,τι
        περιμένει κανείς όταν κοιτάει έναν συγκεκριμένο πελάτη."""
        vats = self._selected_vats(only_ready=False)
        if not vats:
            QMessageBox.information(
                self, "Εξαγωγή",
                "Επιλέξτε πρώτα έναν ή περισσότερους πελάτες από τη λίστα.\n\n"
                "Κάντε κλικ σε γραμμή (ή Ctrl/Shift+κλικ για πολλούς) και "
                "ξαναπατήστε «Εξαγωγή».",
            )
            self._show_page("clients")
            return

        who = self._label_for(vats[0]) if len(vats) == 1 else f"{len(vats)} πελάτες"
        # Κεφαλαία, όπως και στο ZIP: «ΠΑΡΑΣΤΑΤΙΚΑ <ΑΦΜ> <επωνυμία> <χρήση>».
        base = (
            f"ΠΑΡΑΣΤΑΤΙΚΑ {vats[0]} {_safe_name(self._label_for(vats[0]))}".strip()
            if len(vats) == 1 else "ΠΑΡΑΣΤΑΤΙΚΑ"
        ) + f" {self._fiscal_year}"

        # 1) Επιλογή μορφής από αναπτυσσόμενο μενού (roller) — Excel ή CSV.
        dialog = QDialog(self)
        dialog.setWindowTitle("Εξαγωγή")
        dialog.setMinimumWidth(460)
        box_lay = QVBoxLayout(dialog)
        box_lay.setSpacing(10)
        box_lay.addWidget(QLabel(
            f"Μορφή αρχείου για <b>{who}</b> — χρήση <b>{self._fiscal_year}</b>:"
        ))
        combo = QComboBox()
        combo.addItem("Excel (.xlsx) — ταξινομήσιμος πίνακας με φίλτρα", "excel")
        combo.addItem("CSV (.csv) — απλό κείμενο για εισαγωγή αλλού", "csv")
        box_lay.addWidget(combo)

        # Τι θα μπει στο αρχείο: οι ίδιοι άξονες με τα Παραστατικά (έσοδα/
        # έξοδα, διάστημα, χαρακτηρισμός, PDF), ώστε να μη χρειάζεται φιλτράρισμα
        # στο Excel μετά.
        filt_box = QGroupBox("Τι θα εξαχθεί")
        form = QFormLayout(filt_box)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        def axis(options) -> QComboBox:
            c = QComboBox()
            for key, label in options:
                if key != "duplicates":
                    c.addItem(label, key)
            return c

        kind_combo = axis(KIND_FILTERS)
        cls_combo = axis(CLS_FILTERS)
        status_combo = axis(STATUS_FILTERS)
        start, end = (date.fromisoformat(d) for d in self._year_iso())
        date_from, date_to = GrDateEdit(start), GrDateEdit(end)
        for edit in (date_from, date_to):
            edit.set_range(start, end)
            edit.setMinimumWidth(128)
        dates = QHBoxLayout()
        dates.addWidget(date_from)
        dates.addWidget(QLabel("έως"))
        dates.addWidget(date_to)
        dates.addStretch(1)
        form.addRow("Είδος:", kind_combo)
        form.addRow("Από:", dates)
        form.addRow("Χαρακτηρισμός:", cls_combo)
        form.addRow("Λήψη PDF:", status_combo)
        count_lbl = QLabel("")
        count_lbl.setObjectName("muted")
        form.addRow("", count_lbl)
        box_lay.addWidget(filt_box)

        def chosen() -> dict:
            return {
                "filters": [c.currentData() for c in (kind_combo, cls_combo, status_combo)
                            if c.currentData() != "all"],
                "date_from": to_iso(date_from.gr()),
                "date_to": to_iso(date_to.gr()),
            }

        def recount() -> None:
            # Πόσα θα βγουν, πριν πατηθεί «Συνέχεια».
            n = sum(len(_documents_rows(self.conn, v, self._fiscal_year, **chosen()))
                    for v in vats)
            count_lbl.setText(f"{n} παραστατικά θα εξαχθούν")
            ok = bb.button(QDialogButtonBox.StandardButton.Ok)
            ok.setEnabled(n > 0)     # κενό αρχείο δεν βγαίνει
        hint = QLabel(
            "Το αρχείο περιλαμβάνει και τον σύνδεσμο του παρόχου κάθε "
            "παραστατικού — χρήσιμο για όσα έχουν σφάλμα."
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        box_lay.addWidget(hint)
        bb = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Συνέχεια")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Άκυρο")
        bb.accepted.connect(dialog.accept)
        bb.rejected.connect(dialog.reject)
        box_lay.addWidget(bb)
        for c in (kind_combo, cls_combo, status_combo):
            c.currentIndexChanged.connect(recount)
        for edit in (date_from, date_to):
            edit.dateChanged.connect(recount)
        recount()
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        is_excel = combo.currentData() == "excel"
        suffix = ".xlsx" if is_excel else ".csv"
        kind = "Excel" if is_excel else "CSV"
        writer = export_documents_xlsx if is_excel else export_documents
        options = chosen()
        # Το όνομα λέει και τι φιλτραρίστηκε («… ΕΣΟΔΑ ΑΧΑΡΑΚΤΗΡΙΣΤΑ»).
        tags = [c.currentText() for c in (kind_combo, cls_combo, status_combo)
                if c.currentData() != "all"]
        if (date_from.date().toPython(), date_to.date().toPython()) != (start, end):
            tags.append(f"{date_from.gr()}-{date_to.gr()}".replace("/", "."))
        if tags:
            base += " " + _gr_upper(" ".join(tags))

        # 2) Πού θα αποθηκευτεί — με τον κανονικό browser των Windows.
        default = self.settings.data_dir / f"{base}{suffix}"
        filt = "Excel (*.xlsx)" if is_excel else "CSV (*.csv)"
        path, _ = QFileDialog.getSaveFileName(
            self, f"Αποθήκευση {kind} — {who}", str(default), filt
        )
        if not path:
            return
        if not path.lower().endswith(suffix):
            path += suffix

        total = 0
        with self._busy(f"Εξαγωγή {kind} — {who}…"):
            for vat in vats:
                target = Path(path)
                if len(vats) > 1:
                    # Ένα αρχείο ανά πελάτη: το ΑΦΜ ξεχωρίζει, η επωνυμία εξηγεί.
                    target = target.with_name(
                        f"{target.stem} {vat} {_safe_name(self._label_for(vat))}"
                        f"{target.suffix}".replace("  ", " ")
                    )
                total += writer(self.conn, target, vat, self._fiscal_year, **options)
        self._log(f"Εξήχθησαν {total} παραστατικά για {who} ({kind})")
        QMessageBox.information(
            self, "Η εξαγωγή ολοκληρώθηκε",
            f"{total} παραστατικά για {who}\n\n{Path(path).parent}",
        )

    # --------------------------------------------------------------- slots
    def _on_client_started(self, vat: str, label: str) -> None:
        self._log(f"── {vat} {label}")
        self.progress_label.setText(f"Λήψη: {label or vat}")

    def _on_client_problem(self, vat: str, label: str, text: str) -> None:
        """Η ΑΑΔΕ δεν άφησε τον πελάτη να ολοκληρωθεί — φαίνεται ΤΩΡΑ στη μπάρα
        και ξανά στη σύνοψη, όχι σαν σκέτο «1 σφάλμα»."""
        self._sync_problems.append((vat, label, text))
        self._log(f"⚠ {label or vat}: {text}")

    def _on_client_finished(self, vat: str, found: int, pdfs: int, failed: int) -> None:
        self.progress.setValue(self.progress.value() + 1)
        note = f", {failed} σφάλματα" if failed else ""
        self._log(f"   {vat}: {found} παραστατικά, {pdfs} PDF{note}")
        # Όχι πλήρες reload σε ΚΑΘΕ πελάτη (βαρύ: 2 queries + rebuild πίνακα).
        # Το «μαζεύουμε» σε ~1.2s ώστε μια παρτίδα πολλών πελατών να μην
        # ξαναχτίζει τη λίστα δεκάδες φορές. Το τελικό reload γίνεται στο τέλος.
        self._reload_clients_throttled()

    def _reload_clients_throttled(self) -> None:
        if self._reload_timer is None:
            self._reload_timer = QTimer(self)
            self._reload_timer.setSingleShot(True)
            self._reload_timer.setInterval(1200)
            self._reload_timer.timeout.connect(self.reload_clients)
        if not self._reload_timer.isActive():
            self._reload_timer.start()

    def _on_totals(
        self, found: int, pdfs: int, no_url: int, viewer_only: int, failed: int
    ) -> None:
        self._last_totals = (found, pdfs, no_url, viewer_only, failed)
        text = f"{found} παραστατικά · {pdfs} PDF · {no_url} χωρίς PDF"
        if viewer_only:
            text += f" · {viewer_only} μόνο online"
        if failed:
            text += f" · {failed} σφάλματα"
        self.progress_stats.setText(text)
        self.status.showMessage(text)

    def _on_finished(self, completed: bool) -> None:
        self._log("Ολοκληρώθηκε." if completed else "Ακυρώθηκε από τον χρήστη.")
        self.progress_label.setText(
            "Η λήψη ολοκληρώθηκε." if completed else "Η λήψη ακυρώθηκε."
        )
        totals = self._last_totals
        self._teardown()
        if self._reload_timer is not None:
            self._reload_timer.stop()
        self.reload_clients()
        self._on_selection()
        # Η λίστα πελατών ενημέρωσε το _last_db_mtime, οπότε το _poll_db δεν θα
        # ξαναφορτώσει μόνο του τα Παραστατικά. Τα ανανεώνουμε ρητά ώστε οι νέες
        # καταστάσεις (π.χ. «κατέβηκε» μετά την έξυπνη λήψη) να φανούν αμέσως.
        self.docs.reload()
        if completed:
            found, pdfs, no_url, viewer_only, failed = totals or (0, 0, 0, 0, 0)
            body = f"{found} παραστατικά · {pdfs} PDF"
            if failed:
                body += f" · {failed} σφάλματα"
            if self._sync_problems:
                body += f"\n⚠ {len(self._sync_problems)} πελάτες δεν ολοκληρώθηκαν (ΑΑΔΕ)"
            # Οι ειδοποιήσεις για τα στοιχεία της ΑΑΔΕ αφορούν μόνο την κανονική
            # λήψη· η λήψη εκκρεμών/αποδείξεων δεν ρώτησε καν την ΑΑΔΕ.
            alerts = self._withheld_alerts() if self._run_kind == "sync" else []
            self._alert_vat = alerts[0]["vat"] if alerts else None
            if alerts:
                n = sum(int(a["n"]) for a in alerts)
                body += (
                    f"\n⚠ {n} αχαρακτήριστα με παρακρατούμενο φόρο"
                    + (f" ({alerts[0]['label'] or alerts[0]['vat']})" if len(alerts) == 1 else "")
                    + " — κλικ για προβολή"
                )
            self._notify_done("Η λήψη ολοκληρώθηκε", body)
            self._show_sync_summary(totals, alerts)
            if self._run_kind == "sync":
                self._offer_retail_receipts()

    def _offer_retail_receipts(self) -> None:
        """Στο τέλος της λήψης: «βρέθηκαν αποδείξεις λιανικής — να κατέβουν;».

        Η κανονική λήψη αφήνει «σε αναμονή» τις αποδείξεις λιανικής που εξέδωσε
        ο ίδιος ο πελάτης: σε πελάτη με μεγάλη κίνηση είναι χιλιάδες, τα σύνολά
        τους τα έχουμε ήδη από την ΑΑΔΕ, και τα PDF τους σπάνια χρειάζονται. Η
        ερώτηση εμφανίζεται όποια σελίδα κι αν είναι ανοιχτή.
        """
        start, end = self._sync_pdf_range
        try:
            rows = repo.pending_retail_receipts(self.conn, self._sync_vats, start, end)
        except Exception:  # noqa: BLE001 — μια ερώτηση δεν ρίχνει τη λήψη
            log.exception("Ο έλεγχος αποδείξεων λιανικής απέτυχε")
            return
        if not rows:
            return
        total = sum(int(r["n"]) for r in rows)
        minutes = max(1, round(total / 5 / 60))  # ~5 PDF/δευτ. (μετρημένο)
        who = "<br>".join(
            f"• <b>{r['label'] or r['vat']}</b>: {_thousands(int(r['n']))}"
            for r in rows[:8]
        )
        if len(rows) > 8:
            who += f"<br>• … και άλλοι {len(rows) - 8} πελάτες"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Αποδείξεις λιανικής")
        box.setText(
            f"Βρέθηκαν <b>{_thousands(total)}</b> αποδείξεις λιανικής με PDF ({to_gr(start)} – {to_gr(end)}) "
            "που <b>δεν</b> κατέβηκαν, για να μην καθυστερήσει η λήψη.<br><br>"
            f"{who}<br><br>"
            "Τα ποσά τους είναι ήδη στη βάση (σύνολα, ανάλυση). "
            f"Να κατέβουν και τα PDF τους; (περίπου {minutes} λεπτά)"
        )
        go = box.addButton("Λήψη τώρα", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Όχι — μένουν σε αναμονή", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(go)
        box.exec()
        if box.clickedButton() is go:
            self._start_retail_download([str(r["vat"]) for r in rows], start, end)

    def _start_retail_download(self, vats: list[str], start: str, end: str) -> None:
        """Κατεβάζει ΜΟΝΟ τις αποδείξεις λιανικής, στο διάστημα της λήψης."""
        if self._thread is not None or not vats:
            return
        self._run_kind = "retail"
        self._sync_problems = []
        self._set_running(True, len(vats), vats)
        self._log(f"── Λήψη αποδείξεων λιανικής για {len(vats)} πελάτες "
                  f"({to_gr(start)} – {to_gr(end)})")
        self._thread = QThread(self)
        self._worker = SyncWorker(vats, to_gr(start), to_gr(end), False,
                                  backlog_only=True, retail_only=True)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.message.connect(self._log)
        self._worker.client_started.connect(self._on_client_started)
        self._worker.client_finished.connect(self._on_client_finished)
        self._worker.totals.connect(self._on_totals)
        self._worker.finished.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.busy.connect(self._on_busy)
        self._worker.problem.connect(self._on_client_problem)
        self._thread.start()

    def _withheld_alerts(self) -> list:
        """Αχαρακτήριστα με παρακρατούμενο φόρο στους πελάτες της λήψης.

        Μετρά όλη τη χρήση που ανανεώθηκε (όχι μόνο το διάστημα των PDF): η
        εκκρεμότητα υπάρχει όπου κι αν πέφτει μέσα στο έτος.
        """
        start, end = self._sync_window
        if not self._sync_vats or not start or not end:
            return []
        try:
            return repo.withheld_unclassified(self.conn, self._sync_vats, start, end)
        except Exception:  # noqa: BLE001 — η ειδοποίηση δεν ρίχνει τη λήψη
            log.exception("Ο έλεγχος παρακρατήσεων απέτυχε")
            return []

    def open_withheld(self, vat: str) -> None:
        """Ο σύνδεσμος της ειδοποίησης: τα αχαρακτήριστα με παρακράτηση του
        πελάτη, φιλτραρισμένα — με ένα κλικ, χωρίς αναζήτηση."""
        if not vat:
            return
        self.bring_to_front()
        # Ο πελάτης γίνεται ο ενεργός, ώστε μενού και ανάλυση να συμφωνούν με
        # ό,τι ανοίγει.
        self.table.clearSelection()
        for i in range(self.table.rowCount()):
            item = self.table.item(i, _COL_VAT)
            if item is not None and item.text() == vat:
                self.table.selectRow(i)
                break
        self._set_pinned(vat)
        with self._busy("Φόρτωση παραστατικών…"):
            self.docs.show_client(
                self.conn, vat, self._label_for(vat), "unclassified_withheld"
            )
            self._show_page("documents")
            self._refresh_tooltips()

    def _on_tray_message_clicked(self) -> None:
        vat, self._alert_vat = self._alert_vat, None
        if vat:
            self.open_withheld(vat)
        else:
            self.bring_to_front()

    def _show_sync_summary(
        self, totals: tuple[int, int, int, int, int] | None, alerts=None
    ) -> None:
        """Popup επιτυχίας στο τέλος της λήψης — αλλιώς ο χρήστης δεν ξέρει αν
        τελείωσε ή αν απλώς σταμάτησε η μπάρα."""
        found, pdfs, no_url, viewer_only, failed = totals or (0, 0, 0, 0, 0)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning if failed else QMessageBox.Icon.Information)
        box.setWindowTitle("Η λήψη ολοκληρώθηκε")
        lines = [
            f"<b>{found}</b> παραστατικά",
            f"<b>{pdfs}</b> PDF κατέβηκαν",
        ]
        if no_url:
            lines.append(f"{no_url} χωρίς PDF παρόχου (αποθηκεύτηκε το XML)")
        if viewer_only:
            # Ρητά «δεν είναι σφάλμα»: αλλιώς ο χρήστης το εκλαμβάνει ως αποτυχία.
            lines.append(
                f'<span style="color:{CURRENT.accent};">{viewer_only} μόνο online '
                "προβολή στον πάροχο — δεν υπάρχει PDF για λήψη (δεν είναι σφάλμα)"
                "</span>"
            )
        if failed:
            lines.append(
                f'<span style="color:{CURRENT.bad};">{failed} με σφάλμα '
                "— δοκιμάστε ξανά «Έναρξη λήψης»</span>"
            )
        # Η ουρά δεν κρύβεται πια: μέχρι τώρα όσα έμεναν «σε αναμονή» (ακύρωση,
        # κλείσιμο, έξυπνη λήψη) δεν τα ανέφερε κανείς — ο λογιστής έβλεπε
        # παραστατικά χωρίς PDF και νόμιζε ότι ο πάροχος δεν τα δίνει.
        backlog = sum(int(row["n"]) for row in repo.pending_backlog(self.conn))
        if backlog:
            lines.append(
                f'<span style="color:{CURRENT.accent};">{backlog} PDF μένουν σε '
                "αναμονή — «Λήψη εκκρεμών» από το μενού τα κατεβάζει όλα</span>"
            )
        # Πελάτες που σταμάτησαν από την ΑΑΔΕ (περιορισμός αιτημάτων κ.λπ.):
        # ονομαστικά και με την αιτία, όχι μέσα σε ένα ανώνυμο «N σφάλματα».
        for vat, label, text in getattr(self, "_sync_problems", []):
            lines.append(
                f'<span style="color:{CURRENT.bad};">⚠ <b>{label or vat}</b>: {text}</span>'
            )
        # Αχαρακτήριστα με παρακρατούμενο φόρο: σύνδεσμος ανά πελάτη που ανοίγει
        # κατευθείαν τα παραστατικά, ήδη φιλτραρισμένα.
        for alert in alerts or []:
            who = alert["label"] or alert["vat"]
            lines.append(
                f'<span style="color:{CURRENT.bad};">⚠ <b>{who}</b>: {alert["n"]} '
                f'αχαρακτήριστα με παρακρατούμενο φόρο ({money(alert["amount"])} €)'
                f'</span> — <a href="withheld:{alert["vat"]}" '
                f'style="color:{CURRENT.accent}; font-weight:700;">Εμφάνιση</a>'
            )
        box.setText("Η λήψη ολοκληρώθηκε.<br><br>" + "<br>".join(lines))
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        if alerts:
            label = box.findChild(QLabel, "qt_msgbox_label")
            if label is not None:
                label.setTextInteractionFlags(
                    Qt.TextInteractionFlag.TextBrowserInteraction
                )
                label.setOpenExternalLinks(False)
                label.linkActivated.connect(
                    lambda href: (box.accept(), self.open_withheld(href.partition(":")[2]))
                )
            if len(alerts) == 1:
                show = box.addButton("Εμφάνιση", QMessageBox.ButtonRole.ActionRole)
                show.clicked.connect(lambda: self.open_withheld(alerts[0]["vat"]))
        box.exec()

    def _on_busy(self, message: str) -> None:
        self._log("Η λήψη ακυρώθηκε: εκτελείται ήδη από άλλον υπολογιστή.")
        QMessageBox.information(self, "Εκτελείται ήδη λήψη", message)

    def _on_failed(self, detail: str) -> None:
        self._log(f"ΣΦΑΛΜΑ: {detail.splitlines()[0]}")
        QMessageBox.critical(self, "Σφάλμα", detail[:2000])
        self._teardown()

    def _teardown(self) -> None:
        if self._thread:
            self._thread.quit()
            self._thread.wait(5000)
        self._thread = None
        self._worker = None
        self.menu.set_action_busy("pending_pdf", False)
        self._set_running(False, 0)

    def _set_running(
        self, running: bool, total: int, vats: list[str] | None = None
    ) -> None:
        # Ποιοι πελάτες κατεβαίνουν τώρα: δεν διαγράφονται στη μέση της λήψης.
        self._running_vats = set(vats or ()) if running else set()
        self.sync_page.set_running(running)
        self.menu.set_enabled_action("import", not running)
        self.menu.set_enabled_action("restore", not running)
        self.menu.set_enabled_action("add_client", not running)
        self.menu.set_enabled_action("online_pdf", not running)
        # Κλείδωμα των Παραστατικών όσο τρέχει λήψη: η βάση αλλάζει συνεχώς και
        # μια ανοιχτή προβολή θα έδειχνε ημιτελή/ασυνεπή δεδομένα.
        single = len(self._selected_vats(only_ready=False)) == 1
        self.menu.set_enabled_action("documents", not running and single)
        self._strip.setVisible(running)
        if running:
            self.progress.setRange(0, total)
            self.progress.setValue(0)
            self.progress_stats.setText("")
            self.progress_label.setText("Έναρξη…")

    def _log(self, text: str) -> None:
        """Το ιστορικό έφυγε από την οθόνη και ζει πλέον στο αρχείο καταγραφής.

        Στην οθόνη μένει μόνο η τελευταία γραμμή, πάνω από την μπάρα προόδου:
        αυτό που θέλει ο χρήστης εκείνη τη στιγμή είναι «πού είμαστε τώρα», όχι
        τετρακόσιες γραμμές ιστορικού.
        """
        log.info("%s", text)
        if self._strip.isVisible():
            self.progress_detail.setText(text.strip().lstrip("─ "))

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        """Η γραμμή τίτλου βάφεται μόλις υπάρξει παράθυρο.

        Το DwmSetWindowAttribute θέλει έγκυρο HWND, που δεν υπάρχει πριν το
        show() — γι' αυτό δεν γίνεται στον constructor.
        """
        super().showEvent(event)
        if not self._title_bar_done:
            self._title_bar_done = paint_title_bar(
                self, not self.menu.chk_light.isChecked()
            )

    def closeEvent(self, event) -> None:
        # Με ενεργό το tray, το ✕ μαζεύει αντί να κλείνει: στον server ένα
        # κατά λάθος κλείσιμο αφήνει τα τερματικά χωρίς φάκελο. Η έξοδος
        # γίνεται ρητά, από το μενού του εικονιδίου.
        if getattr(self, "tray", None) and not self._really_quit and load_start_minimized():
            event.ignore()
            self.hide()
            if not self._tray_notified:
                self.tray.notify_minimized()
                self._tray_notified = True
            return

        if self._worker:
            self._worker.cancel()
            self._teardown()
        log.info("── Τερματισμός εφαρμογής")
        # Σταμάτα τον τοπικό PHP server του e-Τιμολόγιο (αν ξεκίνησε).
        if getattr(self, "etimologio", None):
            self.etimologio.shutdown()
        if getattr(self, "tray", None):
            self.tray.hide()
        self.conn.close()
        super().closeEvent(event)
        # Το quitOnLastWindowClosed είναι απενεργοποιημένο για χάρη του tray,
        # οπότε ο τερματισμός πρέπει να ζητηθεί ρητά.
        QApplication.instance().quit()


def _fmt_last_download(iso: str | None) -> tuple[str, float]:
    """(κείμενο για εμφάνιση, κλειδί ταξινόμησης) από ISO χρόνο σε UTC.

    Το SQLite γράφει datetime('now') σε UTC. Ο λογιστής θέλει τοπική ώρα, οπότε
    μετατρέπουμε — αλλιώς η «τελευταία λήψη» φαίνεται 2-3 ώρες πίσω.
    """
    if not iso:
        return "—", 0.0
    from datetime import datetime, timezone

    try:
        stamp = datetime.strptime(iso[:19], "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
    except (ValueError, TypeError):
        return "—", 0.0
    local = stamp.astimezone()
    return local.strftime("%d/%m/%Y %H:%M"), stamp.timestamp()


def _thousands(n: int) -> str:
    """12345 -> «12.345»."""
    return f"{n:,}".replace(",", ".")


def _safe_name(label: str) -> str:
    """Επωνυμία που αντέχει ως όνομα αρχείου."""
    return "".join(c for c in label if c.isalnum() or c in " -_").strip()[:40]


def _reveal(path: Path) -> None:
    if os.name == "nt":
        os.startfile(path)  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", str(path)])
