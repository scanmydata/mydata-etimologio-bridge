"""0.4.58 — Επανυπολογισμός φόρων/κρατήσεων όταν αλλάζουν οι αξίες της Έκδοσης.

Πριν: ο φόρος έπαιρνε ποσό μία φορά, τη στιγμή που προστέθηκε (π.χ. 20% × την
καθαρή αξία εκείνης της στιγμής). Αν ο χρήστης άλλαζε μετά τιμή, ποσότητα,
έκπτωση ή το σύνολο μιας γραμμής, η παρακράτηση έμενε στο παλιό ποσό και το
πληρωτέο έβγαινε λάθος — χωρίς καμία ένδειξη.

Τώρα: φόροι με ποσοστό στην κατηγορία ακολουθούν την καθαρή αξία και μια
ειδοποίηση δείχνει το πριν → μετά. Ποσό που έγραψε ο χρήστης με το χέρι μένει,
με ένδειξη τι θα ήταν και «↻» για επαναφορά. Τα σταθερά ποσά σημαδεύονται για
έλεγχο. Φόρος που μηδενίστηκε δεν στέλνεται, και η Οριστική Έκδοση ξαναθυμίζει
ό,τι θέλει έλεγχο.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
APP = (REPO / "app.php").read_text("utf-8")
LINES = APP.split("\n")


def _grab(start: str, end: str) -> str:
    i = next(k for k, l in enumerate(LINES) if re.search(start, l))
    j = next(k for k in range(i, len(LINES)) if re.search(end, LINES[k]))
    return "\n".join(LINES[i:j + 1])


def _harness() -> str:
    js = "\n".join([
        _grab(r"^const \$=s=>", r"^const fmt="),
        _grab(r"^function elNum\(", r"^function elFmt\("),
        _grab(r"^const esc=", r"^const esc="),
        _grab(r"^function vatPct", r"^function vatPct"),
        _grab(r"^function prodText", r"^function rowVatLabel"),
        _grab(r"^function lineRowHtml", r"^function removeTax"),
        _grab(r"^// ---- Επανυπολογισμός", r"^  return '';}\)\.filter"),
        _grab(r"^function confirmIssue", r"^  issueConfirm\.showModal"),
        _grab(r"^function grFold", r"u03c3'\);}"),
        _grab(r"^function custFields", r"type:c\.type"),
        _grab(r"^let ISSUE_AFM_FILLED", r"^  lookupAfm\(\);custAc\(el\);}"),
        _grab(r"^async function pickCust", r"ISSUE_AFM_FILLED=c\.vat\|\|'';issueCustMark\(\);showIssueCls\(\);}"),
    ])
    dialog = _grab(r'^<dialog id="custSwitch"', r"^</div></dialog>")
    return """<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<select id="iType"><option value="20" selected>Παροχή</option></select>
<select id="iSeries"><option value="A" selected>A</option></select>
<table id="iLines"><tbody></tbody></table><div id="iTaxHint"></div>
<table id="iTaxes"><tbody></tbody></table>
<b id="iNet"></b><b id="iVat"></b><b id="iTaxPlus"></b><b id="iTaxMinus"></b><span id="iPayable"></span>
<div id="iCls"></div><div id="icHead"></div><div id="icBody"></div><button id="icOk"></button>
<input id="iAfm"><input id="iName"><input id="iAddress"><input id="iCity"><input id="iZip"><div id="iCustAc"></div>
<input id="iNotes"><select id="iPay"><option value="5" selected>5</option></select>
<select id="iLang"><option value="el" selected>el</option></select><div id="issueResult"></div>
""" + dialog + """
<script>
window.TOASTS=[];function toast(m,t,o){TOASTS.push({m:m,t:t,action:!!(o&&o.action)});}
const PRODMAP={P1:{desc:'Υπηρεσία',vat:1}};const VATPCT={1:24};
window.CALLS=[];window.API_FAIL='';
function api(p){CALLS.push(p);if(p&&p.lines){return API_FAIL?Promise.resolve({success:false,error:API_FAIL}):Promise.resolve({success:true,temp_id:'T9'});}
  return Promise.reject(new Error('x'));}
function showIssueCls(){}
let ALL_CUSTOMERS=[{vat:'111111111',name:'ΑΛΦΑ ΑΕ',city:'ΑΘΗΝΑ'},{vat:'222222222',name:'ΒΗΤΑ ΟΕ',city:'ΠΑΤΡΑ'}];
function ensureCustomers(){}function custAc(){}function afmMismatchFlash(){}async function afmDetails(){return null;}
function invLabelByValue(v){return v;}const issueConfirm={showModal(){}};
""" + js.replace("</script>", "<\\/script>") + "\n</script></body></html>"


@pytest.fixture(scope="module")
def page():
    from PySide6.QtCore import QEventLoop, QTimer, QUrl
    from PySide6.QtWebEngineCore import QWebEnginePage
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    pg = QWebEnginePage()
    loop = QEventLoop()
    pg.loadFinished.connect(lambda ok: loop.quit())
    QTimer.singleShot(20000, loop.quit)
    pg.setHtml(_harness(), QUrl("http://localhost/"))
    loop.exec()

    def run(script: str, pause: int = 0):
        if pause:
            lw = QEventLoop()
            QTimer.singleShot(pause, lw.quit)
            lw.exec()
        box = {}
        lp = QEventLoop()

        def done(v):
            box["v"] = v
            lp.quit()

        pg.runJavaScript(script, 0, done)
        QTimer.singleShot(10000, lp.quit)
        lp.exec()
        return json.loads(box["v"]) if isinstance(box.get("v"), str) else box.get("v")

    run("1")
    yield run
    del pg, app


_SETUP = """
ITAXES.length=0;TOASTS.length=0;$('#iLines tbody').innerHTML='';
addLine('P1',1,'1000,00');var row=$('#iLines tbody tr');row.querySelector('.ln-code').dataset.code='P1';sumTotals();
pushTax({type:1,category:'3',amount:200,notes:'',label:'Αμοιβές 20%'});
pushTax({type:3,category:'2',amount:36,notes:'',label:'Χαρτόσημο 3,6%'});
pushTax({type:5,category:'9',amount:50,notes:'',label:'Κράτηση ΤΕΑ'});
pushTax({type:1,category:'4',amount:99,notes:'',label:'Τόκοι 15%'});
"""


def test_both_copies_of_the_page_match():
    other = (REPO / "desktop/backend/etimologio/app.php").read_text("utf-8")
    assert other == APP


def test_percentage_taxes_follow_a_new_price(page):
    r = page(_SETUP + """
      var before=$('#iPayable').textContent;
      var p=row.querySelector('.ln-price');['1','15','150','1500'].forEach(function(v){p.value=v;lineFromInputs(row);});
      taxNoteFlush();
      JSON.stringify({before:before,net:$('#iNet').textContent,pay:$('#iPayable').textContent,
        amt:ITAXES.map(function(t){return t.amount;}),toasts:TOASTS})""")
    assert r["before"] == "927,00"          # 1000 + 240 + 36 − 200 − 50 − 99
    assert r["net"] == "1.500,00"
    assert r["amt"] == [300, 54, 50, 99]    # 20% και 3,6% ακολουθούν· σταθερό/χειροκίνητο μένουν
    assert r["pay"] == "1.465,00"
    # Μία ειδοποίηση για όλη τη «ριπή» πληκτρολόγησης, με το πριν → μετά.
    assert len(r["toasts"]) == 1
    msg = r["toasts"][0]["m"]
    assert "200,00 → 300,00 €" in msg and "36,00 → 54,00 €" in msg
    assert "σταθερό ποσό 50,00 €" in msg and "έλεγξέ το" in msg
    assert "με 15% θα ήταν 225,00 €" in msg
    assert r["toasts"][0]["t"] == "warn" and r["toasts"][0]["action"]


def test_editing_the_line_total_recalculates_too(page):
    r = page(_SETUP + """
      var g=row.querySelector('.ln-gross');g.value='2480,00';lineFromGross(row);taxNoteFlush();
      JSON.stringify({net:$('#iNet').textContent,amt:ITAXES.map(function(t){return t.amount;})})""")
    assert r["net"] == "2.000,00"           # 2480 / 1,24
    assert r["amt"] == [400, 72, 50, 99]


def test_quantity_and_discount_changes_count(page):
    r = page(_SETUP + """
      row.querySelector('.ln-qty').value='2';lineFromInputs(row);
      row.querySelector('.ln-disc').value='10';lineFromInputs(row);
      JSON.stringify(ITAXES.map(function(t){return t.amount;}))""")
    assert r == [360, 64.8, 50, 99]         # 2 × 1000 − 10% = 1800


def test_manual_amount_is_kept_and_can_go_back_to_the_rate(page):
    r = page(_SETUP + """
      row.querySelector('.ln-price').value='2000';lineFromInputs(row);
      var stale=ITAXES[3].stale,txt=$('#iTaxes tbody').innerText;
      taxResetAuto(3);
      JSON.stringify({stale:stale,txt:txt,amt:ITAXES[3].amount,manual:ITAXES[3].manual})""")
    assert r["stale"] is True
    assert "θα ήταν 300,00 €" in r["txt"]
    assert r["amt"] == 300 and r["manual"] is False


def test_typing_an_amount_makes_it_manual(page):
    r = page(_SETUP + """
      taxEditAmount(0,'250,00');var t=ITAXES[0];
      row.querySelector('.ln-price').value='2000';lineFromInputs(row);
      JSON.stringify({amt:t.amount,manual:t.manual,stale:t.stale,last:TOASTS[TOASTS.length-1].m})""")
    assert r["amt"] == 250 and r["manual"] is True and r["stale"] is True
    assert "δεν θα ακολουθεί" in r["last"] or "κρατάω" in r["last"]


def test_fixed_amounts_are_flagged_until_confirmed(page):
    r = page(_SETUP + """
      row.querySelector('.ln-price').value='2000';lineFromInputs(row);
      var flagged=ITAXES[2].check;taxConfirm(2);
      JSON.stringify({flagged:flagged,after:ITAXES[2].check,amt:ITAXES[2].amount})""")
    assert r == {"flagged": True, "after": False, "amt": 50}


def test_a_zeroed_tax_is_not_sent(page):
    r = page(_SETUP + """
      row.remove();sumTotals();
      JSON.stringify({payload:taxesPayload(),warn:taxWarnings()})""")
    sent = [(t["type"], t["amount"]) for t in r["payload"]]
    assert (3, 0) not in sent and all(a > 0 for _, a in sent)
    assert any("μηδενικό ποσό" in w for w in r["warn"])


def test_the_final_issue_dialog_reminds_what_to_check(page):
    r = page(_SETUP + """
      row.querySelector('.ln-price').value='2000';lineFromInputs(row);confirmIssue();
      JSON.stringify($('#icBody').innerText)""")
    assert "έλεγξε" in r and "Τόκοι 15%" in r and "Κράτηση ΤΕΑ" in r


def test_rounding_matches_the_totals_panel(page):
    r = page("""
      ITAXES.length=0;$('#iLines tbody').innerHTML='';
      addLine('P1',3,'33,33');addLine('P1',7,'1,11');
      document.querySelectorAll('#iLines .ln-code').forEach(function(c){c.dataset.code='P1';});sumTotals();
      JSON.stringify({net:issueNetTotal(),shown:$('#iNet').textContent})""")
    assert r["net"] == 107.76 and r["shown"] == "107,76"


def test_every_submit_path_uses_the_filtered_payload():
    assert APP.count("p.taxes=JSON.stringify(taxesPayload())") == 4
    assert "amount:t.amount,notes:t.notes})));" not in APP


def test_the_manual_explains_both_changes():
    text = (ROOT / "src/timologio/etimologio/help.py").read_text("utf-8")
    assert "ξαναϋπολογίζονται" in text
    assert "Αλλαγή πελάτη" in text


# --- Αλλαγή πελάτη -------------------------------------------------------------

_FILLED = """
ITAXES.length=0;TOASTS.length=0;CALLS.length=0;API_FAIL='';ISSUE_CUST=null;window.__issueTempId=null;
['#iAfm','#iName','#iAddress','#iCity','#iZip','#iNotes'].forEach(function(k){$(k).value='';});
$('#iLines tbody').innerHTML='';addLine('P1',2,'50,00');var row=$('#iLines tbody tr');
row.querySelector('.ln-code').dataset.code='P1';row.querySelector('.ln-code').value='P1 - Υπηρεσία';sumTotals();
pickCust('111111111');
"""

_STATE = """JSON.stringify({afm:$('#iAfm').value,name:$('#iName').value,
  lines:collectLines().length,rows:$('#iLines tbody').children.length,taxes:ITAXES.length,notes:$('#iNotes').value,
  open:$('#custSwitch').open,body:$('#csBody').innerText,err:$('#csErr').innerText,
  saveShown:$('#csSave').style.display!=='none',temp:window.__issueTempId||null,
  drafts:CALLS.filter(function(c){return c.lines;}),toasts:TOASTS.map(function(t){return t.m;})})"""


def _fill_then_switch(page, how="pickCust('222222222')"):
    page(_FILLED + "1", pause=50)
    page("""
      pushTax({type:1,category:'3',amount:20,notes:'',label:'Αμοιβές 20%'});
      $('#iNotes').value='Παράδοση Δευτέρα';
      """ + how + ";1", pause=50)
    return page(_STATE, pause=50)


def test_an_empty_form_switches_without_asking(page):
    page(_FILLED + "1", pause=50)
    page("$('#iLines tbody').innerHTML='';addLine();pickCust('222222222');1", pause=50)
    r = page(_STATE, pause=50)
    assert r["open"] is False and r["afm"] == "222222222" and r["name"] == "ΒΗΤΑ ΟΕ"


def test_the_first_customer_is_set_without_asking(page):
    page(_FILLED + "1", pause=50)
    r = page(_STATE, pause=50)
    assert r["open"] is False and r["afm"] == "111111111" and r["lines"] == 1


def test_switching_asks_before_anything_changes(page):
    r = _fill_then_switch(page)
    assert r["open"] is True
    # Τίποτα δεν άλλαξε ακόμη: ίδιος πελάτης, ίδιες γραμμές/φόροι/σχόλια.
    assert r["afm"] == "111111111" and r["name"] == "ΑΛΦΑ ΑΕ"
    assert r["lines"] == 1 and r["taxes"] == 1 and r["notes"] == "Παράδοση Δευτέρα"
    assert "ΑΛΦΑ ΑΕ" in r["body"] and "1 γραμμή" in r["body"] and "1 φόρο/κράτηση" in r["body"]
    assert "σχόλια" in r["body"] and "πρόχειρο" in r["body"] and r["saveShown"]
    page("$('#csCancel').click();1")


def test_cancel_keeps_the_old_customer_and_data(page):
    _fill_then_switch(page)
    page("$('#csCancel').click();1")
    r = page(_STATE, pause=50)
    assert r["open"] is False and r["afm"] == "111111111" and r["name"] == "ΑΛΦΑ ΑΕ"
    assert r["lines"] == 1 and r["taxes"] == 1 and r["notes"] and not r["drafts"]


def test_wipe_without_saving(page):
    _fill_then_switch(page)
    page("$('#csWipe').click();1")
    r = page(_STATE, pause=80)
    assert r["afm"] == "222222222" and r["name"] == "ΒΗΤΑ ΟΕ"
    assert r["lines"] == 0 and r["rows"] == 1 and r["taxes"] == 0 and r["notes"] == ""
    assert not r["drafts"] and any("καθάρισε" in t for t in r["toasts"])


def test_save_as_draft_keeps_the_old_customer_on_it(page):
    _fill_then_switch(page)
    page("window.__issueTempId='T5';$('#csSave').click();1")
    r = page(_STATE, pause=120)
    assert len(r["drafts"]) == 1
    d = r["drafts"][0]
    # Το πρόχειρο έφυγε με τον ΠΑΛΙΟ πελάτη και τα δεδομένα του, ποτέ ως οριστικό.
    assert d["afm"] == "111111111" and d["name"] == "ΑΛΦΑ ΑΕ" and d["notes"] == "Παράδοση Δευτέρα"
    assert json.loads(d["lines"])[0]["qty"] == 2 and json.loads(d["taxes"])[0]["amount"] == 20
    assert "live" not in d and "preview" not in d
    assert d["temp_id"] == "T5"                       # ίδιο πρόχειρο, όχι διπλό
    assert r["afm"] == "222222222" and r["lines"] == 0 and r["taxes"] == 0 and r["notes"] == ""
    assert r["temp"] is None                          # ο νέος πελάτης παίρνει νέο πρόχειρο
    assert any("πρόχειρο" in t and "ΑΛΦΑ ΑΕ" in t for t in r["toasts"])


def test_a_failed_save_keeps_the_dialog_and_the_data(page):
    _fill_then_switch(page)
    page("API_FAIL='Λάθος σειρά';$('#csSave').click();1")
    r = page(_STATE, pause=120)
    assert r["open"] is True and "Λάθος σειρά" in r["err"]
    assert r["afm"] == "111111111" and r["lines"] == 1
    page("$('#csCancel').click();1")


def test_no_complete_line_offers_only_wipe_or_cancel(page):
    page(_FILLED + "1", pause=50)
    page("""
      row.querySelector('.ln-price').value='';row.querySelector('.ln-code').dataset.code='';sumTotals();
      $('#iNotes').value='σημείωση';pickCust('222222222');1""", pause=50)
    r = page(_STATE, pause=50)
    assert r["open"] is True and r["saveShown"] is False
    page("$('#csCancel').click();1")


def test_typing_a_new_afm_asks_at_the_first_key(page):
    page(_FILLED + "1", pause=50)
    page("""
      $('#iNotes').value='x';var el=$('#iAfm');el.value='1111111112';issueAfmInput(el);1""", pause=50)
    r = page(_STATE, pause=50)
    assert r["open"] is True and r["afm"] == "111111111"      # ο παλιός ΑΦΜ επανήλθε
    page("$('#csWipe').click();1")
    r = page(_STATE, pause=80)
    assert r["afm"] == "1111111112" and r["name"] == "" and r["notes"] == "" and r["lines"] == 0


def test_the_same_customer_never_asks(page):
    page(_FILLED + "1", pause=50)
    page("$('#iNotes').value='x';pickCust('111111111');1", pause=50)
    r = page(_STATE, pause=50)
    assert r["open"] is False and r["lines"] == 1 and r["notes"] == "x"


def test_every_way_to_change_customer_is_guarded():
    assert 'oninput="issueAfmInput(this)"' in APP
    for fn in ("async function pickCust", "openCustomerModal(async c=>", "async function issueFor"):
        i = APP.index(fn)
        assert "issueCustSwitch(" in APP[i:i + 400], fn
    i = APP.index("async function cbDoIssue")
    assert "issueCustSwitch(" in APP[i:i + 600]


def test_a_plain_draft_save_reuses_the_draft_id():
    php = (REPO / "etimologio.php").read_text("utf-8")
    i = php.index("// DRAFT — safe for testing")
    assert "$invoice['tempInvoiceId'] = $reuseTempId;" in php[i:i + 600]
    assert (REPO / "desktop/backend/etimologio/etimologio.php").read_text("utf-8") == php
