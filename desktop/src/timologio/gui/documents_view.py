"""Πίνακας παραστατικών ενός πελάτη, με έξυπνα φίλτρα και εξαγωγή σε ZIP."""

from __future__ import annotations

import logging
import os
import sqlite3
import subprocess
import unicodedata
from datetime import date
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QSettings,
    QSize,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableView,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import repo
from ..config import Settings
from ..doctypes import (
    counts_in_totals,
    doc_kind,
    fuel_label,
    signed,
    type_label,
    type_name,
)
from ..fiscal import year_window
from ..models import CLASSIFICATION_LABELS_EL, Classification, DocStatus
from ..reports import (
    count_without_pdf,
    documents_for,
    export_zip,
    invoice_types_of,
    suppliers_of,
)
from .icons import icon
from .table_filter import FilterHeader
from .theme import CURRENT, money
from .widgets import GrDateEdit, setup_columns

log = logging.getLogger(__name__)

def _gr_upper(text: str) -> str:
    """Κεφαλαία ελληνικά χωρίς τόνους — όπως γράφονται τα ονόματα σε κεφαλαία
    (π.χ. «Λουγαρής Σπύρος» → «ΛΟΥΓΑΡΗΣ ΣΠΥΡΟΣ»). Για καθαρό όνομα αρχείου."""
    upper = text.upper()
    return "".join(
        c for c in unicodedata.normalize("NFD", upper)
        if unicodedata.category(c) != "Mn"
    )


#: (επικεφαλίδα, πλάτος, tooltip). 0 = Stretch.
_COLS: list[tuple[str, int, str]] = [
    ("", 30, "Επιλέξτε παραστατικά για εξαγωγή σε ZIP"),
    ("Ημ/νία", 88, "Ημερομηνία έκδοσης"),
    ("Ε/Ξ", 64, "Έσοδο (το εξέδωσε ο πελάτης) ή Έξοδο"),
    # Με ονομασία, όχι σκέτο «2.1»: ο κωδικός από μόνος του δεν λέει τίποτα σε
    # όποιον δεν τον ξέρει απ' έξω, και δεν αναζητείται με λέξη.
    ("Τύπος", 240, "Τύπος παραστατικού κατά myDATA (κωδικός και ονομασία)"),
    ("Αντισυμβαλλόμενος", 0, "Ο εκδότης (στα έξοδα) ή ο πελάτης του (στα έσοδα)"),
    ("ΑΦΜ", 82, ""),
    ("Σειρά", 66, ""),
    ("Α/Α", 58, "Αύξων αριθμός"),
    # Από το fuelCode των γραμμών (Παράρτημα 8.17): τι καύσιμο πούλησε ή
    # αγόρασε ο πελάτης. Κενό = όχι καύσιμα.
    ("Καύσιμο", 130, "Είδος καυσίμου των γραμμών του παραστατικού (κωδικός myDATA)"),
    ("Καθαρή", 84, "Καθαρή αξία"),
    ("ΦΠΑ", 72, ""),
    ("Σύνολο", 88, "Συνολική αξία"),
    # Αφαιρούνται από το πληρωτέο και ΔΕΝ περιέχονται στο «Σύνολο» της myDATA.
    ("Παρακρ./Κρατ.", 112,
     "Παρακρατούμενοι φόροι και κρατήσεις (π.χ. 20% παρακράτηση αμοιβών).\n"
     "Το tooltip κάθε κελιού δείχνει την ανάλυση."),
    ("Χαρακτ.", 116, "Κατάσταση χαρακτηρισμού (χαρακτηρισμένο ή όχι)"),
    ("Κατάσταση", 104, "Αν κατέβηκε το PDF του παρόχου"),
    ("Εκτυπώθηκε", 96, "Ημερομηνία εκτύπωσης (κενό = δεν έχει εκτυπωθεί ακόμη)"),
    ("", 38, "Άνοιγμα αρχείου"),
]

#: Σύντομες ετικέτες για τον πίνακα. Οι πλήρεις (STATUS_LABELS_EL) θα έτρωγαν
#: 40px από τη στήλη της επωνυμίας για να πουν το ίδιο πράγμα· η πλήρης εξήγηση
#: μένει στο tooltip της κεφαλίδας.
_STATUS_SHORT = {
    DocStatus.DOWNLOADED: "Ελήφθη",
    DocStatus.NO_PROVIDER_URL: "Χωρίς PDF",
    DocStatus.VIEWER_ONLY: "Μόνο online",
    DocStatus.FAILED_RETRYABLE: "Σφάλμα",
    DocStatus.FAILED_PERMANENT: "Σφάλμα",
    DocStatus.SKIPPED_NO_KEY: "Χωρίς κλειδί",
    DocStatus.PENDING: "Αναμονή",
}

_COL_CHECK = 0
_COL_DATE = 1
_COL_KIND = 2
_COL_TYPE = 3
_COL_PARTY = 4
_COL_VATNO = 5
_COL_SERIES = 6
_COL_AA = 7
_COL_FUEL = 8
_COL_NET, _COL_VAT, _COL_GROSS = 9, 10, 11
_COL_WITHHELD = 12
_COL_CLS = 13
_COL_STATUS = 14
_COL_PRINTED = 15
_COL_OPEN = len(_COLS) - 1

#: Στήλες με γρήγορο φίλτρο (Excel-style) στην κεφαλίδα: κατηγορικές τιμές (και οι
#: ημερομηνίες, σειρά, α/α και ποσά) που φιλτράρονται με λίστα.
_FILTERABLE_COLS = (
    _COL_DATE, _COL_KIND, _COL_TYPE, _COL_PARTY, _COL_VATNO, _COL_SERIES, _COL_AA, _COL_FUEL,
    _COL_NET, _COL_VAT, _COL_GROSS, _COL_WITHHELD, _COL_CLS, _COL_STATUS, _COL_PRINTED,
)

#: Στήλες ποσών: η λίστα του φίλτρου ταξινομείται αριθμητικά, όχι αλφαβητικά.
_MONEY_COLS = (_COL_NET, _COL_VAT, _COL_GROSS, _COL_WITHHELD)

#: Τρεις ανεξάρτητοι άξονες αντί για έναν κατάλογο αμοιβαία αποκλειόμενων
#: επιλογών: αλλιώς το «έξοδα ΚΑΙ ελήφθησαν PDF» ήταν αδύνατο να ζητηθεί.
KIND_FILTERS: list[tuple[str, str]] = [
    ("all", "Όλα"),
    ("income", "Έσοδα"),
    ("expense", "Έξοδα"),
]
STATUS_FILTERS: list[tuple[str, str]] = [
    ("all", "Όλα"),
    ("downloaded", "Ελήφθησαν PDF"),
    ("no_provider_url", "Χωρίς PDF παρόχου"),
    ("viewer_only", "Μόνο online προβολή"),
    ("failed", "Σφάλματα"),
    ("pending", "Σε αναμονή"),
    # Το ίδιο παραστατικό διαβιβασμένο ξανά με νέο ΜΑΡΚ: κρυμμένο παντού, εδώ
    # για έλεγχο.
    ("duplicates", "Διπλές υποβολές"),
]
CLS_FILTERS: list[tuple[str, str]] = [
    ("all", "Όλα"),
    ("unclassified", "Αχαρακτήριστα"),
    ("classified", "Χαρακτηρισμένα"),
    ("unknown_cls", "Χωρίς στοιχείο E3"),
    ("unclassified_withheld", "Αχαρακτ. με παρακράτηση"),
    ("withheld", "Με παρακρατήσεις/κρατήσεις"),
]

#: Ποιο κουτί «κατέχει» κάθε κλειδί, ώστε ένα κλικ σε πλακίδιο της ανάλυσης να
#: πέσει στον σωστό άξονα.
_AXIS = {
    **{key: "kind" for key, _ in KIND_FILTERS},
    **{key: "status" for key, _ in STATUS_FILTERS},
    **{key: "cls" for key, _ in CLS_FILTERS},
}
_LABELS = dict(KIND_FILTERS + STATUS_FILTERS + CLS_FILTERS)

#: Το προεπιλεγμένο φίλτρο. Τα αχαρακτήριστα είναι η μόνη εκκρεμότητα που
#: απαιτεί δουλειά από τον λογιστή — ας τη δει αμέσως αντί να την ψάξει.
DEFAULT_FILTER = "unclassified"

_SORT_ROLE = Qt.ItemDataRole.UserRole + 1
_MARK_ROLE = Qt.ItemDataRole.UserRole + 2


def _type_sort_key(code: str) -> str:
    """Ταξινόμηση τύπων κατά αριθμό, όχι κατά αλφάβητο.

    Σκέτο κείμενο θα έβαζε το «11.1» πριν από το «2.1» — ο χρήστης περιμένει τη
    σειρά του Παραρτήματος. Γεμίζουμε κάθε τμήμα με μηδενικά: «2.1» → «002.001».
    """
    parts = (code or "").split(".")
    return ".".join(p.zfill(3) if p.isdigit() else p for p in parts)


#: Τι κάνει το κλικ στη στήλη ανοίγματος. Ζει σε data role του κελιού αντί για
#: κουμπί-widget: ένα QWidget ανά γραμμή κόστιζε ~3 δευτερόλεπτα σε 8.000
#: παραστατικά, και τόσα κρατούσε το «κόλλημα» κάθε φορά που άνοιγε ο πίνακας.
_ACT_ROLE = Qt.ItemDataRole.UserRole + 3


def _cls_color(cls: Classification) -> str:
    # Συνάρτηση και όχι σταθερό dict: τα χρώματα αλλάζουν με το θέμα.
    return {
        Classification.CLASSIFIED: CURRENT.ok,
        Classification.UNCLASSIFIED: CURRENT.warn,
        Classification.UNKNOWN: CURRENT.muted,
    }[cls]


class SortableItem(QTableWidgetItem):
    """Κελί που εμφανίζει ένα κείμενο αλλά ταξινομείται με άλλη τιμή.

    Το QTableWidgetItem κρατά DisplayRole και EditRole στην ίδια θέση: ένα
    setData(EditRole, ...) αλλάζει και το εμφανιζόμενο κείμενο. Έτσι η
    «16/07/2026» γινόταν «2026-07-16» και το «3.348,05» γύριζε σε ωμό float.
    Κρατάμε λοιπόν το κλειδί ταξινόμησης σε δικό μας role.
    """

    def __init__(self, text: str, sort_key: object) -> None:
        super().__init__(text)
        self.setData(_SORT_ROLE, sort_key)

    def __lt__(self, other: QTableWidgetItem) -> bool:
        mine = self.data(_SORT_ROLE)
        theirs = other.data(_SORT_ROLE)
        if mine is None or theirs is None:
            return super().__lt__(other)
        try:
            return mine < theirs
        except TypeError:
            return str(mine) < str(theirs)


class _ColFilterBridge:
    """Τα φίλτρα της προβολής, όπως τα βλέπει το μενού δεξιού κλικ.

    Η προβολή Παραστατικών κρατά **δικά της** φίλτρα (φιλτράρει τη λίστα πριν
    γεμίσει ο πίνακας, όχι κρύβοντας γραμμές). Η γέφυρα δίνει στο κοινό μενού
    την ίδια τέσσερις-μεθόδων όψη που έχει και ο `TableColumnFilter`.
    """

    def __init__(self, view: DocumentsView) -> None:
        self._view = view

    @property
    def filters(self) -> dict[int, set[str]]:
        return self._view._col_filters  # noqa: SLF001

    def can_filter(self, col: int) -> bool:
        return col in _FILTERABLE_COLS

    def filter_by(self, col: int, value: str | None) -> None:
        if not self.can_filter(col):
            return
        if value is None:
            self.filters.pop(col, None)
        else:
            self.filters[col] = {value}
        self._view._fill()  # noqa: SLF001

    def has_filters(self) -> bool:
        return any(self.filters.values())

    def clear(self) -> None:
        if self.filters:
            self.filters.clear()
            self._view._fill()  # noqa: SLF001

_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
_CENTER = Qt.AlignmentFlag.AlignCenter
_DISPLAY = Qt.ItemDataRole.DisplayRole
_TIP = Qt.ItemDataRole.ToolTipRole
_FG = Qt.ItemDataRole.ForegroundRole
_ALIGN = Qt.ItemDataRole.TextAlignmentRole
_DECO = Qt.ItemDataRole.DecorationRole
_CHECK = Qt.ItemDataRole.CheckStateRole


class _DocModel(QAbstractTableModel):
    """Τα παραστατικά ως μοντέλο: ο πίνακας ζητά ΜΟΝΟ τα κελιά που φαίνονται.

    Ήταν `QTableWidget`, δηλαδή ένα αντικείμενο ανά κελί: 320.000 για πελάτη με
    20.000 παραστατικά, ~5 δευτερόλεπτα πάγωμα σε κάθε εναλλαγή πελάτη, φίλτρο
    και αναζήτηση. Τώρα το γέμισμα είναι μια λίστα Python· τα κελιά χτίζονται
    όταν εμφανιστούν, για τις ~30 γραμμές της οθόνης. Το ίδιο και ο έλεγχος «αν
    υπάρχει το αρχείο στον δίσκο»: γινόταν για ΚΑΘΕ γραμμή, τώρα μόνο για όσες
    βλέπει ο χρήστης.
    """

    def __init__(self, view: DocumentsView) -> None:
        super().__init__(view)
        self._view = view
        self.rows: list[sqlite3.Row] = []
        self._cells: dict[int, dict[int, tuple]] = {}   # γραμμή -> κελιά
        self._files: dict[str, bool] = {}               # ΜΑΡΚ -> υπάρχει αρχείο

    # ---------------------------------------------------------- γέμισμα
    def set_rows(self, rows: list[sqlite3.Row]) -> None:
        self.beginResetModel()
        self.rows = rows
        self._cells.clear()
        self._files.clear()
        self.endResetModel()

    def refresh(self) -> None:
        """Ξαναχτίζει τα ορατά κελιά (π.χ. νέα χρώματα θέματος)."""
        self._cells.clear()
        if self.rows:
            self.dataChanged.emit(
                self.index(0, 0), self.index(len(self.rows) - 1, len(_COLS) - 1)
            )

    def checks_changed(self) -> None:
        if self.rows:
            self.dataChanged.emit(
                self.index(0, _COL_CHECK), self.index(len(self.rows) - 1, _COL_CHECK),
                [_CHECK],
            )

    # ---------------------------------------------------------- Qt API
    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(_COLS)

    def headerData(self, section, orientation, role=_DISPLAY):
        if orientation == Qt.Orientation.Horizontal and 0 <= section < len(_COLS):
            if role == _DISPLAY:
                return _COLS[section][0]
            if role == _TIP:
                return _COLS[section][2] or None
        return None

    def flags(self, index: QModelIndex):
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.column() == _COL_CHECK:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def data(self, index: QModelIndex, role=_DISPLAY):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        r = self.rows[index.row()]
        if role == _MARK_ROLE:
            return r["mark"]
        col = index.column()
        if col == _COL_CHECK and role == _CHECK:
            return (Qt.CheckState.Checked if r["mark"] in self._view._checked
                    else Qt.CheckState.Unchecked)
        cells = self._cells.get(index.row())
        if cells is None:
            cells = self._cells[index.row()] = self._view._row_cells(r)
        cell = cells.get(col)
        if cell is None:
            return None
        text, sort_key, color, tip, align, deco, act = cell
        if role == _DISPLAY:
            return text
        if role == _TIP:
            return tip
        if role == _FG:
            return QColor(color) if color else None
        if role == _ALIGN:
            return align
        if role == _DECO:
            return deco
        if role == _SORT_ROLE:
            return sort_key
        if role == _ACT_ROLE:
            return act
        return None

    def setData(self, index: QModelIndex, value, role=_CHECK) -> bool:
        if role != _CHECK or index.column() != _COL_CHECK or not index.isValid():
            return False
        mark = self.rows[index.row()]["mark"]
        if getattr(value, "value", value) == Qt.CheckState.Checked.value:
            self._view._checked.add(mark)
        else:
            self._view._checked.discard(mark)
        self.dataChanged.emit(index, index, [_CHECK])
        self._view._update_totals_caption()
        return True

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        """Κλικ στην κεφαλίδα: ταξινόμηση της λίστας, όχι 20.000 αντικειμένων."""
        self.layoutAboutToBeChanged.emit()
        self._view._sort_rows(self.rows, column, order)
        self._cells.clear()
        self.layoutChanged.emit()

    def has_file(self, r: sqlite3.Row) -> bool:
        mark = r["mark"]
        known = self._files.get(mark)
        if known is None:
            rel = r["local_path"] or r["xml_path"]
            try:
                known = bool(rel) and (self._view._settings.storage_root / rel).exists()
            except OSError:
                known = False
            self._files[mark] = known
        return known


class _Cell:
    """Ένα κελί του μοντέλου με την όψη του `QTableWidgetItem` (text/data/…)."""

    __slots__ = ("_index",)

    def __init__(self, index: QModelIndex) -> None:
        self._index = index

    def index(self) -> QModelIndex:
        return self._index

    def row(self) -> int:
        return self._index.row()

    def column(self) -> int:
        return self._index.column()

    def text(self) -> str:
        return str(self._index.data(_DISPLAY) or "")

    def toolTip(self) -> str:
        return str(self._index.data(_TIP) or "")

    def data(self, role):
        return self._index.data(role)

    def checkState(self) -> Qt.CheckState:
        value = self._index.data(_CHECK)
        return value if isinstance(value, Qt.CheckState) else Qt.CheckState(value or 0)

    def setCheckState(self, state: Qt.CheckState) -> None:
        self._index.model().setData(self._index, state, _CHECK)


class _HeaderCell:
    __slots__ = ("_text",)

    def __init__(self, text: str) -> None:
        self._text = text

    def text(self) -> str:
        return self._text

    def setToolTip(self, _tip: str) -> None:
        """Τα tooltips της κεφαλίδας τα δίνει το μοντέλο (headerData)."""


class _DocTable(QTableView):
    """`QTableView` με τις λίγες μεθόδους του `QTableWidget` που χρησιμοποιούν
    τα κοινά βοηθητικά (μενού κελιού, στήλες, φίλτρα κεφαλίδας)."""

    cellClicked = Signal(int, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.clicked.connect(lambda i: self.cellClicked.emit(i.row(), i.column()))

    def rowCount(self) -> int:
        model = self.model()
        return model.rowCount() if model is not None else 0

    def columnCount(self) -> int:
        model = self.model()
        return model.columnCount() if model is not None else 0

    def item(self, row: int, col: int) -> _Cell | None:
        if not (0 <= row < self.rowCount() and 0 <= col < self.columnCount()):
            return None
        return _Cell(self.model().index(row, col))

    def itemAt(self, pos) -> _Cell | None:
        index = self.indexAt(pos)
        return _Cell(index) if index.isValid() else None

    def cellWidget(self, row: int, col: int):
        return self.indexWidget(self.model().index(row, col))

    def visualItemRect(self, cell: _Cell):
        return self.visualRect(cell.index())

    def horizontalHeaderItem(self, col: int) -> _HeaderCell | None:
        if not 0 <= col < self.columnCount():
            return None
        text = self.model().headerData(col, Qt.Orientation.Horizontal, _DISPLAY)
        return _HeaderCell(str(text or ""))

    def setHorizontalHeaderLabels(self, _labels) -> None:
        """Οι επικεφαλίδες έρχονται από το μοντέλο."""


class DocumentsView(QWidget):
    """Λίστα παραστατικών με φίλτρα, σύνολα, άνοιγμα αρχείου και εξαγωγή ZIP."""

    back_requested = Signal()

    def __init__(
        self, settings: Settings, prefs: QSettings, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._prefs = prefs
        self._conn: sqlite3.Connection | None = None
        self._vat = ""
        self._label = ""
        self._rows: list[sqlite3.Row] = []
        self._shown: list[sqlite3.Row] = []
        self._checked: set[str] = set()
        # Φίλτρα ανά στήλη (Excel-style): {λογική στήλη -> επιτρεπτές τιμές}.
        # Απουσία/κενό σύνολο = καμία επιλογή ακόμη σε αυτή τη στήλη.
        self._col_filters: dict[int, set[str]] = {}
        #: Η χρήση που δείχνει η προβολή (None = όλα τα έτη).
        self._year: int | None = None
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(7)
        self.btn_back = QPushButton(" Πελάτες")
        self.btn_back.setIcon(icon("back", CURRENT.muted))
        self.btn_back.setToolTip("Επιστροφή στη λίστα πελατών")
        self.btn_back.clicked.connect(self.back_requested.emit)
        bar.addWidget(self.btn_back)

        self.title_icon = QLabel()
        self.title_icon.setPixmap(icon("pdf", CURRENT.accent, 22).pixmap(QSize(22, 22)))
        bar.addWidget(self.title_icon)
        self.title = QLabel()
        self.title.setObjectName("h1")
        bar.addWidget(self.title)
        bar.addStretch()

        self.btn_refresh = QPushButton("  Ανανέωση")
        self.btn_refresh.setIcon(icon("refresh", CURRENT.muted))
        self.btn_refresh.setToolTip(
            "Ελέγχει τον φάκελο του πελάτη και ενημερώνει την κατάσταση:\n"
            "ό,τι έχει ήδη κατέβει αλλά φαίνεται «σε αναμονή» διορθώνεται."
        )
        self.btn_refresh.clicked.connect(self._refresh_clicked)
        bar.addWidget(self.btn_refresh)

        for text, value, tip in [
            ("Επιλογή όλων", True, "Επιλέγει όσα δείχνει η προβολή"),
            ("Αποεπιλογή όλων", False, "Καθαρίζει τις επιλογές"),
        ]:
            button = QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, v=value: self._check_all(v))
            bar.addWidget(button)

        self.btn_zip = QPushButton("  Εξαγωγή σε ZIP")
        self.btn_zip.setIcon(icon("backup", CURRENT.muted))
        self.btn_zip.setToolTip(
            "Πακετάρει τα αρχεία των επιλεγμένων παραστατικών σε ένα ZIP.\n"
            "Τσεκάρετε πρώτα τα παραστατικά (ή «Επιλογή όλων»)."
        )
        self.btn_zip.clicked.connect(self._export_zip)
        bar.addWidget(self.btn_zip)

        self.btn_print = QPushButton("  Μαζική εκτύπωση")
        self.btn_print.setIcon(icon("pdf", CURRENT.muted))
        self.btn_print.setToolTip(
            "Τυπώνει με μία εργασία τα PDF των επιλεγμένων παραστατικών.\n"
            "Τσεκάρετε πρώτα τα παραστατικά (ή «Επιλογή όλων»).\n"
            "Μόνο όσα έχουν κατεβασμένο PDF μπαίνουν στην εκτύπωση."
        )
        self.btn_print.clicked.connect(self._print_selected)
        bar.addWidget(self.btn_print)
        root.addLayout(bar)

        # --- έξυπνα φίλτρα: δύο γραμμές, τρεις ανεξάρτητοι άξονες
        filters = QFrame()
        filters.setObjectName("card")
        rows = QVBoxLayout(filters)
        rows.setContentsMargins(12, 8, 12, 8)
        rows.setSpacing(7)

        # Πρώτη γραμμή: οι τρεις άξονες μαζί, ώστε να φαίνεται με μια ματιά ότι
        # συνδυάζονται — «Έξοδα» ΚΑΙ «Ελήφθησαν PDF» ΚΑΙ «Αχαρακτήριστα».
        first = QHBoxLayout()
        first.setSpacing(7)
        first.addWidget(QLabel("Είδος:"))
        self.combo_kind = self._combo(KIND_FILTERS, 100,
                                      "Έσοδα ή έξοδα, κατά ΑΦΜ εκδότη")
        first.addWidget(self.combo_kind)

        first.addWidget(QLabel("Λήψη:"))
        self.combo_status = self._combo(STATUS_FILTERS, 156,
                                        "Κατάσταση λήψης του PDF παρόχου")
        first.addWidget(self.combo_status)

        first.addWidget(QLabel("Χαρακτηρισμός:"))
        self.combo_cls = self._combo(CLS_FILTERS, 210,
                                     "Κατάσταση χαρακτηρισμού (χαρακτηρισμένο ή όχι)")
        first.addWidget(self.combo_cls)
        first.addStretch()

        # Κόκκινο (danger) και ορατό μόνο όταν υπάρχει ενεργό φίλτρο: όταν η
        # προβολή δείχνει τα πάντα, δεν υπάρχει τίποτα να «καθαριστεί».
        self.btn_clear = QPushButton("  Καθαρισμός φίλτρων")
        self.btn_clear.setObjectName("danger")
        self.btn_clear.setIcon(icon("cancel", CURRENT.bad))
        self.btn_clear.setToolTip("Επαναφορά όλων των φίλτρων")
        self.btn_clear.clicked.connect(self._clear_filters)
        first.addWidget(self.btn_clear)
        rows.addLayout(first)

        second = QHBoxLayout()
        second.setSpacing(7)
        second.addWidget(QLabel("Προμηθευτής:"))
        self.combo_supplier = QComboBox()
        self.combo_supplier.setMinimumWidth(180)
        self.combo_supplier.setToolTip("Μόνο τα παραστατικά ενός αντισυμβαλλόμενου")
        self.combo_supplier.currentIndexChanged.connect(lambda _: self.reload())
        second.addWidget(self.combo_supplier, 1)

        second.addWidget(QLabel("Τύπος:"))
        self.combo_type = QComboBox()
        # Όχι σταθερό πλάτος 94px: με την ονομασία δίπλα στον κωδικό, το
        # «2.1 Τιμολόγιο Παροχής Υπηρεσιών» δεν χωρούσε πουθενά.
        self.combo_type.setMinimumWidth(220)
        self.combo_type.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.combo_type.setToolTip("Μόνο ένας τύπος παραστατικού")
        self.combo_type.currentIndexChanged.connect(lambda _: self.reload())
        second.addWidget(self.combo_type, 1)

        self.chk_dates = QCheckBox("Διάστημα:")
        self.chk_dates.setToolTip("Ενεργοποίηση φίλτρου ημερομηνιών")
        self.chk_dates.toggled.connect(self._on_dates_toggled)
        second.addWidget(self.chk_dates)

        self.date_from = GrDateEdit(date(date.today().year, 1, 1))
        self.date_from.setEnabled(False)
        self.date_from.setToolTip("Μόνο παραστατικά από αυτή την ημερομηνία")
        self.date_from.dateChanged.connect(lambda _: self._on_date_changed())
        second.addWidget(self.date_from)

        second.addWidget(QLabel("–"))
        self.date_to = GrDateEdit(date.today())
        self.date_to.setEnabled(False)
        self.date_to.setToolTip("Μόνο παραστατικά έως αυτή την ημερομηνία")
        self.date_to.dateChanged.connect(lambda _: self._on_date_changed())
        second.addWidget(self.date_to)
        rows.addLayout(second)
        root.addWidget(filters)

        # Ένδειξη ότι η προβολή είναι φιλτραρισμένη — η προεπιλογή δείχνει μόνο
        # τα αχαρακτήριστα και αυτό πρέπει να είναι προφανές.
        self.banner = QFrame()
        self.banner.setObjectName("banner")
        banner_box = QHBoxLayout(self.banner)
        banner_box.setContentsMargins(12, 7, 12, 7)
        self.banner_icon = QLabel()
        self.banner_icon.setPixmap(icon("info", CURRENT.accent, 16).pixmap(QSize(16, 16)))
        banner_box.addWidget(self.banner_icon)
        self.banner_text = QLabel("")
        self.banner_text.setStyleSheet(f"color:{CURRENT.accent}; font-weight:600;")
        banner_box.addWidget(self.banner_text)
        banner_box.addStretch()
        self.banner.setVisible(False)
        root.addWidget(self.banner)

        self.search = QLineEdit()
        self.search.setPlaceholderText(
            "Αναζήτηση επωνυμίας, ΑΦΜ, ΜΑΡΚ, σειράς, τύπου παραστατικού…"
        )
        self.search.setToolTip("Φιλτράρει όσα δείχνει ήδη ο πίνακας")
        # Καθυστέρηση πριν το ξαναγέμισμα: με μερικές χιλιάδες παραστατικά ο
        # πίνακας θέλει αισθητό χρόνο να χτιστεί, και ένα ξαναγέμισμα ανά
        # πλήκτρο πάγωνε την εφαρμογή όσο πληκτρολογούσε ο χρήστης. Τώρα
        # χτίζεται μία φορά, όταν σταματήσει να γράφει.
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(220)
        self._search_timer.timeout.connect(self._fill)
        self.search.textChanged.connect(lambda _: self._search_timer.start())
        root.addWidget(self.search)

        self.table = _DocTable()
        self.model = _DocModel(self)
        self.table.setModel(self.model)
        header = FilterHeader(_FILTERABLE_COLS, self.table)
        header.filterClicked.connect(self._open_col_filter)
        self.table.setHorizontalHeader(header)
        self.table.setHorizontalHeaderLabels([c[0] for c in _COLS])
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setSortingEnabled(True)
        setup_columns(self.table, _COLS, self._prefs, "documents")
        # Η στήλη «Τύπος» δείχνει πλέον και την ονομασία, όχι μόνο τον κωδικό.
        # Όποιος έχει ήδη χρησιμοποιήσει την εφαρμογή κουβαλά αποθηκευμένο πλάτος
        # 54px — δηλαδή θα έβλεπε «2.1 …» και θα νόμιζε ότι δεν άλλαξε τίποτα.
        # Το φαρδαίνουμε **μία φορά** και μόνο αν δεν το έχει ήδη φαρδύνει ο
        # ίδιος· από εκεί και πέρα το πλάτος είναι δικό του.
        if not self._prefs.value("documents/type_col_widened", False, type=bool):
            self._prefs.setValue("documents/type_col_widened", True)
            if self.table.columnWidth(_COL_TYPE) < _COLS[_COL_TYPE][1]:
                self.table.setColumnWidth(_COL_TYPE, _COLS[_COL_TYPE][1])
        self.table.doubleClicked.connect(self._on_double_click)
        self.table.cellClicked.connect(self._on_cell_clicked)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_context_menu)
        root.addWidget(self.table, 1)

        self.totals = QFrame()
        self.totals.setObjectName("card")
        row = QHBoxLayout(self.totals)
        row.setContentsMargins(14, 9, 14, 9)
        self._total_labels: dict[str, QLabel] = {}
        self._total_caption = QLabel("Παραστατικά")
        for key, caption in [
            ("count", "Παραστατικά"), ("net", "Καθαρή αξία"),
            ("vat", "ΦΠΑ"), ("gross", "Σύνολο"),
            ("withheld", "Παρακρατήσεις/Κρατήσεις"),
        ]:
            box = QVBoxLayout()
            cap = QLabel(caption)
            cap.setObjectName("statLabel")
            if key == "count":
                self._total_caption = cap
            val = QLabel("—")
            val.setStyleSheet("font-size:15px; font-weight:700;")
            box.addWidget(cap)
            box.addWidget(val)
            row.addLayout(box)
            row.addSpacing(22)
            self._total_labels[key] = val
            if key == "count":
                # Έντονο «μπαλόνι» με τα επιλεγμένα, ακριβώς δίπλα στο σύνολο των
                # παραστατικών — ώστε να ξεχωρίζει πόσα έχει τσεκάρει ο χρήστης.
                self._selected_badge = QLabel("")
                self._selected_badge.setVisible(False)
                row.addWidget(self._selected_badge)
                row.addSpacing(22)
        row.addStretch()
        root.addWidget(self.totals)

    def _combo(self, options: list[tuple[str, str]], width: int, tip: str) -> QComboBox:
        combo = QComboBox()
        combo.setFixedWidth(width)
        combo.setToolTip(tip)
        for key, label in options:
            combo.addItem(label, key)
        combo.currentIndexChanged.connect(lambda _: self.reload())
        return combo

    @property
    def _axis_combos(self) -> dict[str, QComboBox]:
        return {"kind": self.combo_kind, "status": self.combo_status,
                "cls": self.combo_cls}

    # ------------------------------------------------------------- δεδομένα
    def show_client(
        self,
        conn: sqlite3.Connection,
        vat: str,
        label: str,
        filter_key: str = DEFAULT_FILTER,
        *,
        supplier_vat: str = "",
        invoice_type: str = "",
    ) -> None:
        new_client = vat != self._vat
        self._conn = conn
        self._vat = vat
        self._label = label
        self._update_title()

        combos = [*self._axis_combos.values(), self.combo_supplier, self.combo_type]
        for widget in combos:
            widget.blockSignals(True)
        if new_client:
            self._load_filter_options()
            self.chk_dates.setChecked(False)
            self.search.clear()
            self._checked.clear()

        # Ένα κλικ σε πλακίδιο σημαίνει «δείξε μου αυτά»: οι άλλοι άξονες
        # μηδενίζονται, αλλιώς το αποτέλεσμα θα ήταν σιωπηλά κομμένο από ένα
        # φίλτρο που ο χρήστης είχε ξεχάσει ανοιχτό.
        for axis, combo in self._axis_combos.items():
            wanted = filter_key if _AXIS.get(filter_key) == axis else "all"
            combo.setCurrentIndex(max(combo.findData(wanted), 0))
        self._select_data(self.combo_supplier, supplier_vat)
        self._select_data(self.combo_type, invoice_type)
        for widget in combos:
            widget.blockSignals(False)
        # Πριν δείξουμε οτιδήποτε, συμφωνούν βάση και φάκελος: αλλιώς η πρώτη
        # εικόνα που βλέπει ο χρήστης μετά από μια λήψη μπορεί να λέει «Αναμονή»
        # για παραστατικά που είναι ήδη στον δίσκο του. Σιωπηλά — η αναφορά
        # ανήκει στο κουμπί «Ανανέωση», που το ζήτησε ρητά.
        self._reconcile_quietly()
        self.reload()

    def _update_title(self) -> None:
        text = f"{self._label}  ·  {self._vat}"
        if self._year:
            text += f"  ·  Χρήση {self._year}"
        self.title.setText(text)

    def set_year(self, year: int | None) -> None:
        """Αλλάζει τη χρήση: η προβολή δείχνει μόνο τα παραστατικά της.

        Το «Διάστημα» ακολουθεί τα όρια της χρήσης, ώστε όταν ενεργοποιηθεί να
        ξεκινά από κάτι λογικό και όχι από άλλο έτος.
        """
        if year == self._year:
            return
        self._year = year
        start, end = year_window(year) if year else (None, None)
        for edit, day in ((self.date_from, start), (self.date_to, end)):
            edit.blockSignals(True)
            # Το «Διάστημα» μένει μέσα στη χρήση που βλέπει ο χρήστης.
            edit.set_range(date(year, 1, 1) if year else None,
                           date(year, 12, 31) if year else None)
            if day:
                edit.set_gr(day.strftime("%d/%m/%Y"))
            edit.blockSignals(False)
        if self._vat:
            self._update_title()
            self.reload()

    @staticmethod
    def _select_data(combo: QComboBox, value: str) -> None:
        index = combo.findData(value) if value else 0
        combo.setCurrentIndex(index if index >= 0 else 0)

    def _load_filter_options(self) -> None:
        assert self._conn is not None
        self.combo_supplier.clear()
        self.combo_supplier.addItem("Όλοι", "")
        for vat, name, count in suppliers_of(self._conn, self._vat):
            text = f"{name or '—'} ({count})" if name else f"{vat} ({count})"
            self.combo_supplier.addItem(text, vat)

        self.combo_type.clear()
        self.combo_type.addItem("Όλοι", "")
        for itype, count in invoice_types_of(self._conn, self._vat):
            self.combo_type.addItem(f"{type_label(itype)} ({count})", itype)

    def _on_dates_toggled(self, enabled: bool) -> None:
        self.date_from.setEnabled(enabled)
        self.date_to.setEnabled(enabled)
        self.reload()

    def _on_date_changed(self) -> None:
        if self.chk_dates.isChecked():
            self.reload()

    def _clear_filters(self) -> None:
        for widget in [*self._axis_combos.values(), self.combo_supplier,
                       self.combo_type]:
            widget.blockSignals(True)
            widget.setCurrentIndex(0)
            widget.blockSignals(False)
        self.chk_dates.blockSignals(True)
        self.chk_dates.setChecked(False)
        self.date_from.setEnabled(False)
        self.date_to.setEnabled(False)
        self.chk_dates.blockSignals(False)
        self.search.clear()
        self._col_filters.clear()
        self.reload()

    def _active_keys(self) -> list[str]:
        return [
            combo.currentData()
            for combo in self._axis_combos.values()
            if (combo.currentData() or "all") != "all"
        ]

    def _any_filter_active(self) -> bool:
        """Υπάρχει έστω ένα ενεργό φίλτρο (άξονας, προμηθευτής, τύπος, διάστημα,
        αναζήτηση ή φίλτρο στήλης);"""
        if self._active_keys():
            return True
        if (self.combo_supplier.currentData() or "") or (
            self.combo_type.currentData() or ""
        ):
            return True
        if self.chk_dates.isChecked():
            return True
        if self.search.text().strip():
            return True
        return any(self._col_filters.values())

    def _update_clear_visibility(self) -> None:
        self.btn_clear.setVisible(self._any_filter_active())

    def _reconcile_quietly(self) -> int:
        """Έλεγχος φακέλου χωρίς μήνυμα — και χωρίς να ρίξει τη σελίδα.

        Ένα σφάλμα δίσκου (π.χ. δικτυακός φάκελος που δεν απαντά) δεν επιτρέπεται
        να εμποδίσει το άνοιγμα των Παραστατικών: χειρότερα δεδομένα είναι
        προτιμότερα από καθόλου σελίδα.
        """
        if self._conn is None or not self._vat:
            return 0
        from ..sync import reconcile_downloads

        try:
            fixed, _ = reconcile_downloads(self._conn, self._settings, self._vat)
        except Exception:  # noqa: BLE001
            log.warning("Ο έλεγχος φακέλου απέτυχε", exc_info=True)
            return 0
        return fixed

    def _refresh_clicked(self) -> None:
        """«Ανανέωση» = κοίτα τον φάκελο, όχι μόνο τη βάση.

        Η παλιά ανανέωση ξαναέτρεχε το ίδιο query: αν η βάση έλεγε «Αναμονή» για
        ένα PDF που ήδη βρισκόταν στον δίσκο, θα το έλεγε ξανά και ξανά. Τώρα
        πρώτα συμφωνούν βάση και φάκελος, και μετά ξαναγεμίζει ο πίνακας.
        """
        if self._conn is None or not self._vat:
            return
        from ..sync import reconcile_downloads

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            fixed, missing = reconcile_downloads(
                self._conn, self._settings, self._vat
            )
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(
                self, "Ανανέωση",
                f"Ο έλεγχος του φακέλου δεν ολοκληρώθηκε:\n{_busy_text(exc)}",
            )
            self.reload()
            return
        finally:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()
        self.reload()
        if fixed or missing:
            parts = []
            if fixed:
                parts.append(
                    f"{fixed} παραστατικά βρέθηκαν στον φάκελο και σημειώθηκαν "
                    "ως «Ελήφθη»."
                )
            if missing:
                parts.append(
                    f"{missing} παραστατικά είναι σημειωμένα ως «Ελήφθη» αλλά το "
                    "αρχείο τους δεν βρίσκεται πια στον φάκελο (μετακινήθηκε ή "
                    "διαγράφηκε). Δεν αλλάχθηκε τίποτα γι' αυτά."
                )
            QMessageBox.information(self, "Ανανέωση", "\n\n".join(parts))

    def reload(self) -> None:
        if self._conn is None or not self._vat:
            return
        use_dates = self.chk_dates.isChecked()
        keys = self._active_keys()
        self._rows = documents_for(
            self._conn, self._vat,
            keys[0] if keys else "all",
            extra_filters=keys[1:],
            supplier_vat=self.combo_supplier.currentData() or "",
            invoice_type=self.combo_type.currentData() or "",
            date_from=self.date_from.gr() if use_dates else "",
            date_to=self.date_to.gr() if use_dates else "",
            year=self._year,
        )
        self._update_banner()
        self._fill()

    def _update_banner(self) -> None:
        """Λέει ρητά ότι η προβολή δεν δείχνει τα πάντα.

        Η προεπιλογή είναι τα αχαρακτήριστα· χωρίς ένδειξη, ο χρήστης θα νόμιζε
        ότι λείπουν παραστατικά.
        """
        keys = self._active_keys()
        if not keys:
            self.banner.setVisible(False)
            return
        what = " + ".join(_LABELS.get(k, k) for k in keys)
        self.banner_text.setText(
            f"Η προβολή δείχνει μόνο: {what}.  Πατήστε «Καθαρισμός» για όλα."
        )
        self.banner.setVisible(True)

    def _search_haystack(self, r: sqlite3.Row) -> str:
        """Όλα τα πεδία μιας γραμμής σε ένα ενιαίο, πεζό κείμενο για αναζήτηση.

        Έτσι η αναζήτηση πιάνει ΚΑΘΕ στήλη: ΑΦΜ, σειρά, συναλλασσόμενο, τύπο,
        ημερομηνία (και στη μορφή ηη/μμ/εεεε), είδος, ποσά (και όπως εμφανίζονται
        και σε ακατέργαστη μορφή, ώστε «1234» να βρίσκει και «1.234,56»)."""
        keys = r.keys()
        parts = [
            r["mark"], r["series"] or "", r["aa"] or "",
            r["issuer_name"] or "", r["counter_name"] or "",
            r["issuer_vat"] or "", r["counter_vat"] or "",
            # Και ο κωδικός και η ονομασία: «2.1» και «υπηρεσι» βρίσκουν το ίδιο.
            r["invoice_type"] or "", type_name(r["invoice_type"]),
            r["issue_date"] or "", _gr_date(r["issue_date"]),
            self._kind_text(r).lower(),
            money(signed(r["net_value"], r["invoice_type"])),
            money(signed(r["vat_amount"], r["invoice_type"])),
            money(signed(r["total_value"], r["invoice_type"])),
            str(r["net_value"] or ""), str(r["vat_amount"] or ""),
            str(r["total_value"] or ""),
            money(_amount(r, "withheld_amount")) if _amount(r, "withheld_amount") else "",
            "παρακράτηση" if _amount(r, "withheld_amount") else "",
            self._fuel_text(r) if self._fuel_text(r) != "—" else "",
        ]
        if "print_date" in keys and r["print_date"]:
            parts.extend([r["print_date"], _gr_date(r["print_date"])])
        return " ".join(parts).lower()

    def _col_value(self, r: sqlite3.Row, col: int) -> str:
        """Η εμφανιζόμενη τιμή μιας γραμμής σε μια φιλτραρίσιμη στήλη — ίδια με
        αυτήν που δείχνει ο πίνακας, ώστε τα φίλτρα στήλης να ταιριάζουν οπτικά."""
        # Ο «άλλος» κρίνεται από τον εκδότη· το έσοδο/έξοδο από τον τύπο (μια
        # μισθοδοσία την εκδίδει ο πελάτης, αλλά είναι έξοδο).
        is_income = r["issuer_vat"] == self._vat
        if col == _COL_DATE:
            return _gr_date(r["issue_date"])
        if col == _COL_KIND:
            return self._kind_text(r)
        if col == _COL_TYPE:
            return type_label(r["invoice_type"])
        if col == _COL_PARTY:
            return (r["counter_name"] if is_income else r["issuer_name"]) or "—"
        if col == _COL_VATNO:
            return (r["counter_vat"] if is_income else r["issuer_vat"]) or "—"
        if col == _COL_SERIES:
            return r["series"] or "—"
        if col == _COL_AA:
            return r["aa"] or "—"
        if col == _COL_FUEL:
            return self._fuel_text(r)
        if col in (_COL_NET, _COL_VAT, _COL_GROSS):
            field = {_COL_NET: "net_value", _COL_VAT: "vat_amount",
                     _COL_GROSS: "total_value"}[col]
            return money(signed(r[field], r["invoice_type"]))
        if col == _COL_CLS:
            return CLASSIFICATION_LABELS_EL[
                Classification(r["classification"] or "unknown")
            ]
        if col == _COL_STATUS:
            return _STATUS_SHORT[DocStatus(r["status"])]
        if col == _COL_PRINTED:
            pd = r["print_date"] if "print_date" in r.keys() else ""
            return _gr_date(pd) if pd else "—"
        if col == _COL_WITHHELD:
            # Ίδιο κείμενο με το κελί: «—» = χωρίς παρακράτηση, ώστε με ένα
            # ξετσεκάρισμα να μένουν μόνο όσα έχουν.
            amount = _amount(r, "withheld_amount") + _amount(r, "deductions_amount")
            return money(signed(amount, r["invoice_type"])) if amount else "—"
        return ""

    @staticmethod
    def _fuel_text(r: sqlite3.Row) -> str:
        codes = r["fuel_codes"] if "fuel_codes" in r.keys() else ""
        return fuel_label(codes) or "—"

    def _kind(self, r: sqlite3.Row) -> str:
        return doc_kind(r["issuer_vat"], self._vat, r["invoice_type"],
                        r["self_pricing"] if "self_pricing" in r.keys() else 0)

    def _kind_text(self, r: sqlite3.Row) -> str:
        return {"income": "Έσοδο", "expense": "Έξοδο"}.get(self._kind(r), "—")

    def _filtered_rows(self, skip_col: int | None = None) -> list[sqlite3.Row]:
        """Οι γραμμές μετά την αναζήτηση και τα φίλτρα στήλης (εκτός από της
        ``skip_col``). Τα γενικά φίλτρα (κουτιά, ημερομηνίες) έχουν ήδη
        περιορίσει το ``self._rows``."""
        needle = self.search.text().strip().lower()
        rows = self._rows
        if needle:
            rows = [r for r in rows if needle in self._search_haystack(r)]
        # Φίλτρα στήλης (Excel-style): κρατάμε μόνο τις γραμμές που η τιμή τους σε
        # κάθε φιλτραρισμένη στήλη ανήκει στις επιλεγμένες.
        for col, allowed in self._col_filters.items():
            if allowed and col != skip_col:
                rows = [r for r in rows if self._col_value(r, col) in allowed]
        return list(rows)

    def _distinct_col_values(self, col: int) -> list[str]:
        """Οι μοναδικές τιμές μιας στήλης για τη λίστα του γρήγορου φίλτρου.

        Όπως στο Excel, η λίστα ακολουθεί τα ενεργά φίλτρα — γενικά, αναζήτηση
        και τα φίλτρα των ΑΛΛΩΝ στηλών: δεν προσφέρει τιμές που θα άδειαζαν τον
        πίνακα. Το δικό της φίλτρο δεν μετρά, για να μπορεί κανείς να
        ξανατσεκάρει ό,τι έβγαλε."""
        values = {self._col_value(r, col) for r in self._filtered_rows(skip_col=col)}
        if col in _MONEY_COLS:
            # Ποσά: αριθμητικά, όχι αλφαβητικά («200,00» πριν από «1.240,00»).
            return sorted(values, key=_money_key)
        if col == _COL_AA:
            return sorted(values, key=_aa_key)
        return sorted(values)

    def _open_col_filter(self, col: int) -> None:
        """Ανοίγει το ενσωματωμένο γρήγορο φίλτρο κάτω από την κεφαλίδα."""
        from .table_filter import open_filter_popup

        values = self._distinct_col_values(col)
        selected = self._col_filters.get(col) or set(values)

        def apply(chosen: set[str]) -> None:
            if not chosen or chosen >= set(values):
                self._col_filters.pop(col, None)  # όλα επιλεγμένα = χωρίς φίλτρο
            else:
                self._col_filters[col] = chosen
            self._fill()

        open_filter_popup(
            self.table.horizontalHeader(), col, _COLS[col][0] or "Στήλη",
            values, selected, apply,
        )

    def _fill(self) -> None:
        rows = self._filtered_rows()

        net = vat_sum = gross = withheld_sum = 0.0
        uncounted = 0
        for r in rows:
            # Δελτία αποστολής και αυτοπαραδόσεις: στη λίστα, όχι στα σύνολα —
            # ίδια με την ανάλυση.
            if not counts_in_totals(r["invoice_type"]):
                uncounted += 1
                continue
            withheld = _amount(r, "withheld_amount")
            deductions = _amount(r, "deductions_amount")
            # Πιστωτικά ΑΦΑΙΡΟΥΝΤΑΙ: η myDATA τα δίνει με θετικά ποσά.
            withheld_sum += signed(withheld + deductions, r["invoice_type"])
            net += signed(r["net_value"], r["invoice_type"])
            vat_sum += signed(r["vat_amount"], r["invoice_type"])
            gross += signed(r["total_value"], r["invoice_type"])
            # Ίδια σύνολα με την ανάλυση: η αξία πώλησης παγίου (E3_880) δεν
            # είναι έσοδο — μετρά μόνο το κέρδος (E3_566).
            asset = _amount(r, "asset_sale_amount")
            if asset and self._kind(r) == "income":
                net -= asset
                gross -= asset

        # Η ταξινόμηση που διάλεξε ο χρήστης (κλικ σε κεφαλίδα) επιβιώνει κάθε
        # ξαναγέμισμα· αλλιώς τα νεότερα πρώτα.
        header = self.table.horizontalHeader()
        if getattr(self.table, "_sort_chosen", False) and header.sortIndicatorSection() >= 0:
            self._sort_rows(rows, header.sortIndicatorSection(), header.sortIndicatorOrder())
        else:
            self._sort_rows(rows, _COL_DATE, Qt.SortOrder.DescendingOrder)
        self.model.set_rows(rows)
        self._shown = rows
        self._total_labels["count"].setText(
            f"{len(rows) - uncounted} (+{uncounted} χωρίς αξία)" if uncounted
            else str(len(rows))
        )
        self._total_labels["count"].setToolTip(
            f"{uncounted} δελτία αποστολής / αυτοπαραδόσεις εμφανίζονται στη "
            "λίστα αλλά δεν μετρούν στα σύνολα." if uncounted else ""
        )
        self._total_labels["net"].setText(f"{money(net)} €")
        self._total_labels["vat"].setText(f"{money(vat_sum)} €")
        self._total_labels["gross"].setText(f"{money(gross)} €")
        self._total_labels["withheld"].setText(f"{money(withheld_sum)} €")
        self._update_totals_caption()
        self._update_clear_visibility()
        if isinstance(header, FilterHeader):
            header.set_active({c for c, v in self._col_filters.items() if v})

    def _sort_key(self, col: int):
        """Το κλειδί ταξινόμησης μιας στήλης — ίδιο με αυτό που «βλέπει» ο χρήστης:
        ημερομηνίες χρονολογικά, ποσά αριθμητικά με το πρόσημο που φαίνεται,
        τύποι κατά τη σειρά του Παραρτήματος."""
        if col == _COL_DATE:
            return lambda r: r["issue_date"] or ""
        if col == _COL_TYPE:
            return lambda r: _type_sort_key(r["invoice_type"])
        if col == _COL_PRINTED:
            return lambda r: (r["print_date"] if "print_date" in r.keys() else "") or ""
        if col in (_COL_NET, _COL_VAT, _COL_GROSS):
            field = {_COL_NET: "net_value", _COL_VAT: "vat_amount",
                     _COL_GROSS: "total_value"}[col]
            return lambda r: signed(r[field] or 0.0, r["invoice_type"])
        if col == _COL_WITHHELD:
            return lambda r: signed(
                _amount(r, "withheld_amount") + _amount(r, "deductions_amount"),
                r["invoice_type"],
            )
        if col == _COL_CHECK:
            return lambda r: r["mark"] in self._checked
        if col == _COL_SERIES:
            return lambda r: r["series"] or "—"
        if col == _COL_AA:
            return lambda r: _aa_key(r["aa"])
        if col in _FILTERABLE_COLS:
            return lambda r: self._col_value(r, col)
        return lambda r: 0

    def _sort_rows(self, rows: list[sqlite3.Row], col: int, order) -> None:
        rows.sort(key=self._sort_key(col),
                  reverse=order == Qt.SortOrder.DescendingOrder)

    def _row_cells(self, r: sqlite3.Row) -> dict[int, tuple]:
        """Τα κελιά ΜΙΑΣ γραμμής: {στήλη: (κείμενο, κλειδί ταξινόμησης, χρώμα,
        tooltip, στοίχιση, εικονίδιο, ενέργεια)}. Καλείται μόνο για όσες
        γραμμές εμφανίζονται."""
        withheld = _amount(r, "withheld_amount")
        deductions = _amount(r, "deductions_amount")
        is_income = r["issuer_vat"] == self._vat   # για τον «άλλο»
        kind = self._kind(r)
        counting = counts_in_totals(r["invoice_type"])
        other_vat = r["counter_vat"] if is_income else r["issuer_vat"]
        other_name = r["counter_name"] if is_income else r["issuer_name"]
        status = DocStatus(r["status"])
        cls = Classification(r["classification"] or "unknown")

        # Για παραστατικά με σφάλμα δείχνουμε τον σύνδεσμο του παρόχου στο
        # tooltip, ώστε ο χρήστης να τον δει (και με δεξί κλικ να τον
        # αντιγράψει/ανοίξει και να κάνει ο ίδιος inspect).
        url = r["downloading_invoice_url"] or ""
        is_error = status in (
            DocStatus.FAILED_RETRYABLE, DocStatus.FAILED_PERMANENT
        )
        tip = f"ΜΑΡΚ {r['mark']}"
        if is_error and url:
            tip += (
                "\nΣφάλμα λήψης — σύνδεσμος παρόχου "
                f"(δεξί κλικ → Αντιγραφή/Άνοιγμα):\n{url}"
            )

        printed_iso = (r["print_date"] if "print_date" in r.keys() else "") or ""
        texts = {
            _COL_DATE: _gr_date(r["issue_date"]),
            _COL_KIND: self._kind_text(r),
            _COL_TYPE: type_label(r["invoice_type"]),
            4: other_name or "—", 5: other_vat or "—",
            6: r["series"] or "—", 7: r["aa"] or "—",
            _COL_FUEL: self._fuel_text(r),
            _COL_NET: money(signed(r["net_value"], r["invoice_type"])),
            _COL_VAT: money(signed(r["vat_amount"], r["invoice_type"])),
            _COL_GROSS: money(signed(r["total_value"], r["invoice_type"])),
            _COL_WITHHELD: money(signed(withheld + deductions, r["invoice_type"]))
            if withheld or deductions else "—",
            _COL_CLS: CLASSIFICATION_LABELS_EL[cls],
            _COL_STATUS: _STATUS_SHORT[status],
            _COL_PRINTED: _gr_date(printed_iso) if printed_iso else "—",
        }
        colors = {
            _COL_KIND: {"income": CURRENT.ok, "expense": CURRENT.warn}.get(kind, CURRENT.muted),
            _COL_CLS: _cls_color(cls),
            _COL_STATUS: _status_color(status),
            _COL_PRINTED: CURRENT.ok if printed_iso else "",
        }
        cells: dict[int, tuple] = {_COL_CHECK: ("", None, "", tip, None, None, None)}
        for col, text in texts.items():
            align = _RIGHT if col in (_COL_NET, _COL_VAT, _COL_GROSS, _COL_WITHHELD) else None
            cell_tip = tip
            color = colors.get(col, "")
            asset = _amount(r, "asset_sale_amount")
            if col in (_COL_NET, _COL_VAT, _COL_GROSS) and not counting:
                color = CURRENT.muted
                cell_tip = (
                    "Δελτίο αποστολής / αυτοπαράδοση — δεν μετρά στα σύνολα.\n" + tip
                )
            elif col in (_COL_NET, _COL_GROSS) and asset and kind == "income":
                cell_tip = (
                    f"Πώληση παγίου (E3_880): {money(asset)} € — δεν μετρά στα "
                    "έσοδα· μετρά μόνο το κέρδος (E3_566).\n" + tip
                )
            if col == _COL_WITHHELD and (withheld or deductions):
                cell_tip = (
                    f"Παρακρατούμενοι φόροι: {money(withheld)} €\n"
                    f"Κρατήσεις: {money(deductions)} €\n{tip}"
                )
                if cls is Classification.UNCLASSIFIED and withheld:
                    color = CURRENT.warn
            cells[col] = (text, None, color, cell_tip, align, None, None)
        cells[_COL_OPEN] = self._open_cell(r)
        return cells

    def _update_totals_caption(self) -> None:
        picked = len(self._checked)
        # Η λεζάντα μένει σταθερή· τα επιλεγμένα φαίνονται στο χρωματιστό μπαλόνι
        # δίπλα στο σύνολο, ώστε να τα προσέχει αμέσως ο χρήστης.
        self._total_caption.setText("Παραστατικά")
        if picked:
            self._selected_badge.setText(f"✓ {picked} επιλεγμένα")
            self._selected_badge.setStyleSheet(
                f"background:{CURRENT.accent}; color:{CURRENT.on_accent};"
                "border-radius:11px; padding:3px 12px; font-weight:700;"
            )
            self._selected_badge.setVisible(True)
        else:
            self._selected_badge.setVisible(False)

    def _mark_at_row(self, table_row: int) -> str | None:
        rows = self.model.rows
        return rows[table_row]["mark"] if 0 <= table_row < len(rows) else None

    def _row_by_mark(self, mark: str) -> sqlite3.Row | None:
        for r in self.model.rows:
            if r["mark"] == mark:
                return r
        for r in self._rows:
            if r["mark"] == mark:
                return r
        return None

    #: Καταστάσεις που το διπλό κλικ ξαναπροσπαθεί να κατεβάσει επιτόπου.
    _RETRY_ON_DOUBLE_CLICK = (
        DocStatus.PENDING,
        DocStatus.FAILED_RETRYABLE,
        DocStatus.FAILED_PERMANENT,
    )

    def _current_status(self, row: sqlite3.Row) -> DocStatus | None:
        """Η ΤΩΡΙΝΗ κατάσταση από τη βάση — όχι η (πιθανόν παλιά) του πίνακα.

        Χωρίς αυτό, μετά από μια λήψη που δεν έχει ακόμη ανανεώσει τον πίνακα, το
        διπλό κλικ θα έκρινε με βάση παλιά «αναμονή» και θα ξανακατέβαζε άσκοπα —
        ή θα άνοιγε browser για κάτι ήδη κατεβασμένο.
        """
        if self._conn is None:
            return None
        cur = self._conn.execute(
            "SELECT status FROM documents WHERE client_id=? AND mark=?",
            (row["client_id"], row["mark"]),
        ).fetchone()
        if cur is None:
            return None
        try:
            return DocStatus(cur["status"])
        except ValueError:
            return None

    def _table_context_menu(self, pos) -> None:
        """Δεξί κλικ σε παραστατικό: ο σύνδεσμος του παρόχου, **και** οι
        ενέργειες του κελιού (αντιγραφή τιμής, φίλτρο με αυτή την τιμή)."""
        from .table_filter import cell_menu_actions

        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        menu = QMenu(self.table)
        mark = self._mark_at_row(index.row())
        row = self._row_by_mark(mark) if mark else None
        url = (row["downloading_invoice_url"] or "") if row is not None else ""
        if url:
            menu.addAction("Αντιγραφή συνδέσμου παρόχου").triggered.connect(
                lambda _=False, u=url: QApplication.clipboard().setText(u)
            )
            menu.addAction("Άνοιγμα συνδέσμου στον browser").triggered.connect(
                lambda _=False, u=url: QDesktopServices.openUrl(QUrl(u))
            )
        cell_menu_actions(menu, self.table, pos, _ColFilterBridge(self))
        if menu.actions():
            menu.exec(self.table.viewport().mapToGlobal(pos))

    def _on_double_click(self, index) -> None:
        """Διπλό κλικ: αν η γραμμή εκκρεμεί ή απέτυχε, κατεβάζει το παραστατικό
        επιτόπου· αλλιώς αλλάζει την επιλογή (checkbox), όπως πάντα."""
        mark = self._mark_at_row(index.row())
        row = self._row_by_mark(mark) if mark else None
        if row is not None and self._current_status(row) in self._RETRY_ON_DOUBLE_CLICK:
            self._download_pending_row(row)
            return
        self._toggle_current()

    def _download_pending_row(self, row: sqlite3.Row) -> None:
        """Άμεση λήψη μιας γραμμής «σε αναμονή» από τον πάροχο.

        Αν ο πάροχος δίνει PDF, αρχειοθετείται επιτόπου· αν το δείχνει μόνο
        online, ανοίγει η καθοδηγούμενη λήψη μέσω browser για τη γραμμή.
        """
        if self._conn is None:
            return
        from ..sync import download_single

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            status, message = download_single(self._conn, self._settings, row)
        except Exception as exc:  # noqa: BLE001
            # Το PDF μπορεί να έχει ήδη γραφτεί στον δίσκο και να απέτυχε μόνο
            # η σημείωση στη βάση (π.χ. απασχολημένη από λήψη που τρέχει). Ο
            # έλεγχος φακέλου θα το βρει· η λίστα όμως ανανεώνεται ΠΑΝΤΑ.
            status, message = None, _busy_text(exc)
        finally:
            QApplication.restoreOverrideCursor()

        if status == DocStatus.VIEWER_ONLY:
            # Δεν υπάρχει PDF παρόχου — συνέχισε τη λήψη μέσω του browser.
            self._download_online_row(row)
            return
        try:
            if status is None:
                self._reconcile_quietly()
        finally:
            self.reload()
        if status not in (DocStatus.DOWNLOADED,):
            QMessageBox.warning(self, "Λήψη παραστατικού", message)

    def _toggle_current(self) -> None:
        """Διπλό κλικ οπουδήποτε στη γραμμή αλλάζει το checkbox."""
        selected = self.table.selectionModel().selectedIndexes()
        for row in {i.row() for i in selected}:
            mark = self._mark_at_row(row)
            if mark is None:
                continue
            if mark in self._checked:
                self._checked.discard(mark)
            else:
                self._checked.add(mark)
        self.model.checks_changed()
        self._update_totals_caption()

    def _check_all(self, value: bool) -> None:
        for r in self.model.rows:
            if value:
                self._checked.add(r["mark"])
            else:
                self._checked.discard(r["mark"])
        self.model.checks_changed()
        self._update_totals_caption()

    # ---------------------------------------------------------- αρχεία
    def _selected_rows(self) -> list[sqlite3.Row]:
        """Τα επιλεγμένα (checked) παραστατικά — ανεξάρτητα από ενεργά φίλτρα.

        Παίρνονται απευθείας από τη βάση κατά MARK, ώστε ένα φίλτρο αναζήτησης/
        είδους που κρύβει κάποια επιλεγμένα να μην τα αφήνει έξω από την ενέργεια.
        """
        if not self._checked or self._conn is None:
            return []
        from ..reports import documents_by_marks

        return documents_by_marks(self._conn, self._vat, sorted(self._checked))

    def _offer_pending_download(
        self, rows: list[sqlite3.Row], title: str
    ) -> tuple[list[sqlite3.Row], bool] | None:
        """Όσα επιλεγμένα είναι ακόμη «σε αναμονή»: λήψη τώρα ή συνέχεια χωρίς.

        Με την «Έξυπνη λήψη» κατεβαίνουν μόνο τα αχαρακτήριστα έξοδα· τα
        υπόλοιπα μένουν σε αναμονή. Αν ο χρήστης τα επιλέξει μαζί με όσα έχουν
        PDF, η εκτύπωση/εξαγωγή θα τα άφηνε έξω και το πλήθος δεν θα ήταν αυτό
        που διάλεξε. Επιστρέφει (γραμμές, «ο χρήστης ήδη απάντησε για τα χωρίς
        PDF») ή None για ακύρωση.
        """
        from ..sync import downloadable_now

        pending = downloadable_now(rows)
        if not pending:
            return rows, False
        have = sum(1 for r in rows if r["local_path"])
        rest = len(rows) - have - len(pending)
        text = (
            f"Από τα {len(rows)} επιλεγμένα παραστατικά, {have} έχουν PDF.\n\n"
            f"{len(pending)} είναι <b>σε αναμονή</b>: δεν έχουν κατέβει ακόμη "
            "(π.χ. έμειναν εκτός της «Έξυπνης λήψης») και θα έλειπαν."
        ).replace("\n", "<br>")
        if rest > 0:
            text += f"<br>{rest} δεν έχουν PDF παρόχου."
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(text)
        fetch = box.addButton(
            f"Λήψη των {len(pending)} και συνέχεια", QMessageBox.ButtonRole.AcceptRole
        )
        fetch.setObjectName("fetchPending")
        without = box.addButton("Συνέχεια χωρίς αυτά", QMessageBox.ButtonRole.NoRole)
        without.setObjectName("skipPending")
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(fetch)
        box.exec()
        clicked = box.clickedButton()
        if clicked is without:
            return rows, True
        if clicked is not fetch:
            return None
        self._download_rows_now(pending)
        return self._selected_rows(), False

    def _download_rows_now(self, rows: list[sqlite3.Row]) -> tuple[int, int]:
        """Τρέχει τη λήψη σε δικό της νήμα, με μπάρα και «Ακύρωση»· περιμένει."""
        from PySide6.QtCore import QEventLoop, QObject, QThread, Slot
        from PySide6.QtWidgets import QProgressDialog

        from .workers import RowsDownloadWorker

        total = len(rows)
        dialog = QProgressDialog("Λήψη παραστατικών σε αναμονή…", "Ακύρωση", 0, total, self)
        dialog.setWindowTitle("Λήψη παραστατικών")
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.setMinimumWidth(460)
        loop = QEventLoop(self)
        result = {"saved": 0, "left": total, "error": ""}

        class _Relay(QObject):
            """Ζει στο νήμα του GUI: τα signals του worker φτάνουν εδώ queued."""

            @Slot(str)
            def message(self, text: str) -> None:
                dialog.setLabelText(text.strip())

            @Slot(int, int)
            def progress(self, done: int, all_: int) -> None:
                dialog.setMaximum(max(all_, 1))
                dialog.setValue(done)

            @Slot(int, int)
            def finished(self, saved: int, left: int) -> None:
                result.update(saved=saved, left=left)
                loop.quit()

            @Slot(str)
            def failed(self, error: str) -> None:
                result["error"] = error
                loop.quit()

        relay = _Relay(self)
        thread = QThread(self)
        worker = RowsDownloadWorker(self._vat, [r["mark"] for r in rows])
        worker.moveToThread(thread)
        worker.message.connect(relay.message)
        worker.progress.connect(relay.progress)
        worker.finished.connect(relay.finished)
        worker.failed.connect(relay.failed)
        dialog.canceled.connect(worker.cancel)
        thread.started.connect(worker.run)
        thread.start()
        dialog.show()
        loop.exec()
        thread.quit()
        thread.wait()
        worker.deleteLater()
        thread.deleteLater()
        relay.deleteLater()
        dialog.close()
        dialog.deleteLater()
        self.reload()
        if result["error"]:
            QMessageBox.warning(
                self, "Λήψη παραστατικών",
                "Η λήψη δεν ολοκληρώθηκε:\n\n" + result["error"].split("\n\n")[0],
            )
        return int(result["saved"]), int(result["left"])

    def _export_zip(self) -> None:
        rows = self._selected_rows()
        if not rows:
            QMessageBox.information(
                self, "Εξαγωγή σε ZIP",
                "Δεν έχετε επιλέξει παραστατικά.\n\n"
                "Τσεκάρετε τα παραστατικά που θέλετε στο ZIP "
                "(ή πατήστε «Επιλογή όλων»).",
            )
            return
        offered = self._offer_pending_download(rows, "Εξαγωγή σε ZIP")
        if offered is None:
            return
        rows = offered[0]

        # Για όσα δεν έχει δώσει PDF ο πάροχος υπάρχει το XML της ΑΑΔΕ. Άλλοι το
        # θέλουν (έχει εκδότη και αξίες), άλλοι στέλνουν το ZIP σε πελάτη και δεν
        # θέλουν να εξηγούν τι είναι το XML — ας το πει ο χρήστης.
        include_without_pdf = True
        without = count_without_pdf(rows)
        if without:
            answer = QMessageBox.question(
                self, "Παραστατικά χωρίς PDF",
                f"{without} από τα επιλεγμένα δεν έχουν PDF παρόχου.\n\n"
                "Να μπουν στο ZIP με το XML της ΑΑΔΕ;\n\n"
                "«Ναι» — μπαίνουν ως .xml\n"
                "«Όχι» — μπαίνουν μόνο τα PDF",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Yes,
            )
            if answer == QMessageBox.StandardButton.Cancel:
                return
            include_without_pdf = answer == QMessageBox.StandardButton.Yes

        packable = [
            r for r in rows
            if r["local_path"] or (include_without_pdf and r["xml_path"])
        ]
        if not packable:
            QMessageBox.information(
                self, "Εξαγωγή",
                "Κανένα από τα επιλεγμένα παραστατικά δεν έχει αρχείο.",
            )
            return

        safe = "".join(c for c in self._label if c.isalnum() or c in " -_")[:40].strip()
        # Προτεινόμενο όνομα: «<ΑΦΜ> <ΕΠΩΝΥΜΙΑ> ΠΑΡΑΣΤΑΤΙΚΑ.zip» — ολόκληρο με
        # κεφαλαία ελληνικά (χωρίς τόνους, όπως γράφονται τα ονόματα σε κεφαλαία),
        # όπως τα ονομάζει ο λογιστής.
        name = " ".join(p for p in (self._vat, _gr_upper(safe), "ΠΑΡΑΣΤΑΤΙΚΑ") if p)
        default = self._settings.data_dir / f"{name}.zip"
        path, _ = QFileDialog.getSaveFileName(
            self, f"Εξαγωγή {len(packable)} αρχείων σε ZIP", str(default), "ZIP (*.zip)"
        )
        if not path:
            return

        added, missing = export_zip(
            rows, self._settings.storage_root, Path(path),
            include_without_pdf=include_without_pdf,
        )
        note = f"\n\n{missing} παραστατικά δεν μπήκαν (χωρίς αρχείο)." if missing else ""
        QMessageBox.information(
            self, "Η εξαγωγή ολοκληρώθηκε",
            f"{added} αρχεία -> {Path(path).name}{note}",
        )

    def _print_selected(self) -> None:
        """Μαζική εκτύπωση των PDF των επιλεγμένων παραστατικών. Τυπώνονται μόνο
        όσα έχουν κατεβασμένο PDF — το XML της ΑΑΔΕ δεν έχει νόημα στον
        εκτυπωτή."""
        rows = self._selected_rows()
        if not rows:
            QMessageBox.information(
                self, "Μαζική εκτύπωση",
                "Δεν έχετε επιλέξει παραστατικά.\n\n"
                "Τσεκάρετε τα παραστατικά που θέλετε να τυπώσετε "
                "(ή πατήστε «Επιλογή όλων»).",
            )
            return
        offered = self._offer_pending_download(rows, "Μαζική εκτύπωση")
        if offered is None:
            return
        rows, already_asked = offered

        paths: list[Path] = []
        printed_marks: list[str] = []
        printed_cid = rows[0]["client_id"]
        for r in rows:
            if r["local_path"]:
                candidate = self._settings.storage_root / r["local_path"]
                if candidate.exists():
                    paths.append(candidate)
                    printed_marks.append(r["mark"])
        if not paths:
            QMessageBox.information(
                self, "Εκτύπωση",
                "Κανένα από τα επιλεγμένα παραστατικά δεν έχει κατεβασμένο PDF.\n\n"
                "Η μαζική εκτύπωση αφορά μόνο τα PDF — τα «μόνο online» ανοίγουν "
                "στον πάροχο και τυπώνονται από εκεί.",
            )
            return

        without = len(rows) - len(paths)
        if without and not already_asked:
            answer = QMessageBox.question(
                self, "Εκτύπωση",
                f"{len(paths)} παραστατικά έχουν PDF και θα τυπωθούν.\n"
                f"{without} δεν έχουν PDF και θα παραλειφθούν.\n\nΣυνέχεια;",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        # Το import είναι τοπικό: το QtPdf φορτώνεται μόνο όταν πραγματικά
        # τυπώνει κάποιος, όχι σε κάθε άνοιγμα της λίστας παραστατικών.
        from .printing import print_pdfs

        # Ανοίγει προεπισκόπηση· η εκτύπωση γίνεται από εκεί. Δεν δείχνουμε
        # μήνυμα «στάλθηκε» — το preview είναι η ίδια η επιβεβαίωση. Όταν ο
        # χρήστης πατήσει «Εκτύπωση», σημειώνουμε την ημερομηνία εκτύπωσης.
        def _record_print() -> None:
            if self._conn is None:
                return
            from datetime import date

            repo.mark_printed(
                self._conn, printed_cid, printed_marks, date.today().isoformat()
            )
            self.reload()

        prepared, failed = print_pdfs(paths, self, on_print=_record_print)
        if failed and not prepared:
            QMessageBox.warning(
                self, "Εκτύπωση",
                "Κανένα από τα επιλεγμένα PDF δεν μπόρεσε να διαβαστεί.",
            )

    def _open_cell(self, row: sqlite3.Row) -> tuple:
        """Το κελί «άνοιγμα» — εικονίδιο σε κελί, όχι κουμπί-widget.

        Ήταν `QWidget` με layout και `QPushButton` μέσα, δηλαδή **δύο widgets
        ανά γραμμή**: σε πελάτη με 8.000 παραστατικά έτρωγαν περίπου τρία
        δευτερόλεπτα σε κάθε γέμισμα. Ένα κελί με εικονίδιο κάνει την ίδια
        δουλειά με το κλικ (δείτε `_on_cell_clicked`). Ο έλεγχος «υπάρχει το
        αρχείο;» γίνεται μόνο για όσες γραμμές εμφανίζονται.
        """
        path = row["local_path"] or row["xml_path"]
        online_url = (
            row["downloading_invoice_url"]
            if row["status"] == DocStatus.VIEWER_ONLY.value else ""
        )
        if path and self.model.has_file(row):
            is_pdf = bool(row["local_path"])
            return ("", None, "", "Άνοιγμα του PDF" if is_pdf
                    else "Άνοιγμα του XML (δεν υπάρχει PDF παρόχου)", _CENTER,
                    icon("pdf" if is_pdf else "csv",
                         CURRENT.ok if is_pdf else CURRENT.muted), "open")
        if online_url:
            # Μόνο online: καθοδηγούμενη λήψη μέσω του browser, με αυτόματη
            # αρχειοθέτηση — ίδια ροή/αποθήκευση με το popup «Λήψη μόνο-online».
            return ("", None, "",
                    "Λήψη μόνο-online μέσω του browser σας (αποθηκεύεται αυτόματα)",
                    _CENTER, icon("link", CURRENT.accent), "online")
        return ("", None, "", "Δεν υπάρχει αρχείο για αυτό το παραστατικό", _CENTER,
                icon("cancel", CURRENT.muted), None)

    def _on_cell_clicked(self, table_row: int, col: int) -> None:
        """Ένα κλικ στη στήλη ανοίγματος κάνει ό,τι έκανε το παλιό κουμπί."""
        if col != _COL_OPEN:
            return
        action = self.model.index(table_row, col).data(_ACT_ROLE)
        mark = self._mark_at_row(table_row)
        row = self._row_by_mark(mark) if mark else None
        if row is None:
            return
        if action == "open":
            self._open(row["local_path"] or row["xml_path"])
        elif action == "online":
            self._download_online_row(row)

    def _download_online_row(self, row: sqlite3.Row) -> None:
        """Λήψη ενός «μόνο online» παραστατικού μέσω του browser (όπως το popup).

        Η γραμμή προέρχεται από `documents_for` που πλέον έχει `client_label` —
        ό,τι χρειάζεται ο διάλογος για την αρχειοθέτηση (`save_online_only_pdf`).
        """
        if self._conn is None:
            return
        from .online_only import OnlineOnlyDialog

        dialog = OnlineOnlyDialog(self._conn, self._settings, [row], self)
        dialog.exec()
        if dialog.changed:
            self.reload()

    def restyle(self) -> None:
        """Μετά από αλλαγή θέματος: εικονίδια και χρώματα κελιών."""
        self.btn_back.setIcon(icon("back", CURRENT.muted))
        self.btn_refresh.setIcon(icon("refresh", CURRENT.muted))
        self.btn_zip.setIcon(icon("backup", CURRENT.muted))
        self.btn_print.setIcon(icon("pdf", CURRENT.muted))
        self.btn_clear.setIcon(icon("cancel", CURRENT.bad))
        self.title_icon.setPixmap(icon("pdf", CURRENT.accent, 22).pixmap(QSize(22, 22)))
        self.banner_icon.setPixmap(
            icon("info", CURRENT.accent, 16).pixmap(QSize(16, 16))
        )
        self.banner_text.setStyleSheet(f"color:{CURRENT.accent}; font-weight:600;")
        self._fill()

    def _open(self, relative: str) -> None:
        target = self._settings.storage_root / relative
        if not target.exists():
            return
        if os.name == "nt":
            os.startfile(target)  # noqa: S606
        else:
            subprocess.Popen(["xdg-open", str(target)])


def _busy_text(exc: Exception) -> str:
    """Το «database is locked» στη γλώσσα του χρήστη."""
    if isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc).lower():
        return (
            "Η βάση είναι απασχολημένη αυτή τη στιγμή — πιθανότατα τρέχει λήψη "
            "(εδώ ή σε άλλον υπολογιστή). Δοκιμάστε ξανά σε λίγα δευτερόλεπτα."
        )
    return str(exc)


def _aa_key(text: str) -> tuple:
    """Α/Α αριθμητικά («9» πριν από «10»)· με γράμματα, κατά κείμενο μετά."""
    digits = "".join(ch for ch in text or "" if ch.isdigit())
    return (0, int(digits), text) if digits and digits == text else (1, 0, text or "")


def _money_key(text: str) -> float:
    """«1.240,00» -> 1240.0· το «—» πρώτο."""
    try:
        return float(text.replace(".", "").replace(",", "."))
    except ValueError:
        return float("-inf")


def _amount(r: sqlite3.Row, column: str) -> float:
    """Ποσό που μπορεί να λείπει από γραμμή παλιού σχήματος (ή από tests)."""
    return float(r[column] or 0.0) if column in r.keys() else 0.0


def _gr_date(iso: str) -> str:
    if not iso or len(iso) < 10:
        return iso or "—"
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}"


def _status_color(status: DocStatus) -> str:
    return {
        DocStatus.DOWNLOADED: CURRENT.ok,
        DocStatus.NO_PROVIDER_URL: CURRENT.muted,
        DocStatus.VIEWER_ONLY: CURRENT.accent,
        DocStatus.FAILED_RETRYABLE: CURRENT.warn,
        DocStatus.FAILED_PERMANENT: CURRENT.bad,
        DocStatus.SKIPPED_NO_KEY: CURRENT.bad,
        DocStatus.PENDING: CURRENT.accent,
    }.get(status, CURRENT.muted)
