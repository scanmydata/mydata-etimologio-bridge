<?php
// ============================================================================
// e-Timologio API — ΑΑΔΕ myDATA
// ============================================================================
//
// CUSTOMER LOOKUP (find or auto-create in e-timologio):
//   ?afm=801725430
//
// DRAFT INVOICE (saved to Προσωρινά Αποθηκευμένα, NOT submitted to AADE):
//   ?amount=500&type=58
//
// DRAFT INVOICE + CUSTOMER (auto find/create customer first):
//   ?afm=801725430&amount=500&type=58
//
// FULL EXAMPLE:
//   ?afm=801725430&amount=500&type=58&payment=6&name=ACME SA&city=Athens&zip=10432
//
// ----------------------------------------------------------------------------
// PARAMETERS
// ----------------------------------------------------------------------------
//
// afm         Greek tax number — 9 digits for GR clients (optional for invoices,
//             required for customer lookup). For type 22 (non-EU), pass the
//             foreign VAT string (e.g. afm=FOREIGN) or leave empty.
//             If provided for GR clients, customer is auto found/created.
//
// amount      Net amount in EUR, excluding VAT (required for invoice).
//             VAT 24% is calculated automatically except for type 22 (0% VAT).
//             e.g. amount=500 → net 500€ + VAT 120€ = total 620€
//
// type        Invoice type code (required for invoice):
//               20  → 2.1  Τιμολόγιο Παροχής Υπηρεσιών (B2B, GR)
//               21  → 2.2  Τιμολόγιο Παροχής / Ενδοκοινοτική (B2B, EU)
//               22  → 2.3  Τιμολόγιο Παροχής Υπηρεσιών - Τρίτες Χώρες (0% ΦΠΑ)
//               57  → 11.1 ΑΛΠ (Απόδειξη Λιανικής Πώλησης)
//               58  → 11.2 ΑΠΥ (Απόδειξη Παροχής Υπηρεσιών)
//
// payment     Payment method code (optional, default 3):
//               1   → Επαγγελματικός Λογαριασμός Πληρωμών Ημεδαπής
//               2   → Επαγγελματικός Λογαριασμός Πληρωμών Αλλοδαπής
//               3   → Μετρητά
//               4   → Επιταγή
//               5   → Επί πιστώσει
//               6   → Web Banking
//               7   → POS / e-POS
//               8   → Άμεσες Πληρωμές IRIS
//
// name        Customer name (optional — auto-populated from Taxisnet if GR afm given,
//             or from e-timologio database if foreign afm given)
// address     Customer street address (optional — auto-populated as above)
// city        Customer city (optional — auto-populated as above)
// zip         Customer postal code (optional — auto-populated as above)
// country     Customer country ISO code (optional, default GR)
//             Auto-populated from e-timologio database for foreign clients
// branch      Customer branch number (optional, default 0)
// description Product/service code from your e-timologio catalogue
//             (optional, default ΥΠ001)
//
// withholding_category  Withholding tax category (optional, B2B invoices only):
//               1   → Περ. β' - Τόκοι 15%
//               2   → Περ. γ' - Δικαιώματα 20%
//               3   → Περ. δ' - Αμοιβές Συμβούλων Διοίκησης 20%
//               4   → Περ. δ' - Τεχνικά Έργα 3%
//               7   → Παροχή Υπηρεσιών 8%
//
// withholding_amount    Withheld tax amount in EUR (required if withholding_category set)
//
// mark        MARK number of an already-issued invoice (optional).
//             If provided, all other parameters are ignored and the PDF
//             of that invoice is returned directly in the browser.
//
// live        Set to 1 to actually submit the invoice to AADE and get a MARK.
//             Without this parameter, invoice is saved as draft only (safe for testing).
//             e.g. &live=1
//
// ----------------------------------------------------------------------------
// EXAMPLES
// ----------------------------------------------------------------------------
//
// Anonymous cash receipt:
//   ?amount=500&type=58&payment=3
//
// Web banking receipt with customer name and address:
//   ?amount=500&type=58&payment=6&name=PAPADOPOULOS GEORGIOS&address=ΣΤΑΔΙΟΥ 10&city=ΑΘΗΝΑ&zip=10564
//
// Full receipt with AFM (auto-creates customer, auto-populates name/address):
//   ?afm=801725430&amount=500&type=58&payment=6
//
// Service invoice (τιμολόγιο) to business client:
//   ?afm=801725430&amount=1000&type=20&payment=5&description=ΥΠ002
//
// Service invoice with withholding tax (20% on fees):
//   ?afm=801725430&amount=1000&type=20&payment=5&withholding_category=3&withholding_amount=200
//
// Invoice to non-EU client (0% VAT, auto-populated from e-timologio database):
//   ?amount=1000&type=22&payment=6&afm=FOREIGN
//
// Retrieve PDF of issued invoice by MARK:
//   ?mark=400000000000001
//
// Retrieve PDF as raw binary (browser-friendly):
//   ?mark=400000000000001&pdf_raw=1
//
// LIVE invoice (actually submitted to AADE, MARK assigned):
//   ?afm=801725430&amount=500&type=58&payment=6&live=1
//
// ============================================================================

require_once __DIR__ . '/auth.php';   // session + config + localdb + account resolution
require_once __DIR__ . '/bankimport.php'; // bank statement (extrait) parsing → local payments
require_once __DIR__ . '/zipwriter.php';   // ZIP builder (no ZipArchive dependency)
require_once __DIR__ . '/serverlink.php';  // σύνδεση/συγχρονισμός με web server + αντίγραφα
require_once __DIR__ . '/serverbackup.php'; // αντίγραφα ΤΟΥ SERVER (βάση + .enckey) στο Drive

// --- ΣΦΑΛΜΑΤΑ PHP ΕΚΤΟΣ ΤΟΥ ΣΩΜΑΤΟΣ ------------------------------------------
// Ένα και μόνο warning της PHP τυπωμένο στην απάντηση («<br /><b>Warning</b>…»)
// αχρηστεύει ΟΛΟΚΛΗΡΗ τη JSON: ο browser σκάει με «Unexpected token '<'» και ο
// χρήστης βλέπει έναν γρίφο αντί για την αιτία. Τα στέλνουμε στο αρχείο
// καταγραφής, ποτέ στο σώμα.
@ini_set('display_errors', '0');
@ini_set('html_errors', '0');
@ini_set('log_errors', '1');

// Και το μοιραίο σφάλμα βγαίνει ως JSON, με το πραγματικό μήνυμα: αλλιώς η
// απάντηση θα ήταν άδεια και το UI θα έλεγε πάλι κάτι που δεν εξηγεί τίποτα.
register_shutdown_function(function (): void {
    $e = error_get_last();
    if (!$e || !in_array($e['type'], [E_ERROR, E_PARSE, E_CORE_ERROR,
                                      E_COMPILE_ERROR, E_USER_ERROR], true)) {
        return;
    }
    if (headers_sent()) return;
    http_response_code(500);
    header('Content-Type: application/json');
    echo json_encode([
        'success' => false,
        'error'   => 'Εσωτερικό σφάλμα: ' . $e['message']
                   . ' (' . basename((string)$e['file']) . ':' . $e['line'] . ')',
    ], JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
});

// --- RESPONSE HELPERS --------------------------------------------------------

function jsonResponse(array $data, int $status = 200): void {
    http_response_code($status);
    header('Content-Type: application/json');
    // JSON_INVALID_UTF8_SUBSTITUTE: never emit an empty body if a stored value
    // has a stray non-UTF-8 byte — substitute it instead of failing silently.
    echo json_encode($data, JSON_UNESCAPED_UNICODE | JSON_PRETTY_PRINT | JSON_INVALID_UTF8_SUBSTITUTE);
    exit;
}

function jsonError(string $message, int $status = 400, array $extra = []): void {
    jsonResponse(['success' => false, 'error' => $message] + $extra, $status);
}

/**
 * Λέει αυτό το σφάλμα curl «ο υπολογιστής δεν έχει internet»;
 *
 * Ξεχωρίζει τη ΔΙΚΗ ΜΑΣ αποσύνδεση από μια βλάβη της ΑΑΔΕ, γιατί ο χρήστης
 * κάνει τελείως διαφορετικό πράγμα στις δύο περιπτώσεις: στη μία κοιτάζει το
 * καλώδιο ή το Wi-Fi, στην άλλη περιμένει.
 */
function net_is_offline_errno(int $errno): bool {
    // 5 proxy, 6 DNS, 7 connect, 28 timeout: όλα σημαίνουν «δεν βγήκαμε έξω».
    return in_array($errno, [5, 6, 7, 28], true);
}

// --- CURL HELPERS ------------------------------------------------------------

function curlGet(\CurlHandle $ch, string $url): string {
    curl_setopt($ch, CURLOPT_URL,            $url);
    curl_setopt($ch, CURLOPT_HTTPGET,        true);
    curl_setopt($ch, CURLOPT_POST,           false);
    curl_setopt($ch, CURLOPT_FOLLOWLOCATION, true);
    return curl_exec($ch);
}

function curlPost(\CurlHandle $ch, string $url, array $fields): string {
    curl_setopt($ch, CURLOPT_URL,            $url);
    curl_setopt($ch, CURLOPT_POST,           true);
    curl_setopt($ch, CURLOPT_FOLLOWLOCATION, true);
    curl_setopt($ch, CURLOPT_POSTFIELDS,     http_build_query($fields));
    return curl_exec($ch);
}

function curlPostInvoice(\CurlHandle $ch, string $url, array $data): string {
    curl_setopt($ch, CURLOPT_URL,            $url);
    curl_setopt($ch, CURLOPT_POST,           true);
    curl_setopt($ch, CURLOPT_FOLLOWLOCATION, true);
    curl_setopt($ch, CURLOPT_POSTFIELDS,     http_build_query(['inv' => $data]));
    curl_setopt($ch, CURLOPT_HTTPHEADER,     [
        'Content-Type: application/x-www-form-urlencoded',
        'X-Requested-With: XMLHttpRequest',
        'Accept: application/json, text/javascript, */*; q=0.01',
    ]);
    return curl_exec($ch);
}

/**
 * Γιατί δεν ήρθε η σελίδα σύνδεσης της ΑΑΔΕ.
 *
 * Το σκέτο «Could not reach e-timologio» έστελνε τον χρήστη να ψάχνει βλάβη
 * στην ΑΑΔΕ, ενώ η συνηθέστερη αιτία είναι τοπική: **PHP χωρίς CA bundle**
 * (curl 60 — «unable to get local issuer certificate»). Ίδιο μήνυμα, ώρες
 * χαμένες. Εδώ λέγεται η πραγματική αιτία και τι να ρυθμιστεί.
 */
function loginFailureReason(\CurlHandle $ch): string {
    $errno = curl_errno($ch);
    $status = (int)curl_getinfo($ch, CURLINFO_RESPONSE_CODE);
    if ($errno === CURLE_SSL_CACERT || $errno === CURLE_PEER_FAILED_VERIFICATION || $errno === 60) {
        return 'Η σύνδεση TLS με την ΑΑΔΕ απέτυχε (' . curl_error($ch) . '). '
             . 'Λείπει CA bundle: όρισε curl.cainfo στο php.ini (π.χ. cacert.pem).';
    }
    if (net_is_offline_errno($errno)) {
        return 'Ο υπολογιστής δεν έχει σύνδεση στο internet — η ΑΑΔΕ δεν είναι '
             . 'προσβάσιμη. Έλεγξε το δίκτυο και δοκίμασε ξανά. '
             . '(' . curl_error($ch) . ')';
    }
    if ($errno !== 0) {
        return 'Δεν υπάρχει επικοινωνία με την ΑΑΔΕ: ' . curl_error($ch) . ' (curl ' . $errno . ')';
    }
    if ($status >= 400) {
        return 'Η ΑΑΔΕ απάντησε HTTP ' . $status . ' στη σελίδα σύνδεσης.';
    }
    return 'Η σελίδα σύνδεσης της ΑΑΔΕ ήρθε χωρίς token — πιθανή αλλαγή της φόρμας ή ενδιάμεσος proxy.';
}

function getToken(\CurlHandle $ch, string $url): string {
    $html = curlGet($ch, $url);
    preg_match('/name="__RequestVerificationToken".*?value="([^"]+)"/', $html, $m);
    return $m[1] ?? '';
}

// --- LOGIN -------------------------------------------------------------------

function login(): \CurlHandle {
    $ch = curl_init();
    curl_setopt($ch, CURLOPT_RETURNTRANSFER, true);
    curl_setopt($ch, CURLOPT_COOKIEJAR,      COOKIE_FILE);
    curl_setopt($ch, CURLOPT_COOKIEFILE,     COOKIE_FILE);
    curl_setopt($ch, CURLOPT_USERAGENT,      'Mozilla/5.0');

    $token = getToken($ch, BASE_URL . '/Account/Login');
    // Το `offline` είναι για το UI: με αυτό ανάβει η κόκκινη μπάρα αντί για ένα
    // toast που φεύγει σε τρία δευτερόλεπτα και αφήνει τον χρήστη να νομίζει
    // ότι φταίει η εφαρμογή.
    if (!$token) jsonError(loginFailureReason($ch), 503,
                           net_is_offline_errno(curl_errno($ch)) ? ['offline' => true] : []);

    curlPost($ch, BASE_URL . '/Account/Login', [
        'UserName'                   => USERNAME,
        'VatNumber'                  => COMPANY_VAT,
        'SubscriptionKey'            => SUBSCRIPTION_KEY,
        'ReturnUrl'                  => '/timologio',
        '__RequestVerificationToken' => $token,
    ]);

    $finalUrl = curl_getinfo($ch, CURLINFO_EFFECTIVE_URL);
    if (strpos($finalUrl, 'Login') !== false) jsonError('Login failed', 401);

    return $ch;
}

// --- 1. SEARCH CUSTOMER ------------------------------------------------------

function searchCustomer(\CurlHandle $ch, string $afm): ?array {
    // Η παλιά εκδοχή έψαχνε με ένα regex από την ΠΡΩΤΗ <tr> του πίνακα ως το
    // ΑΦΜ: όταν η ΑΑΔΕ γύριζε περισσότερες γραμμές (μερικό ταίριασμα ΑΦΜ), ο
    // «κωδικός» ήταν του πρώτου πελάτη της λίστας, όχι αυτού με το ΑΦΜ. Τώρα
    // διαβάζεται ΓΡΑΜΜΗ-ΓΡΑΜΜΗ και κρατιέται μόνο η γραμμή με ακριβώς ίδιο ΑΦΜ.
    $r = listCustomers($ch, $afm, '', '', false, 50, 1);
    foreach (($r['customers'] ?? []) as $c) {
        if ((string)($c['vat'] ?? '') !== $afm) continue;
        return [
            'code'    => (string)($c['code'] ?? ''),
            'vat'     => $afm,
            'name'    => (string)($c['name'] ?? ''),
            'address' => (string)($c['address'] ?? ''),
            'city'    => (string)($c['city'] ?? ''),
        ];
    }
    return null;
}

/**
 * Σύγκριση επωνυμιών «όπως τις βλέπει άνθρωπος»: χωρίς τόνους, πεζά/κεφαλαία,
 * στίξη και διπλά κενά. Η «ΑΛΦΑ Α.Ε.» και η «Άλφα ΑΕ» είναι ο ίδιος πελάτης·
 * η «ΒΗΤΑ ΑΕ» όχι.
 */
function custNameNorm(string $n): string {
    $n = mb_strtoupper(trim($n), 'UTF-8');
    $n = strtr($n, ['Ά'=>'Α','Έ'=>'Ε','Ή'=>'Η','Ί'=>'Ι','Ϊ'=>'Ι','Ό'=>'Ο','Ύ'=>'Υ','Ϋ'=>'Υ','Ώ'=>'Ω']);
    return (string)preg_replace('/[^\p{L}\p{N}]+/u', '', $n);
}

// --- 2. GET FROM TAXISNET ----------------------------------------------------

function getFromTaxisnet(\CurlHandle $ch, string $afm): ?array {
    // Μία ερώτηση ανά ΑΦΜ ανά αίτημα: η οριστική έκδοση περνούσε από εδώ ΤΡΕΙΣ
    // φορές (findOrCreate → customerInfo → createInvoice) για τον ίδιο πελάτη.
    static $memo = [];
    if (array_key_exists($afm, $memo)) return $memo[$afm];
    $response = curlGet($ch, BASE_URL . '/Customer/GetCustomerByTaxis?' . http_build_query([
        'companyVat'  => COMPANY_VAT,
        'customerVat' => $afm,
    ]));

    $data = json_decode($response, true);
    if (!$data || !empty($data['errorDescr'])) return $memo[$afm] = null;

    $clean = static fn($v) => trim((string)preg_replace('/\s+/u', ' ', (string)($v ?? '')));
    return $memo[$afm] = [
        'name'    => $clean($data['n']  ?? ''),
        'address' => $clean($data['a']  ?? ''),
        'city'    => $clean($data['ct'] ?? ''),
        'zip'     => (string)preg_replace('/\D/', '', (string)($data['z'] ?? '')),
        'doy'     => $clean($data['do'] ?? ''),
    ];
}

/**
 * Επωνυμία από το μητρώο ΦΠΑ της ΕΕ (VIES), ΧΩΡΙΣ σύνδεση στην ΑΑΔΕ.
 *
 * Γιατί χρειάζεται ξεχωριστός δρόμος: το `getFromTaxisnet` περνά μέσα από
 * συνεδρία e-timologio, δηλαδή θέλει εταιρεία ΗΔΗ επιλεγμένη με έγκυρα
 * διαπιστευτήρια. Ακριβώς αυτό ΔΕΝ υπάρχει στο παράθυρο «Νέα εταιρεία»: εκεί
 * καταχωρείς την πρώτη σου εταιρεία, οπότε η αυτόματη συμπλήρωση επωνυμίας
 * αποτύγχανε πάντα — σιωπηλά, γιατί η αποτυχία καταπινόταν ως «δεν βρέθηκε».
 *
 * Το VIES είναι δημόσιο και δωρεάν. Επιστρέφει `''` για ό,τι δεν ξέρει· ποτέ
 * δεν ρίχνει σφάλμα, γιατί μια συμπλήρωση πεδίου δεν αξίζει να μπλοκάρει φόρμα.
 */
function viesName(string $afm): string {
    $afm = preg_replace('/\\D/', '', $afm);
    if (!preg_match('/^\\d{9}$/', $afm)) return '';
    $ch = curl_init('https://ec.europa.eu/taxation_customs/vies/rest-api/ms/EL/vat/' . $afm);
    curl_setopt_array($ch, [
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_HTTPHEADER     => ['Accept: application/json'],
        CURLOPT_TIMEOUT        => 20,
        CURLOPT_CONNECTTIMEOUT => 8,
    ]);
    $body = curl_exec($ch);
    $code = (int)curl_getinfo($ch, CURLINFO_RESPONSE_CODE);
    curl_close($ch);
    if ($body === false || $code !== 200) return '';
    $data = json_decode((string)$body, true);
    if (!is_array($data) || empty($data['isValid'])) return '';
    $name = (string)($data['name'] ?? '');
    // Κατά τόπους το VIES δίνει πολλές επωνυμίες χωρισμένες με «||» — κρατάμε
    // την πρώτη. Το «---» σημαίνει «δεν δίνεται όνομα», όχι όνομα.
    if (strpos($name, '||') !== false) $name = explode('||', $name)[0];
    $name = trim(preg_replace('/\\s+/u', ' ', $name));
    return trim($name, '-') === '' ? '' : $name;
}

/**
 * Δοκιμή διαπιστευτηρίων ΑΑΔΕ, ΠΡΙΝ αποθηκευτεί η εταιρεία.
 *
 * Ελέγχονται ΔΥΟ διαφορετικά πράγματα, γιατί το ίδιο ζευγάρι username/key
 * χρησιμοποιείται σε δύο υπηρεσίες που μπορούν να διαφωνήσουν:
 *
 *   1. **myDATA REST** (`RequestMyExpenses`, §4.2.9 του API v2.0.1) — μια μικρή
 *      σελίδα συνόλων για τον τρέχοντα μήνα. **Μηδέν γραμμές ΔΕΝ είναι
 *      αποτυχία**: μπορεί απλώς να μην έχει έξοδα ο μήνας. Το HTTP 200 είναι
 *      από μόνο του η απόδειξη ότι το κλειδί έγινε δεκτό.
 *   2. **e-timologio** — η υπηρεσία που πραγματικά χρησιμοποιεί αυτή η
 *      εφαρμογή για να εκδώσει. Ένα πράσινο myDATA ΔΕΝ αποδεικνύει ότι θα
 *      μπεις στο e-timologio: είναι άλλη πύλη, με δική της εγγραφή.
 *
 * Γι' αυτό επιστρέφονται δύο αποτελέσματα και όχι ένα «ΟΚ»: αν συμπληρωθεί
 * κατά λάθος το κλειδί myDATA στη θέση του e-timologio (έχουν την ΙΔΙΑ μορφή
 * και μπερδεύονται συνέχεια), ο ένας έλεγχος περνά και ο άλλος όχι — και αυτό
 * ακριβώς είναι η πληροφορία που χρειάζεσαι.
 */
/**
 * Ο έλεγχος myDATA REST, μόνος του.
 *
 * Ζει χωριστά γιατί ΔΕΝ τον χρειάζονται όλοι: το e-Τιμολόγιο Pro εκδίδει μέσα
 * από την πύλη e-timologio και δεν αγγίζει ποτέ το myDATA REST. Μια πράσινη
 * γραμμή «myDATA — Έγκυρα» εκεί δεν απαντούσε σε καμία ερώτηση του χρήστη:
 * πρόσθετε μια γραμμή που έπρεπε να ερμηνεύσει και μια κλήση δικτύου που
 * έπρεπε να περιμένει.
 */
function aadeMyDataProbe(string $username, string $subkey): array {
    $url = 'https://mydatapi.aade.gr/myDATA/RequestMyExpenses?'
         . http_build_query(['dateFrom' => date('01/m/Y'), 'dateTo' => date('d/m/Y')]);
    $ch = curl_init($url);
    curl_setopt_array($ch, [
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_HTTPHEADER     => [
            'aade-user-id: ' . $username,
            'ocp-apim-subscription-key: ' . $subkey,
        ],
        CURLOPT_TIMEOUT        => 30,
        CURLOPT_CONNECTTIMEOUT => 8,
    ]);
    $body = curl_exec($ch);
    $code = (int)curl_getinfo($ch, CURLINFO_RESPONSE_CODE);
    $cerr = curl_error($ch);
    curl_close($ch);
    if ($body === false) return ['ok' => false, 'msg' => 'Δεν απάντησε η ΑΑΔΕ: ' . $cerr];
    if ($code === 200) {
        $rows = 0;
        $prev = libxml_use_internal_errors(true);
        $xml  = simplexml_load_string((string)$body);
        libxml_clear_errors();
        libxml_use_internal_errors($prev);
        if ($xml !== false) $rows = $xml->count();
        // Το πλήθος εγγραφών ΔΕΝ είναι αποτέλεσμα της δοκιμής: η ερώτηση είναι
        // «περνούν τα κλειδιά;». Το «ο μήνας είναι χωρίς έξοδα» διαβαζόταν σαν
        // εύρημα και τρόμαζε — ενώ σημαίνει απλώς ότι η ΑΑΔΕ απάντησε ΟΚ.
        return ['ok' => true, 'rows' => $rows, 'msg' => 'Έγκυρα — η ΑΑΔΕ δέχτηκε τα διαπιστευτήρια.'];
    }
    if ($code === 401 || $code === 403) {
        return ['ok' => false, 'msg' =>
            'Απορρίφθηκαν (HTTP ' . $code . '). Έλεγξε το «Όνομα χρήστη» και το κλειδί '
            . '«Api myData» στο myDATA REST API της ΑΑΔΕ.'];
    }
    return ['ok' => false, 'msg' => 'myDATA: HTTP ' . $code];
}

function aadeCredentialTest(string $vat, string $username, string $subkey, bool $withMyData = true): array {
    $out = [];

    // --- 1. myDATA REST (προαιρετικό) --------------------------------------
    if ($withMyData) $out['mydata'] = aadeMyDataProbe($username, $subkey);

    // --- 2. e-timologio ----------------------------------------------------
    // Η ίδια φόρμα σύνδεσης με το `login()`, αλλά με τα ΥΠΟ ΔΟΚΙΜΗ στοιχεία και
    // σε δικό της cookie jar: δεν πειράζουμε τη ζωντανή συνεδρία του χρήστη.
    // Δικός μας φάκελος, όχι ο temp του συστήματος: το `tempnam` προειδοποιεί
    // δυνατά («file created in the system's temporary directory») όταν το TMP
    // δεν είναι εγγράψιμο — και μια προειδοποίηση εδώ κατέστρεφε ολόκληρη τη
    // JSON της δοκιμής. Ο φάκελος των cookies υπάρχει ήδη και είναι δικός μας.
    $dir = defined('COOKIE_DIR') && is_dir(COOKIE_DIR) ? COOKIE_DIR : sys_get_temp_dir();
    $jar = @tempnam($dir, 'etimtest');
    if (!is_string($jar) || $jar === '') {
        $jar = rtrim($dir, "/\\") . DIRECTORY_SEPARATOR . 'etimtest-' . bin2hex(random_bytes(8));
    }
    $ch  = curl_init();
    curl_setopt_array($ch, [
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_COOKIEJAR      => $jar,
        CURLOPT_COOKIEFILE     => $jar,
        CURLOPT_USERAGENT      => 'Mozilla/5.0',
        CURLOPT_TIMEOUT        => 30,
        CURLOPT_CONNECTTIMEOUT => 8,
    ]);
    $token = getToken($ch, BASE_URL . '/Account/Login');
    if ($token === '') {
        $out['etimologio'] = ['ok' => false, 'msg' =>
            'Δεν απάντησε το e-timologio της ΑΑΔΕ — δοκίμασε ξανά σε λίγο.'];
    } else {
        curlPost($ch, BASE_URL . '/Account/Login', [
            'UserName'                   => $username,
            'VatNumber'                  => $vat,
            'SubscriptionKey'            => $subkey,
            'ReturnUrl'                  => '/timologio',
            '__RequestVerificationToken' => $token,
        ]);
        $final = (string)curl_getinfo($ch, CURLINFO_EFFECTIVE_URL);
        $out['etimologio'] = strpos($final, 'Login') !== false
            ? ['ok' => false, 'msg' =>
                'Απορρίφθηκαν. Το e-timologio θέλει το ΔΙΚΟ ΤΟΥ «Subscription key» '
                . 'για τον ΑΦΜ ' . $vat . ' — δεν είναι πάντα το ίδιο με το myDATA.']
            : ['ok' => true, 'msg' => 'Έγκυρα — η σύνδεση στο e-timologio πέτυχε.'];
    }
    curl_close($ch);
    @unlink($jar);

    $out['ok'] = !empty($out['etimologio']['ok']) && !empty($out['mydata']['ok']);
    return $out;
}

/**
 * Στοιχεία πελάτη από ΑΦΜ, με σειρά αξιοπιστίας: Taxisnet πρώτα (επίσημα και
 * πάντα ενημερωμένα), αλλιώς η ίδια η καρτέλα πελάτη του e-timologio.
 *
 * Το δεύτερο βήμα υπάρχει επειδή το Taxisnet απαντά κενό για μη ενεργά ΑΦΜ και
 * για ιδιώτες — και τότε το μόνο που έχουμε είναι ό,τι έχει ήδη καταχωρηθεί.
 */
function customerInfo(\CurlHandle $ch, string $afm): array {
    $info = getFromTaxisnet($ch, $afm);
    if ($info && trim((string)($info['name'] ?? '')) !== '') return $info;

    $rows = listCustomers($ch, $afm)['customers'] ?? [];
    // Το VIES μπαίνει ΤΕΛΕΥΤΑΙΟ, μετά τα δύο μητρώα της ΑΑΔΕ: δίνει μόνο
    // επωνυμία (όχι διεύθυνση/ΔΟΥ) και είναι ξένη υπηρεσία με όριο ρυθμού.
    // Αλλά είναι η διαφορά ανάμεσα σε «συμπληρώθηκε το όνομα» και «γράψ' το
    // μόνος σου» για κάθε ΑΦΜ που η ΑΑΔΕ δεν ονομάζει.
    $viesFallback = static function () use ($afm): array {
        $n = viesName($afm);
        return $n === '' ? [] : ['name' => $n, 'address' => '', 'city' => '', 'zip' => '', 'doy' => ''];
    };
    foreach ($rows as $row) {
        if ((string)($row['vat'] ?? '') !== $afm) continue;
        return [
            'name'    => (string)($row['name'] ?? ''),
            'address' => (string)($row['address'] ?? ''),
            'city'    => (string)($row['city'] ?? ''),
            'zip'     => (string)($row['zip'] ?? ''),
            'doy'     => (string)($row['doy'] ?? ''),
        ];
    }
    return $info ?: $viesFallback();
}

// --- 2b. GET CUSTOMER FROM E-TIMOLOGIO DATABASE (for foreign clients) --------

function getCustomerFromDatabase(\CurlHandle $ch, string $term, string $invoiceType): ?array {
    $url = BASE_URL . '/Customer/GetProposedCustomersByName/?' . http_build_query([
        'companyVat' => COMPANY_VAT,
        'invType'    => $invoiceType,
        'term'       => $term,
    ]);
    $response = curlGet($ch, $url);
    $data = json_decode($response, true);
    if (empty($data[0])) return null;

    $c = $data[0];
    return [
        'name'    => $c['n']   ?? '',
        'address' => $c['a']   ?? '',
        'city'    => $c['ct']  ?? '',
        'zip'     => $c['z']   ?? '',
        'country' => $c['cod'] ?? '',
        'vat'     => $c['v']   ?? '',
    ];
}

// --- 3. CREATE CUSTOMER ------------------------------------------------------

function createCustomer(\CurlHandle $ch, string $afm, array $info): bool {
    $token = getToken($ch, BASE_URL . '/customer/NewCustomer');
    if (!$token) return false;

    curlPost($ch, BASE_URL . '/customer/NewCustomer', [
        'CompanyVAT'                 => COMPANY_VAT,
        'Language'                   => 'el-GR',
        'OldCustomerVat'             => $afm,
        'CustomerType'               => '2',
        'Country'                    => 'GR',
        'isB2GCustomer'              => 'false',
        'CustomerCode'               => '',
        'CustomerVat'                => $afm,
        // ΑΚΡΙΒΩΣ όπως το δίνει το Taxisnet. Το `strtoupper` της PHP κεφαλαιοποιεί
        // μόνο λατινικά: η «Alpha Ελλάς ΑΕ» γινόταν «ALPHA Ελλάς ΑΕ» — άλλη
        // επωνυμία στην καρτέλα από αυτήν που έμπαινε στο παραστατικό.
        'CustomerName'               => trim((string)$info['name']),
        'JobDescription'             => '',
        'CustomerAddress'            => $info['address'],
        'CustomerCity'               => $info['city'],
        'CustomerZipCode'            => $info['zip'],
        'Doy'                        => $info['doy'],
        'CustomerEmail'              => '',
        'CustomerPhone1'             => '',
        'CustomerPhone2'             => '',
        '__RequestVerificationToken' => $token,
    ]);

    $finalUrl = curl_getinfo($ch, CURLINFO_EFFECTIVE_URL);
    return strpos($finalUrl, 'NewCustomer') === false;
}

// --- 3.5 CREATE PERSONAL CUSTOMER (without AFM) --------------------------------

function createPersonalCustomer(
    \CurlHandle $ch,
    string $name,
    string $address,
    string $city,
    string $zip,
    string $doy = 'ΚΕΦΟΔΕ ΑΤΤΙΚΗΣ',
    string $country = 'GR',
    string $jobDescription = 'ΙΔΙΩΤΗΣ',
    string $email = '',
    string $phone1 = '',
    string $phone2 = '',
    string $language = 'el-GR',
    bool $isB2GCustomer = false,
    string $customerCode = '',
    string $customerVat = '',
    string $oldCustomerVat = ''
): array {
    if ($name === '' || $city === '' || $zip === '') {
        return ['success' => false, 'error' => 'Name, city, and zip are required'];
    }

    $jobDescription = trim($jobDescription);
    if ($jobDescription === '') {
        $jobDescription = 'ΙΔΙΩΤΗΣ';
    }

    $token = getToken($ch, BASE_URL . '/customer/NewCustomer');
    if (!$token) {
        return ['success' => false, 'error' => 'Could not load customer form'];
    }

    // Mirror browser payload for personal customer creation (no VAT required)
    $formData = [
        'CompanyVAT'                 => COMPANY_VAT,
        'Language'                   => $language,
        'OldCustomerVat'             => $oldCustomerVat,
        'CustomerType'               => '1',
        'Country'                    => $country,
        'isB2GCustomer'              => $isB2GCustomer ? 'true' : 'false',
        'CustomerCode'               => $customerCode,
        'CustomerVat'                => $customerVat,
        'CustomerName'               => $name,
        'JobDescription'             => $jobDescription,
        'CustomerAddress'            => $address,
        'CustomerCity'               => $city,
        'CustomerZipCode'            => $zip,
        'Doy'                        => $doy,
        'CustomerEmail'              => $email,
        'CustomerPhone1'             => $phone1,
        'CustomerPhone2'             => $phone2,
        '__RequestVerificationToken' => $token,
    ];

    $response = curlPost($ch, BASE_URL . '/customer/NewCustomer', $formData);
    
    // Check if response is JSON success response
    $decoded = json_decode($response, true);
    if (is_array($decoded) && isset($decoded['success'])) {
        if ($decoded['success'] === true || $decoded['success'] === 'true') {
            return ['success' => true, 'message' => 'Personal customer created successfully', 'data' => $decoded];
        }
    }

    // Browser behavior: successful save returns 302 -> /Customer/ViewCustomer?... 
    $finalUrl = curl_getinfo($ch, CURLINFO_EFFECTIVE_URL);
    if (strpos($finalUrl, 'ViewCustomer') !== false) {
        return [
            'success'   => true,
            'message'   => 'Personal customer created successfully',
            'final_url' => $finalUrl,
        ];
    }

    if (strpos($finalUrl, 'NewCustomer') === false) {
        return [
            'success'   => true,
            'message'   => 'Personal customer created successfully',
            'final_url' => $finalUrl,
        ];
    }

    return [
        'success' => false,
        'error' => $decoded['error'] ?? 'Failed to create personal customer',
        'raw' => substr((string)$response, 0, 200),
    ];
}

// --- 4. FIND OR CREATE CUSTOMER ----------------------------------------------

function findOrCreateCustomer(\CurlHandle $ch, string $afm): array {
    // Ίδιο αίτημα, ίδιο ΑΦΜ → ίδια απάντηση. Η έκδοση το ζητούσε δύο φορές.
    static $memo = [];
    if (isset($memo[$afm])) return $memo[$afm];

    $existing = searchCustomer($ch, $afm);
    if ($existing) {
        // ΠΑΝΤΑ με στοιχεία, όχι μόνο για τους νεοδημιουργημένους: το UI καλεί
        // αυτή τη διαδρομή για να συμπληρώσει επωνυμία/διεύθυνση/πόλη/ΤΚ.
        $taxis = getFromTaxisnet($ch, $afm);
        $info  = customerInfo($ch, $afm);
        $recName   = (string)($existing['name'] ?? '');
        $taxisName = (string)($taxis['name'] ?? '');
        return $memo[$afm] = [
            'success' => true, 'status' => 'found',
            'code' => $existing['code'], 'vat' => $afm,
            'info' => $info,
            'record_name' => $recName,
            'taxis_name'  => $taxisName,
            // Η καρτέλα στο e-timologio γράφει άλλη επωνυμία από το Taxisnet
            // (μετονομασία, παλιά καταχώρηση με το χέρι). Το UI το δείχνει και
            // προτείνει ενημέρωση — δεν το αλλάζουμε σιωπηλά στην ΑΑΔΕ.
            'name_mismatch' => $recName !== '' && $taxisName !== ''
                && custNameNorm($recName) !== custNameNorm($taxisName),
        ];
    }

    $info = getFromTaxisnet($ch, $afm);
    if (!$info || trim((string)$info['name']) === '') {
        return ['success' => false, 'status' => 'error', 'error' => 'Το ΑΦΜ ' . $afm . ' δεν βρέθηκε στο Taxisnet'];
    }

    $created = createCustomer($ch, $afm, $info);
    if (!$created) {
        return ['success' => false, 'status' => 'error', 'error' => 'Αποτυχία καταχώρησης πελάτη στο e-timologio'];
    }
    // Νέος πελάτης στην ΑΑΔΕ = η λίστα πελατών της μνήμης δεν ισχύει πια.
    if (defined('COMPANY_VAT')) cacheMarkDirty(COMPANY_VAT, ['customers']);

    $new = searchCustomer($ch, $afm);
    return $memo[$afm] = ['success' => true, 'status' => 'created', 'code' => $new['code'] ?? null, 'vat' => $afm,
            'info' => $info, 'record_name' => (string)($new['name'] ?? $info['name']),
            'taxis_name' => (string)$info['name'], 'name_mismatch' => false];
}

/**
 * Η επωνυμία που ΠΡΕΠΕΙ να γράψει το παραστατικό για ελληνικό ΑΦΜ.
 *
 * Το σφάλμα που διορθώνει: η φόρμα έστελνε ό,τι είχε το πεδίο «Επωνυμία» — που
 * μπορούσε να είναι του ΠΡΟΗΓΟΥΜΕΝΟΥ πελάτη (άλλαξε το ΑΦΜ, η επωνυμία έμεινε),
 * του πρώτου πελάτη μιας λίστας, ή μισογραμμένη. Η οριστική έκδοση έβγαινε με
 * ΑΦΜ ενός και επωνυμία άλλου. Σειρά: Taxisnet (επίσημο μητρώο) → καρτέλα
 * πελάτη στο e-timologio → ό,τι έγραψε ο χρήστης.
 */
function authoritativeCounterpart(\CurlHandle $ch, string $afm): array {
    $t = getFromTaxisnet($ch, $afm);
    if ($t && $t['name'] !== '') return ['source' => 'taxis'] + $t;
    $rec = searchCustomer($ch, $afm);
    if ($rec && $rec['name'] !== '') {
        return ['name' => $rec['name'], 'address' => $rec['address'], 'city' => $rec['city'], 'zip' => '', 'source' => 'record'];
    }
    return ['name' => '', 'address' => '', 'city' => '', 'zip' => '', 'source' => ''];
}

// --- 4b. CUSTOMER/INVOICE LIST HELPERS --------------------------------------

function htmlText(string $html): string {
    $text = html_entity_decode(strip_tags($html), ENT_QUOTES | ENT_HTML5, 'UTF-8');
    $text = preg_replace('/\s+/u', ' ', $text ?? '');
    return trim((string)$text);
}

function htmlInputValue(string $html, string $name): string {
    $qName = preg_quote($name, '/');

    if (preg_match('/<input[^>]*name="' . $qName . '"[^>]*value="([^"]*)"[^>]*>/i', $html, $m)) {
        return html_entity_decode($m[1], ENT_QUOTES | ENT_HTML5, 'UTF-8');
    }
    if (preg_match('/<input[^>]*value="([^"]*)"[^>]*name="' . $qName . '"[^>]*>/i', $html, $m)) {
        return html_entity_decode($m[1], ENT_QUOTES | ENT_HTML5, 'UTF-8');
    }
    return '';
}

function extractTableRows(string $html, string $tableId): array {
    $qId = preg_quote($tableId, '/');
    if (!preg_match('/<table[^>]*id="' . $qId . '"[^>]*>(.*?)<\/table>/is', $html, $tableMatch)) {
        return [];
    }

    $tableHtml = $tableMatch[1];
    
    // First try to extract from tbody (standard case)
    if (preg_match('/<tbody[^>]*>(.*?)<\/tbody>/is', $tableHtml, $tbodyMatch)) {
        $bodyContent = $tbodyMatch[1];
    } else {
        // Fallback: extract all tr elements directly from table
        $bodyContent = $tableHtml;
    }

    preg_match_all('/<tr[^>]*>(.*?)<\/tr>/is', $bodyContent, $rowMatches);
    $rows = [];
    foreach ($rowMatches[1] as $rowHtml) {
        preg_match_all('/<td[^>]*>(.*?)<\/td>/is', $rowHtml, $cellMatches);
        if (!empty($cellMatches[1])) {
            // Skip header rows (those with only 1-2 cells or containing <th> instead of <td>)
            if (count($cellMatches[1]) > 2 && !preg_match('/<th/i', $rowHtml)) {
                $rows[] = [
                    'html'  => $rowHtml,
                    'cells' => $cellMatches[1],
                ];
            }
        }
    }
    return $rows;
}

function toSearchDate(string $value, string $fallback): string {
    $value = trim($value);
    if ($value === '') return $fallback;

    if (preg_match('/^\d{2}\/\d{2}\/\d{4}$/', $value)) {
        return $value;
    }
    if (preg_match('/^(\d{4})-(\d{2})-(\d{2})$/', $value, $m)) {
        return $m[3] . '/' . $m[2] . '/' . $m[1];
    }
    return $fallback;
}

function listCustomers(
    \CurlHandle $ch,
    string $customerVat = '',
    string $customerCode = '',
    string $customerName = '',
    bool $all = false,
    int $pageSize = 1000,
    int $maxPages = 20
): array {
    $pageSize = max(1, min(1000, $pageSize));
    $maxPages = max(1, min(200, $maxPages));

    $state = [
        'NextPartitionKey'                    => '',
        'NextRowKey'                          => '',
        'continuationToken.continuationToken' => '',
        'PrevCustomerCode'                    => '',
        'PrevCustomerVat'                     => '',
        'PrevCustomerName'                    => '',
    ];

    $token = getToken($ch, BASE_URL . '/customer/ListCustomers');
    if ($token === '') {
        return ['success' => false, 'error' => 'Could not load customer search form'];
    }

    $seen = [];
    $customers = [];
    $pages = 0;

    while ($pages < $maxPages) {
        $pages++;

        $html = curlPost($ch, BASE_URL . '/customer/SearchCustomers', [
            'Language'                            => 'el-GR',
            'CompanyVat'                          => COMPANY_VAT,
            'CustomerVat'                         => $customerVat,
            'CustomerCode'                        => $customerCode,
            'CustomerName'                        => $customerName,
            'NextPartitionKey'                    => $state['NextPartitionKey'],
            'NextRowKey'                          => $state['NextRowKey'],
            'continuationToken.continuationToken' => $state['continuationToken.continuationToken'],
            'totalFechedRows'                     => (string)$pageSize,
            'PrevCustomerCode'                    => $state['PrevCustomerCode'],
            'PrevCustomerVat'                     => $state['PrevCustomerVat'],
            'PrevCustomerName'                    => $state['PrevCustomerName'],
            'btnSearch'                           => 'btnSearch',
            '__RequestVerificationToken'          => $token,
        ]);

        $rows = extractTableRows($html, 'tblCustomers');
        foreach ($rows as $row) {
            $cols = array_map('htmlText', $row['cells']);
            if (count($cols) < 7) continue;

            $customer = [
                'row_no'  => $cols[0],
                'code'    => $cols[1],
                'type'    => $cols[2],
                'vat'     => $cols[3],
                'name'    => $cols[4],
                'address' => $cols[5],
                'city'    => $cols[6],
            ];

            if (preg_match('/deleteCustomer\(\'([^\']+)\',\s*\'([^\']+)\'\)/', $row['html'], $m)) {
                $customer['company_vat'] = $m[1];
                $customer['delete_code'] = $m[2];
            }
            // Η λίστα της ΑΑΔΕ ΔΕΝ έχει Τ.Κ., email, τηλέφωνα, ΔΟΥ — μόνο η σελίδα
            // του πελάτη. Κρατάμε τη διεύθυνσή της για να τα διαβάσουμε (βλ.
            // enrichCustomerDetails)· δεν φεύγει ποτέ προς τον browser.
            if (preg_match('/href="([^"]*\/Customer\/viewcustomer\?[^"]+)"/i', $row['html'], $mv)) {
                $customer['view_url'] = html_entity_decode($mv[1], ENT_QUOTES | ENT_HTML5, 'UTF-8');
            }

            $key = $customer['code'] . '|' . $customer['vat'];
            if (!isset($seen[$key])) {
                $seen[$key] = true;
                $customers[] = $customer;
            }
        }

        $nextState = [
            'NextPartitionKey'                    => htmlInputValue($html, 'NextPartitionKey'),
            'NextRowKey'                          => htmlInputValue($html, 'NextRowKey'),
            'continuationToken.continuationToken' => htmlInputValue($html, 'continuationToken.continuationToken'),
            'PrevCustomerCode'                    => htmlInputValue($html, 'PrevCustomerCode'),
            'PrevCustomerVat'                     => htmlInputValue($html, 'PrevCustomerVat'),
            'PrevCustomerName'                    => htmlInputValue($html, 'PrevCustomerName'),
        ];

        $hasNext = $nextState['NextPartitionKey'] !== ''
            || $nextState['NextRowKey'] !== ''
            || $nextState['continuationToken.continuationToken'] !== '';

        if (!$all || !$hasNext || $nextState === $state) {
            $state = $nextState;
            break;
        }

        $state = $nextState;
    }

    return [
        'success'       => true,
        'count'         => count($customers),
        'pages_fetched' => $pages,
        'has_next_page' => ($state['NextPartitionKey'] !== ''
            || $state['NextRowKey'] !== ''
            || $state['continuationToken.continuationToken'] !== ''),
        'customers'     => $customers,
    ];
}

function htmlSelectedValue(string $html, string $selectName): string {
    $qName = preg_quote($selectName, '/');
    if (!preg_match('/<select[^>]*name="' . $qName . '"[^>]*>(.*?)<\/select>/is', $html, $m)) {
        return '';
    }
    $block = $m[1];
    if (preg_match('/<option[^>]*selected[^>]*value="([^"]*)"/i', $block, $o)) {
        return html_entity_decode($o[1], ENT_QUOTES | ENT_HTML5, 'UTF-8');
    }
    return '';
}

function findCustomerViewUrl(
    \CurlHandle $ch,
    string $customerVat = '',
    string $customerCode = ''
): array {
    if ($customerVat === '' && $customerCode === '') {
        return ['success' => false, 'error' => 'Customer VAT or customer code is required'];
    }

    $token = getToken($ch, BASE_URL . '/customer/ListCustomers');
    if ($token === '') {
        return ['success' => false, 'error' => 'Could not load customer search form'];
    }

    $html = curlPost($ch, BASE_URL . '/customer/SearchCustomers', [
        'Language'                            => 'el-GR',
        'CompanyVat'                          => COMPANY_VAT,
        'CustomerVat'                         => $customerVat,
        'CustomerCode'                        => $customerCode,
        'CustomerName'                        => '',
        'NextPartitionKey'                    => '',
        'NextRowKey'                          => '',
        'continuationToken.continuationToken' => '',
        'totalFechedRows'                     => '1000',
        'PrevCustomerCode'                    => '',
        'PrevCustomerVat'                     => '',
        'PrevCustomerName'                    => '',
        'btnSearch'                           => 'btnSearch',
        '__RequestVerificationToken'          => $token,
    ]);

    $rows = extractTableRows($html, 'tblCustomers');
    $matches = [];
    foreach ($rows as $row) {
        $cols = array_map('htmlText', $row['cells']);
        if (count($cols) < 4) continue;

        $code = trim($cols[1] ?? '');
        $vat  = trim($cols[3] ?? '');
        if ($customerCode !== '' && $code !== $customerCode) continue;
        if ($customerVat !== '' && $vat !== $customerVat) continue;

        if (!preg_match('/href="([^\"]*\/Customer\/viewcustomer\?[^\"]+)"/i', $row['html'], $m)) {
            continue;
        }

        $viewUrl = html_entity_decode($m[1], ENT_QUOTES | ENT_HTML5, 'UTF-8');
        if (strpos($viewUrl, 'http') !== 0) {
            $viewUrl = 'https://mydata.aade.gr' . $viewUrl;
        }

        $matches[] = [
            'customer_code' => $code,
            'customer_vat'  => $vat,
            'view_url'      => $viewUrl,
        ];
    }

    if (count($matches) === 0) {
        return [
            'success' => false,
            'error' => 'Customer not found in search results',
            'target_vat' => $customerVat,
            'target_code' => $customerCode,
        ];
    }

    if (count($matches) > 1) {
        return [
            'success' => false,
            'error' => 'Ambiguous customer selection: multiple exact matches found',
            'target_vat' => $customerVat,
            'target_code' => $customerCode,
            'matches' => array_slice($matches, 0, 10),
            'match_count' => count($matches),
        ];
    }

    return ['success' => true] + $matches[0];
}

function deleteCustomerBySelector(
    \CurlHandle $ch,
    string $customerVat = '',
    string $customerCode = ''
): array {
    $located = findCustomerViewUrl($ch, $customerVat, $customerCode);
    if (empty($located['success'])) {
        return $located;
    }

    $resolvedCode = (string)($located['customer_code'] ?? '');
    $resolvedVat  = (string)($located['customer_vat'] ?? '');
    $viewUrl      = (string)($located['view_url'] ?? '');

    if ($resolvedCode === '' || $viewUrl === '') {
        return ['success' => false, 'error' => 'Could not resolve customer identity for deletion'];
    }

    $viewHtml = curlGet($ch, $viewUrl);
    $viewCode = htmlInputValue($viewHtml, 'customer.CustomerCode');
    $viewVat  = htmlInputValue($viewHtml, 'customer.CustomerVat');

    if ($customerCode !== '' && $viewCode !== $customerCode) {
        return [
            'success' => false,
            'error' => 'Guard check failed: mismatched customer code before delete',
            'expected_code' => $customerCode,
            'found_code' => $viewCode,
        ];
    }
    if ($customerVat !== '' && $viewVat !== $customerVat) {
        return [
            'success' => false,
            'error' => 'Guard check failed: mismatched customer VAT before delete',
            'expected_vat' => $customerVat,
            'found_vat' => $viewVat,
        ];
    }

    $deleted = deleteCustomerByCode($ch, $resolvedCode);
    $deleted['customer_code'] = $resolvedCode;
    $deleted['customer_vat'] = $resolvedVat;
    $deleted['view_code'] = $viewCode;
    $deleted['view_vat'] = $viewVat;
    return $deleted;
}

function updateCustomer(
    \CurlHandle $ch,
    string $customerVat = '',
    string $customerCode = '',
    string $phone1 = '',
    string $phone2 = '',
    string $email = '',
    string $jobDescription = '',
    string $address = '',
    string $city = '',
    string $zip = '',
    string $doy = '',
    string $name = ''
): array {
    $hasChanges = $phone1 !== '' || $phone2 !== '' || $email !== '' || $jobDescription !== ''
        || $address !== '' || $city !== '' || $zip !== '' || $doy !== '' || $name !== '';
    if (!$hasChanges) {
        return ['success' => false, 'error' => 'At least one update field is required'];
    }

    $located = findCustomerViewUrl($ch, $customerVat, $customerCode);
    if (empty($located['success'])) {
        return $located;
    }

    $viewUrl = $located['view_url'];
    $viewBefore = curlGet($ch, $viewUrl);
    $beforeVat = htmlInputValue($viewBefore, 'customer.CustomerVat');
    $beforeCode = htmlInputValue($viewBefore, 'customer.CustomerCode');
    if ($customerVat !== '' && $beforeVat !== $customerVat) {
        return [
            'success' => false,
            'error'   => 'Guard check failed: mismatched customer VAT',
            'expected_vat' => $customerVat,
            'found_vat'    => $beforeVat,
        ];
    }
    if ($customerCode !== '' && $beforeCode !== $customerCode) {
        return [
            'success' => false,
            'error'   => 'Guard check failed: mismatched customer code',
            'expected_code' => $customerCode,
            'found_code'    => $beforeCode,
        ];
    }

    if (!preg_match('/href="([^\"]*\/customer\/editcustomer\?[^\"]+)"/i', $viewBefore, $m)) {
        return ['success' => false, 'error' => 'Could not find customer edit link'];
    }
    $editUrl = html_entity_decode($m[1], ENT_QUOTES | ENT_HTML5, 'UTF-8');
    if (strpos($editUrl, 'http') !== 0) {
        $editUrl = 'https://mydata.aade.gr' . $editUrl;
    }

    $editHtml = curlGet($ch, $editUrl);
    if (!preg_match('/<form[^>]*id="myform"[^>]*action="([^"]+)"/i', $editHtml, $f)) {
        return ['success' => false, 'error' => 'Could not find customer update form action'];
    }

    $action = html_entity_decode($f[1], ENT_QUOTES | ENT_HTML5, 'UTF-8');
    if (strpos($action, 'http') !== 0) {
        $action = 'https://mydata.aade.gr' . $action;
    }

    $payload = [
        'customer.CompanyVAT'       => htmlInputValue($editHtml, 'customer.CompanyVAT'),
        'customer.EncrCustomerCode' => htmlInputValue($editHtml, 'customer.EncrCustomerCode'),
        'customer.Language'         => htmlInputValue($editHtml, 'customer.Language') !== '' ? htmlInputValue($editHtml, 'customer.Language') : 'el-GR',
        'customer.CustomerType'     => htmlSelectedValue($editHtml, 'customer.CustomerType') !== '' ? htmlSelectedValue($editHtml, 'customer.CustomerType') : htmlInputValue($editHtml, 'customer.CustomerType'),
        'customer.Country'          => htmlSelectedValue($editHtml, 'customer.Country') !== '' ? htmlSelectedValue($editHtml, 'customer.Country') : htmlInputValue($editHtml, 'customer.Country'),
        'customer.isB2GCustomer'    => htmlInputValue($editHtml, 'customer.isB2GCustomer') !== '' ? htmlInputValue($editHtml, 'customer.isB2GCustomer') : 'false',
        'customer.CustomerCode'     => htmlInputValue($editHtml, 'customer.CustomerCode'),
        'customer.CustomerVat'      => htmlInputValue($editHtml, 'customer.CustomerVat'),
        'customer.CustomerName'     => htmlInputValue($editHtml, 'customer.CustomerName'),
        'customer.JobDescription'   => htmlInputValue($editHtml, 'customer.JobDescription'),
        'customer.CustomerAddress'  => htmlInputValue($editHtml, 'customer.CustomerAddress'),
        'customer.CustomerCity'     => htmlInputValue($editHtml, 'customer.CustomerCity'),
        'customer.CustomerZipCode'  => htmlInputValue($editHtml, 'customer.CustomerZipCode'),
        'customer.Doy'              => htmlInputValue($editHtml, 'customer.Doy'),
        'customer.CustomerEmail'    => htmlInputValue($editHtml, 'customer.CustomerEmail'),
        'customer.CustomerPhone1'   => htmlInputValue($editHtml, 'customer.CustomerPhone1'),
        'customer.CustomerPhone2'   => htmlInputValue($editHtml, 'customer.CustomerPhone2'),
        '__RequestVerificationToken'=> getToken($ch, $editUrl),
    ];

    if ($phone1 !== '') $payload['customer.CustomerPhone1'] = $phone1;
    if ($phone2 !== '') $payload['customer.CustomerPhone2'] = $phone2;
    if ($email !== '') $payload['customer.CustomerEmail'] = $email;
    if ($jobDescription !== '') $payload['customer.JobDescription'] = $jobDescription;
    if ($address !== '') $payload['customer.CustomerAddress'] = $address;
    if ($city !== '') $payload['customer.CustomerCity'] = $city;
    if ($zip !== '') $payload['customer.CustomerZipCode'] = $zip;
    if ($doy !== '') $payload['customer.Doy'] = $doy;
    if ($name !== '') $payload['customer.CustomerName'] = $name;

    $response = curlPost($ch, $action, $payload);
    $finalUrl = curl_getinfo($ch, CURLINFO_EFFECTIVE_URL);

    $viewAfter = curlGet($ch, $viewUrl);

    $after = [
        'customer_code' => htmlInputValue($viewAfter, 'customer.CustomerCode'),
        'customer_vat'  => htmlInputValue($viewAfter, 'customer.CustomerVat'),
        'name'          => htmlInputValue($viewAfter, 'customer.CustomerName'),
        'phone1'        => htmlInputValue($viewAfter, 'customer.CustomerPhone1'),
        'phone2'        => htmlInputValue($viewAfter, 'customer.CustomerPhone2'),
        'email'         => htmlInputValue($viewAfter, 'customer.CustomerEmail'),
        'address'       => htmlInputValue($viewAfter, 'customer.CustomerAddress'),
        'city'          => htmlInputValue($viewAfter, 'customer.CustomerCity'),
        'zip'           => htmlInputValue($viewAfter, 'customer.CustomerZipCode'),
        'doy'           => htmlInputValue($viewAfter, 'customer.Doy'),
    ];

    $ok = stripos($finalUrl, '/Customer/ViewCustomer') !== false;
    if ($customerVat !== '' && $after['customer_vat'] !== $customerVat) {
        $ok = false;
    }
    if ($customerCode !== '' && $after['customer_code'] !== $customerCode) {
        $ok = false;
    }

    return [
        'success'      => $ok,
        'message'      => $ok ? 'Customer updated successfully' : 'Customer update could not be verified',
        'view_url'     => $viewUrl,
        'edit_url'     => $editUrl,
        'action'       => $action,
        'final_url'    => $finalUrl,
        'target_vat'   => $customerVat,
        'target_code'  => $customerCode,
        'after'        => $after,
        'raw'          => $ok ? null : substr((string)$response, 0, 500),
    ];
}

function deleteCustomerByVat(\CurlHandle $ch, string $customerVat): array {
    if ($customerVat === '') {
        return ['success' => false, 'error' => 'Missing customer VAT'];
    }

    return deleteCustomerBySelector($ch, $customerVat, '');
}

function searchInvoices(
    \CurlHandle $ch,
    string $issueDateFrom = '',
    string $issueDateTo = '',
    string $invoiceType = '',
    string $mark = '',
    string $series = '',
    string $buyerVat = '',
    string $invoiceStatus = '0',
    bool $searchCounterpart = false,
    bool $searchB2G = false
): array {
    $today = date('d/m/Y');
    $fromDefault = date('01/m/Y');
    $issueDateFrom = toSearchDate($issueDateFrom, $fromDefault);
    $issueDateTo   = toSearchDate($issueDateTo, $today);

    $token = getToken($ch, BASE_URL . '/invoice/ListInvoices');
    if ($token === '') {
        return ['success' => false, 'error' => 'Could not load invoice search form'];
    }

    $html = curlPost($ch, BASE_URL . '/invoice/SearchInvoices', [
        'invoiveFormat'              => '1',
        'Mark'                       => $mark,
        'IssueDateFrom'              => $issueDateFrom,
        'IssueDateTo'                => $issueDateTo,
        'InvoiceType'                => $invoiceType,
        'Series'                     => $series,
        'BuyerVatNumber'             => $buyerVat,
        'searchCancelledInvoices'    => in_array($invoiceStatus, ['0', '1', '2'], true) ? $invoiceStatus : '0',
        'searchB2GInvoices'          => $searchB2G ? 'true' : 'false',
        'searchCounterpart'          => $searchCounterpart ? 'true' : 'false',
        'btnSearch'                  => 'btnSearch',
        '__RequestVerificationToken' => $token,
    ]);

    $rows = extractTableRows($html, 'tblInvoices');
    $items = [];
    foreach ($rows as $row) {
        $cols = array_map('htmlText', $row['cells']);
        if (count($cols) < 11) continue;

        $markValue = $cols[1] ?? '';
        if (preg_match('/PrintInvoice2PdfNew\?mark=([0-9]+)/', $row['html'], $m)) {
            $markValue = $m[1];
        }
        // Η «Προβολή» της γραμμής: η ΜΟΝΗ σελίδα που δίνει την επωνυμία του
        // λήπτη για κάθε τύπο (και πιστωτικά). Κρατιέται μόνο στον server.
        $viewK = preg_match('/viewinvoice\?k=([A-Za-z0-9_\-]+)/i', $row['html'], $mv) ? $mv[1] : '';

        $items[] = [
            'row_no'      => $cols[0] ?? '',
            'mark'        => $markValue,
            'type'        => $cols[2] ?? '',
            'issue_date'  => ($cols[4] ?? '') !== '' ? ($cols[4] ?? '') : ($cols[3] ?? ''),
            'series'      => $cols[5] ?? '',
            'aa'          => $cols[6] ?? '',
            'buyer_vat'   => $cols[7] ?? '',
            'net_value'   => $cols[8] ?? '',
            'vat_value'   => $cols[9] ?? '',
            'total'       => $cols[10] ?? '',
            'status'      => $invoiceStatus,
            'columns'    => $cols,
            'view_k'      => $viewK,
        ];
    }

    return [
        'success'         => true,
        'count'           => count($items),
        'issue_date_from' => $issueDateFrom,
        'issue_date_to'   => $issueDateTo,
        'invoice_type'    => $invoiceType,
        'invoice_status'  => $invoiceStatus,
        'invoices'        => $items,
    ];
}

/**
 * Η επωνυμία του λήπτη ενός εκδοθέντος παραστατικού, από τη σελίδα «Προβολή».
 *
 * Ο κατάλογος της ΑΑΔΕ έχει μόνο ΑΦΜ. Για πελάτη ΧΩΡΙΣ ΑΦΜ (ιδιώτη σε ΑΠΥ ή
 * πιστωτικό λιανικής) δεν υπάρχει τίποτα να αντιστοιχίσουμε με το πελατολόγιο,
 * και η στήλη έμενε «—». `null` = δεν απάντησε (ξαναδοκιμάζεται)· `''` = το
 * παραστατικό όντως δεν έχει όνομα (δεν ξαναρωτάμε ποτέ).
 */
function invoiceCounterpartName(\CurlHandle $ch, string $viewK): ?string {
    if ($viewK === '') return null;
    $html = curlGet($ch, BASE_URL . '/Invoice/viewinvoice?k=' . rawurlencode($viewK));
    if ($html === '' || stripos($html, 'counterpartData') === false) return null;
    if (!preg_match('/<input[^>]*\bid="counterpartData"[^>]*>/i', $html, $m)) return '';
    if (!preg_match('/\bvalue="([^"]*)"/i', $m[0], $v)) return '';
    return trim(html_entity_decode($v[1], ENT_QUOTES | ENT_HTML5, 'UTF-8'));
}

/**
 * Συμπληρώνει `counterpart_name` στις γραμμές του καταλόγου.
 *
 * Σειρά: μόνιμη μνήμη ανά ΜΑΡΚ (`docnames`) → πελατολόγιο → «Προβολή» της ΑΑΔΕ.
 * Ένα εκδοθέν παραστατικό δεν αλλάζει λήπτη, οπότε κάθε ΜΑΡΚ ρωτιέται ΜΙΑ φορά
 * σε όλη του τη ζωή. Το χρονικό όριο κρατά την πρώτη φόρτωση σύντομη· ό,τι δεν
 * πρόλαβε επιστρέφει στο `names_pending` και το ζητά η σελίδα στο παρασκήνιο.
 */
function enrichInvoiceNames(\CurlHandle $ch, array &$result, float $budget = 6.0): void {
    if (!defined('COMPANY_VAT') || COMPANY_VAT === '' || empty($result['invoices'])) return;
    $known = [];
    try { $known = (array)((cache_get(COMPANY_VAT, 'docnames') ?? [])['rows'] ?? []); } catch (\Throwable $e) {}
    $custNames = [];
    try {
        foreach ((cache_get(COMPANY_VAT, 'customers')['rows'] ?? []) as $c) {
            $v = trim((string)($c['vat'] ?? $c['customer_vat'] ?? ''));
            $n = trim((string)($c['name'] ?? $c['customer_name'] ?? ''));
            if ($v !== '' && $n !== '') $custNames[$v] = $n;
        }
    } catch (\Throwable $e) {}

    $t0 = microtime(true);
    $changed = false;
    $pending = 0;
    foreach ($result['invoices'] as &$iv) {
        $mk  = (string)($iv['mark'] ?? '');
        $vat = trim((string)($iv['buyer_vat'] ?? ''));
        if ($mk === '') continue;
        if (isset($known[$mk])) {
            if ((string)$known[$mk] !== '') $iv['counterpart_name'] = (string)$known[$mk];
            continue;
        }
        if ($vat !== '' && isset($custNames[$vat])) { $iv['counterpart_name'] = $custNames[$vat]; continue; }
        if (microtime(true) - $t0 > $budget) { $pending++; continue; }
        $name = null;
        try { $name = invoiceCounterpartName($ch, (string)($iv['view_k'] ?? '')); } catch (\Throwable $e) {}
        if ($name === null) { $pending++; continue; }
        $known[$mk] = $name;
        $changed = true;
        if ($name !== '') $iv['counterpart_name'] = $name;
    }
    unset($iv);
    if ($changed) { try { cache_set(COMPANY_VAT, 'docnames', $known); } catch (\Throwable $e) {} }
    $result['names_pending'] = $pending;
}

/** Το `k` της «Προβολής» είναι κλειδί συνεδρίας στην ΑΑΔΕ — δεν φεύγει στον browser. */
function stripViewKeys(array &$result): void {
    foreach (($result['invoices'] ?? []) as $i => $iv) unset($result['invoices'][$i]['view_k']);
}

/** Μια επωνυμία που ΞΕΡΟΥΜΕ ήδη (π.χ. από την έκδοση) δεν χρειάζεται ερώτηση στην ΑΑΔΕ. */
function rememberInvoiceName(string $accountVat, string $mark, string $name): void {
    $name = trim($name);
    if ($accountVat === '' || $mark === '' || $name === '') return;
    try {
        $known = (array)((cache_get($accountVat, 'docnames') ?? [])['rows'] ?? []);
        if ((string)($known[$mark] ?? '') === $name) return;
        $known[$mark] = $name;
        cache_set($accountVat, 'docnames', $known);
    } catch (\Throwable $e) {}
}

function searchTempInvoices(
    \CurlHandle $ch,
    string $saveDateFrom = '',
    string $saveDateTo = '',
    string $invoiceType = '',
    string $buyerVat = '',
    string $tempInvoiceId = ''
): array {
    $today = date('d/m/Y');
    $fromDefault = date('01/m/Y');
    $saveDateFrom = toSearchDate($saveDateFrom, $fromDefault);
    $saveDateTo   = toSearchDate($saveDateTo, $today);

    // The temp-invoice list page (/tempinvoice/TempInvoices) already server-renders
    // the FULL table (DataTables paginates client-side). The POST /SearchTempInvoices
    // filter returns an empty grid, so we parse the GET page and filter here.
    $html = curlGet($ch, BASE_URL . '/tempinvoice/TempInvoices');
    $rows = extractTableRows($html, 'tblTempInvoices');

    $fromTs = strtotime(str_replace('/', '-', $saveDateFrom) . ' 00:00:00');
    $toTs   = strtotime(str_replace('/', '-', $saveDateTo)   . ' 23:59:59');

    $items = [];
    foreach ($rows as $row) {
        $cols = array_map('htmlText', $row['cells']);
        if (count($cols) < 6) continue;

        $item = [
            'row_no'    => $cols[0] ?? '',
            'temp_id'   => $cols[1] ?? '',
            'save_date' => $cols[2] ?? '',
            'buyer_vat' => $cols[3] ?? '',
            'type'      => $cols[4] ?? '',
            'series'    => $cols[5] ?? '',
            'columns'   => $cols,
        ];

        if (preg_match('/deleteTempInvoice\(\'([^\']+)\',\s*\'([^\']+)\'\)/', $row['html'], $m)) {
            $item['temp_id'] = $m[1];
            $item['seller_vat'] = $m[2];
        }
        // The row's "edit" link carries the ENCRYPTED tempInvoiceId token — needed to
        // fetch the draft's model (/Invoice/TempInvoice?encTempInvoiceId=…) for a universal
        // preview that works for ANY draft, incl. ones created directly in e-timologio.
        if (preg_match('/NewInvoiceByTmpInvoice\?tempInvoiceId=([A-Za-z0-9_\-]+)/', $row['html'], $me)) {
            $item['enc_id'] = $me[1];
        }

        // Client-side filters (save-date range, buyer VAT, type, temp id).
        $sd = strtotime(str_replace('/', '-', $item['save_date']));
        if ($sd !== false && (($fromTs && $sd < $fromTs) || ($toTs && $sd > $toTs))) continue;
        if ($buyerVat !== '' && strpos($item['buyer_vat'], $buyerVat) === false) continue;
        if ($invoiceType !== '' && strpos($item['type'], $invoiceType) === false) continue;
        if ($tempInvoiceId !== '' && $item['temp_id'] !== $tempInvoiceId) continue;

        $items[] = $item;
    }

    return [
        'success'        => true,
        'count'          => count($items),
        'save_date_from' => $saveDateFrom,
        'save_date_to'   => $saveDateTo,
        'temp_invoices'  => $items,
    ];
}

// UNIVERSAL preview of ANY saved draft (incl. ones created directly in e-timologio):
// 1) fetch the draft's stored model via /Invoice/TempInvoice?encTempInvoiceId=<encId>
//    (the same JSON the edit page loads), 2) reshape that DB model into the exact
// «postable» model PrintPreviewInvoice2PdfNew expects (a whitelist — the raw model
// carries extra fields that trigger a stricter validation demanding BtgRequestId /
// *Countries / … which our clean shape never sends), 3) POST it → real AADE PDF.
// Verified by capturing the endpoint + replaying the transform against a live draft.
// --- ΜΟΝΤΕΛΟ ΠΡΟΧΕΙΡΟΥ -> ΣΧΗΜΑ ΦΟΡΜΑΣ ---------------------------------------
// Το `/Invoice/TempInvoice` επιστρέφει το ΜΟΝΤΕΛΟ (πλούσιο, με nulls, `country`
// ως αριθμητικό enum, `itemId` = 0), ενώ το `PrintPreviewInvoice2PdfNew`
// τροφοδοτείται από τη ΦΟΡΜΑ, που στέλνει ένα στενό σύνολο πεδίων με strings και
// μηδενικά. Δίνοντάς του το μοντέλο αυτούσιο, η ΑΑΔΕ απαντούσε πάντα με το γενικό
// «Αδυναμία προεπισκόπησης παραστατικού».
//
// Οι δύο συναρτήσεις παρακάτω αναπαράγουν ΑΚΡΙΒΩΣ το σχήμα που καταγράφηκε από μια
// επιτυχημένη προεπισκόπηση της Έκδοσης (ίδιο πρόχειρο, ίδια σειριοποίηση), οπότε
// η μόνη διαφορά που μένει είναι η προέλευση των δεδομένων.
function tempCounterpartToForm($cp): array {
    $s = static fn($v) => $v === null ? '' : (string)$v;
    if (!is_array($cp)) $cp = [];
    // Το μοντέλο δίνει country ως enum (0 = Ελλάδα)· η φόρμα θέλει τον κωδικό ISO.
    $country = $s($cp['country'] ?? '');
    if ($country === '' || ctype_digit($country)) $country = 'GR';
    $addr = is_array($cp['address'] ?? null) ? $cp['address'] : [];
    return [
        'vatNumber'         => $s($cp['vatNumber'] ?? ''),
        'branch'            => $s($cp['branch'] ?? '0'),
        'country'           => $country,
        'name'              => $s($cp['name'] ?? ''),
        'documentIdNo'      => $s($cp['documentIdNo'] ?? ''),
        'countryDocumentId' => $s($cp['countryDocumentId'] ?? ''),
        'customerCode'      => $s($cp['customerCode'] ?? ''),
        'emailAddress'      => $s($cp['emailAddress'] ?? ''),
        'address'           => [
            'street'     => $s($addr['street'] ?? ''),
            'postalCode' => $s($addr['postalCode'] ?? ''),
            'city'       => $s($addr['city'] ?? ''),
            'number'     => $s($addr['number'] ?? '0'),
        ],
    ];
}

function tempLinesToForm($lines): array {
    if (!is_array($lines)) return [];
    $n = static fn($v) => $v === null || $v === '' ? 0 : (float)$v;
    $s = static fn($v) => $v === null ? '' : (string)$v;
    $out = [];
    foreach (array_values($lines) as $i => $l) {
        if (!is_array($l)) continue;
        $cls = [];
        foreach ((is_array($l['classifications'] ?? null) ? $l['classifications'] : []) as $c) {
            if (!is_array($c)) continue;
            $cls[] = [
                'classificationKind'     => $n($c['classificationKind'] ?? 1),
                'classificationCategory' => $s($c['classificationCategory'] ?? ''),
                'classificationType'     => $s($c['classificationType'] ?? ''),
                'amount'                 => $n($c['amount'] ?? 0),
            ];
        }
        $out[] = [
            'lineNumber'                   => $n($l['lineNumber'] ?? ($i + 1)),
            // Το μοντέλο επιστρέφει itemId = 0· η φόρμα αριθμεί από το 1.
            'itemId'                       => $n($l['itemId'] ?? 0) ?: ($i + 1),
            'itemCode'                     => $s($l['itemCode'] ?? ''),
            'itemDescr'                    => $s($l['itemDescr'] ?? ''),
            'unitPrice'                    => $n($l['unitPrice'] ?? 0),
            'vatCategory'                  => $n($l['vatCategory'] ?? 1),
            'vatExemptionCategory'         => $s($l['vatExemptionCategory'] ?? ''),
            'netValueWithoutDiscount'      => $n($l['netValueWithoutDiscount'] ?? 0),
            'discountValue'                => $n($l['discountValue'] ?? 0),
            'netValueWithDiscount'         => $n($l['netValueWithDiscount'] ?? 0),
            'vatAmount'                    => $n($l['vatAmount'] ?? 0),
            'totalValue'                   => $n($l['totalValue'] ?? 0),
            'otherMeasurementUnitTitle'    => $s($l['otherMeasurementUnitTitle'] ?? ''),
            'otherMeasurementUnitQuantity' => $s($l['otherMeasurementUnitQuantity'] ?? ''),
            'withheldAmount'               => $n($l['withheldAmount'] ?? 0),
            'stampAmount'                  => $n($l['stampAmount'] ?? 0),
            'feesAmount'                   => $n($l['feesAmount'] ?? 0),
            'otherTaxesAmount'             => $n($l['otherTaxesAmount'] ?? 0),
            'deductionsAmount'             => $n($l['deductionsAmount'] ?? 0),
            'discountAmount'               => $n($l['discountAmount'] ?? 0),
            'discountType'                 => $n($l['discountType'] ?? 1),
            'isGiftVoucher'                => 'false',
            'classifications'              => $cls,
        ];
    }
    return $out;
}

/** Οι φόροι ενός προχείρου, στη μορφή που περιμένει η φόρμα. */
function tempTaxesToForm($taxes, $fallback = null): array {
    if (!is_array($taxes) || !$taxes) $taxes = is_array($fallback) ? $fallback : [];
    $out = [];
    $id  = 1;
    foreach ($taxes as $t) {
        if (!is_array($t)) continue;
        $amount = round((float)($t['taxAmount'] ?? 0), 2);
        $type   = (int)($t['taxType'] ?? 0);
        if ($amount <= 0 || $type < 1 || $type > 5) continue;
        $out[] = [
            'id'              => $id++,
            'taxType'         => $type,
            'taxCategory'     => (string)($t['taxCategory'] ?? ''),
            'underlyingValue' => (float)($t['underlyingValue'] ?? 0),
            'taxAmount'       => (string)$amount,
            'taxNotes'        => (string)($t['taxNotes'] ?? ''),
        ];
    }
    return $out;
}

function previewTempInvoice(\CurlHandle $ch, string $encId): array {
    if ($encId === '') return ['success' => false, 'error' => 'Λείπει το αναγνωριστικό προχείρου'];
    $resp = curlGet($ch, BASE_URL . '/Invoice/TempInvoice?encTempInvoiceId=' . rawurlencode($encId));
    $data = json_decode($resp, true);
    if (!is_array($data) || empty($data['invoice']) || !is_array($data['invoice'])) {
        return ['success' => false, 'error' => 'Δεν βρέθηκε το μοντέλο του προχείρου', 'raw' => substr((string)$resp, 0, 300)];
    }
    $raw = $data['invoice'];
    $h   = is_array($raw['invoiceHeader'] ?? null) ? $raw['invoiceHeader'] : [];
    $sum = is_array($raw['invoiceSummary'] ?? null) ? $raw['invoiceSummary'] : [];
    $dn  = in_array($raw['isDeliveryNote'] ?? false, [true, 'true', 1, '1'], true);
    $sv  = static fn($v) => $v === null ? '' : (is_bool($v) ? ($v ? 'true' : 'false') : (string)$v);
    $today = date('Y-n-j');

    $clean = [
        '_invoiceType'              => $sv($raw['_invoiceType'] ?? ($h['invoiceType'] ?? '')),
        'CorrelatedInvoice'         => $sv($raw['correlatedInvoice'] ?? ''),
        'selfPricing'               => 'false',
        'toWeigh'                   => $sv($raw['toWeigh'] ?? 'false'),
        'paymentType'               => $dn ? '' : $sv($raw['paymentType'] ?? ''),
        'invoiceFormat'             => '1',
        'DispatchTime'              => $dn ? $sv($raw['dispatchTime'] ?? ($h['dispatchTime'] ?? '')) : '',
        'isDeliveryNote'            => $dn ? 'true' : 'false',
        'trans'                     => $dn ? 'true' : 'false',
        'isB2G'                     => 'false',
        'timologioIssueLanguage'    => $sv($raw['language'] ?? 'el') === 'en' ? 'en' : 'el',
        'ccr_totalNetValueWithDisc' => $dn ? '' : $sv($sum['totalNetValue']   ?? ''),
        'ccr_grossValue'            => $dn ? '' : $sv($sum['totalGrossValue']  ?? ''),
        'invoiceHeader' => [
            'series'                     => $sv($h['series'] ?? ''),
            'aa'                         => '',
            'issueDate'                  => $today,
            'vehicleNumber'              => $sv($h['vehicleNumber'] ?? ''),
            'movePurpose'                => $dn ? $sv($h['movePurpose'] ?? '') : '',
            'vatPaymentSuspension'       => $sv($h['vatPaymentSuspension'] ?? 'false'),
            'currency'                   => $dn ? '' : $sv($h['currency'] ?? '0'),
            'exchangeRate'               => $sv($h['exchangeRate'] ?? ''),
            'specialInvoiceCategoryType' => $sv($h['specialInvoiceCategoryType'] ?? ''),
            'dispatchDate'               => $dn ? $sv($h['dispatchDate'] ?? '') : '',
            'reverseDeliveryNotePurpose' => $sv($h['reverseDeliveryNotePurpose'] ?? ''),
        ],
        'issuer'       => ['vatNumber' => '', 'branch' => '0', 'country' => 'GR'],
        'counterpart'  => tempCounterpartToForm($raw['counterpart'] ?? null),
        // Οι φόροι του προχείρου ΔΕΝ επιτρέπεται να χαθούν στην προεπισκόπηση:
        // το `ccr_grossValue` παραπάνω τους περιλαμβάνει ήδη (έρχεται από το
        // `invoiceSummary`), οπότε χωρίς αυτούς το PDF δεν βγαίνει καν σωστά.
        'invoiceTaxes' => tempTaxesToForm($raw['invoiceTaxes'] ?? null,
                                          $raw['taxesTotals']['taxes'] ?? null),
        'invoiceLines' => tempLinesToForm($raw['invoiceLines'] ?? null),
        // Τα δύο πεδία που η φόρμα στέλνει πάντα (κενά) και το μοντέλο δεν έχει.
        'invoiceNotes'        => $sv($raw['invoiceNotes'] ?? ''),
        'transmissionFailure' => '',
        // Το PrintPreview ταυτοποιεί το αποθηκευμένο πρόχειρο από εδώ.
        'tempInvoiceId'       => $sv($raw['tempInvoiceId'] ?? ''),
    ];
    if ($dn && is_array($h['otherDeliveryNoteHeader'] ?? null)) {
        $clean['invoiceHeader']['otherDeliveryNoteHeader'] = $h['otherDeliveryNoteHeader'];
    }

    curlGet($ch, BASE_URL . '/invoice/newinvoice');
    $pdf = curlPostInvoice($ch, BASE_URL . '/Invoice/PrintPreviewInvoice2PdfNew', $clean);
    if (substr($pdf, 0, 4) === '%PDF') {
        return ['success' => true, 'preview' => true, 'pdf_b64' => base64_encode($pdf)];
    }
    $d2p = json_decode($pdf, true);
    return [
        'success' => false,
        'error'   => is_array($d2p) ? ($d2p['message'] ?? $d2p['genericMsg'] ?? 'render failed')
                                    : (trim($pdf) !== '' ? substr(strip_tags($pdf), 0, 300) : 'render failed'),
    ];
}

function deleteTempInvoiceById(\CurlHandle $ch, string $tempInvoiceId, string $sellerVat = ''): array {
    if ($tempInvoiceId === '') {
        return ['success' => false, 'error' => 'Missing temp invoice id'];
    }

    $response = curlPost($ch, BASE_URL . '/TempInvoice/DeleteTempInvoice', [
        'TempInvoiceId' => $tempInvoiceId,
        'SellerVAT'     => $sellerVat !== '' ? $sellerVat : COMPANY_VAT,
    ]);

    $decoded = json_decode($response, true);
    if (is_array($decoded)) {
        return ['success' => true, 'result' => $decoded];
    }

    return [
        'success' => true,
        'note'    => 'Delete request sent',
        'raw'     => substr((string)$response, 0, 500),
    ];
}

function deleteCustomerByCode(\CurlHandle $ch, string $customerCode): array {
    if ($customerCode === '') {
        return ['success' => false, 'error' => 'Missing customer code'];
    }

    $response = curlPost($ch, BASE_URL . '/Customer/DeleteCustomer', [
        'CustomerCode' => $customerCode,
        'companyVat'   => COMPANY_VAT,
    ]);

    $decoded = json_decode($response, true);
    if (is_array($decoded)) {
        return ['success' => true, 'result' => $decoded];
    }

    return [
        'success' => true,
        'note'    => 'Delete request sent',
        'raw'     => substr((string)$response, 0, 500),
    ];
}

function listSeries(\CurlHandle $ch): array {
    $html = curlGet($ch, BASE_URL . '/series/ListSeries');
    $rows = extractTableRows($html, 'tblSeries');

    $items = [];
    foreach ($rows as $row) {
        $cols = array_map('htmlText', $row['cells']);
        if (count($cols) < 6) continue;

        $item = [
            'row_no'       => $cols[0] ?? '',
            'invoice_type' => $cols[1] ?? '',
            'series_id'    => $cols[2] ?? '',
            'series_code'  => $cols[3] ?? '',
            'start_aa'     => $cols[4] ?? '',
            'description'  => $cols[5] ?? '',
        ];

        if (preg_match('/data-bound-id="([^"]+)"/', $row['html'], $m)) {
            $item['invoice_type_code'] = $m[1];
        }

        if (preg_match('/deleteSeries\(\'([^\']+)\',\s*\'([^\']+)\'\)/', $row['html'], $m)) {
            $item['company_vat'] = $m[1];
            $item['delete_id']   = $m[2];
        }

        $items[] = $item;
    }

    return [
        'success' => true,
        'count'   => count($items),
        'series'  => $items,
    ];
}

function createSeries(
    \CurlHandle $ch,
    string $invoiceType,
    string $seriesCode,
    string $startAa = '1',
    string $description = '',
    bool $isTransFailure = false,
    string $language = 'el-GR'
): array {
    if ($invoiceType === '' || $seriesCode === '') {
        return ['success' => false, 'error' => 'Invoice type and series code are required'];
    }

    $token = getToken($ch, BASE_URL . '/series/NewSeries');
    if ($token === '') {
        return ['success' => false, 'error' => 'Could not load series form'];
    }

    $response = curlPost($ch, BASE_URL . '/series/NewSeries', [
        'companyVAT'                 => COMPANY_VAT,
        'Language'                   => $language,
        '_invoiceType'               => $invoiceType,
        'code'                       => $seriesCode,
        'aa'                         => $startAa,
        'description'                => $description,
        'isTransFailure'             => $isTransFailure ? 'true' : 'false',
        '__RequestVerificationToken' => $token,
    ]);

    $finalUrl = curl_getinfo($ch, CURLINFO_EFFECTIVE_URL);
    if (stripos($finalUrl, '/series/listseries') !== false) {
        return [
            'success'      => true,
            'message'      => 'Series created successfully',
            'series_code'  => $seriesCode,
            'invoice_type' => $invoiceType,
        ];
    }

    return [
        'success' => false,
        'error'   => 'Failed to create series',
        'raw'     => substr((string)$response, 0, 500),
    ];
}

function updateSeries(
    \CurlHandle $ch,
    string $seriesId,
    string $invoiceType = '',
    string $seriesCode = '',
    string $startAa = '',
    string $description = '',
    string $language = 'el-GR'
): array {
    if ($seriesId === '') {
        return ['success' => false, 'error' => 'Missing series id'];
    }

    $seriesData = listSeries($ch);
    if (empty($seriesData['series']) || !is_array($seriesData['series'])) {
        return ['success' => false, 'error' => 'Could not load series list'];
    }

    $current = null;
    foreach ($seriesData['series'] as $row) {
        if (($row['series_id'] ?? '') === $seriesId) {
            $current = $row;
            break;
        }
    }

    if (!$current) {
        return ['success' => false, 'error' => 'Series id not found'];
    }

    $invoiceType = $invoiceType !== '' ? $invoiceType : (string)($current['invoice_type_code'] ?? '');
    $seriesCode  = $seriesCode  !== '' ? $seriesCode  : (string)($current['series_code'] ?? '');
    $startAa     = $startAa     !== '' ? $startAa     : (string)($current['start_aa'] ?? '1');
    $description = $description !== '' ? $description : (string)($current['description'] ?? '');

    if ($invoiceType === '' || $seriesCode === '') {
        return ['success' => false, 'error' => 'Could not resolve required series fields for update'];
    }

    $token = getToken($ch, BASE_URL . '/series/ListSeries');
    if ($token === '') {
        return ['success' => false, 'error' => 'Could not load series update token'];
    }

    $response = curlPost($ch, BASE_URL . '/series/updateseries', [
        'series.companyVAT'          => COMPANY_VAT,
        'series.id'                  => $seriesId,
        'series.Language'            => $language,
        'series._invoiceType'        => $invoiceType,
        'series.code'                => $seriesCode,
        'series.aa'                  => $startAa,
        'series.description'         => $description,
        '__RequestVerificationToken' => $token,
    ]);

    $finalUrl = curl_getinfo($ch, CURLINFO_EFFECTIVE_URL);
    if (stripos($finalUrl, '/series/listseries') !== false) {
        return [
            'success'      => true,
            'message'      => 'Series updated successfully',
            'series_id'    => $seriesId,
            'series_code'  => $seriesCode,
            'invoice_type' => $invoiceType,
        ];
    }

    return [
        'success' => false,
        'error'   => 'Failed to update series',
        'raw'     => substr((string)$response, 0, 500),
    ];
}

function deleteSeriesById(\CurlHandle $ch, string $id): array {
    if ($id === '') {
        return ['success' => false, 'error' => 'Missing series id'];
    }

    $response = curlPost($ch, BASE_URL . '/Series/DeleteSeries', ['id' => $id]);
    $decoded = json_decode($response, true);

    if (is_array($decoded)) {
        return ['success' => true, 'result' => $decoded];
    }

    return [
        'success' => true,
        'note'    => 'Delete request sent',
        'raw'     => substr((string)$response, 0, 500),
    ];
}

function listDeductions(\CurlHandle $ch): array {
    $html = curlGet($ch, BASE_URL . '/deduction/ListDeductions');
    $rows = extractTableRows($html, 'tblDeductions');

    $items = [];
    foreach ($rows as $row) {
        $cols = array_map('htmlText', $row['cells']);
        if (count($cols) < 5) continue;

        $item = [
            'row_no'               => $cols[0] ?? '',
            'description'          => $cols[1] ?? '',
            'percentage_or_value'  => $cols[2] ?? '',
            'value'                => $cols[3] ?? '',
            'decrease_total_paid'  => $cols[4] ?? '',
        ];

        if (preg_match('/deleteDeduction\(\'([^\']+)\'\)/', $row['html'], $m)) {
            $item['deduction_code'] = $m[1];
        }

        $items[] = $item;
    }

    return [
        'success'    => true,
        'count'      => count($items),
        'deductions' => $items,
    ];
}

function deleteDeductionByCode(\CurlHandle $ch, string $deductionCode): array {
    if ($deductionCode === '') {
        return ['success' => false, 'error' => 'Missing deduction code'];
    }

    $response = curlPost($ch, BASE_URL . '/Deduction/DeleteDeduction', [
        'DeductionCode' => $deductionCode,
    ]);
    $decoded = json_decode($response, true);

    if (is_array($decoded)) {
        return ['success' => true, 'result' => $decoded];
    }

    return [
        'success' => true,
        'note'    => 'Delete request sent',
        'raw'     => substr((string)$response, 0, 500),
    ];
}

function createDeduction(
    \CurlHandle $ch,
    string $description,
    string $amountType,
    string $amount,
    string $decreaseTotalPaid,
    string $language = 'el-GR'
): array {
    if ($description === '' || $amountType === '' || $amount === '' || $decreaseTotalPaid === '') {
        return ['success' => false, 'error' => 'Description, amount type, amount, and decrease_total_paid are required'];
    }

    $token = getToken($ch, BASE_URL . '/deduction/NewDeduction');
    if ($token === '') {
        return ['success' => false, 'error' => 'Could not load deduction form'];
    }

    $response = curlPost($ch, BASE_URL . '/deduction/NewDeduction', [
        'CompanyVAT'                 => COMPANY_VAT,
        'Language'                   => $language,
        'DeductionCode'              => '',
        'DeductionDescription'       => $description,
        'DeductionAmountType'        => $amountType,
        'DeductionAmount'            => $amount,
        'DecreaseTotalPaid'          => $decreaseTotalPaid,
        '__RequestVerificationToken' => $token,
    ]);

    $finalUrl = curl_getinfo($ch, CURLINFO_EFFECTIVE_URL);
    if (stripos($finalUrl, '/deduction/listdeductions') !== false) {
        return [
            'success'     => true,
            'message'     => 'Deduction created successfully',
            'description' => $description,
        ];
    }

    return [
        'success' => false,
        'error'   => 'Failed to create deduction',
        'raw'     => substr((string)$response, 0, 500),
    ];
}

function updateDeduction(
    \CurlHandle $ch,
    string $deductionCode,
    string $description,
    string $amountType,
    string $amount,
    string $decreaseTotalPaid,
    string $language = 'el-GR'
): array {
    if ($deductionCode === '' || $description === '' || $amountType === '' || $amount === '' || $decreaseTotalPaid === '') {
        return ['success' => false, 'error' => 'Deduction code, description, amount type, amount, and decrease_total_paid are required'];
    }

    $token = getToken($ch, BASE_URL . '/deduction/NewDeduction');
    if ($token === '') {
        return ['success' => false, 'error' => 'Could not load deduction form'];
    }

    $response = curlPost($ch, BASE_URL . '/deduction/NewDeduction', [
        'CompanyVAT'                 => COMPANY_VAT,
        'Language'                   => $language,
        'DeductionCode'              => $deductionCode,
        'DeductionDescription'       => $description,
        'DeductionAmountType'        => $amountType,
        'DeductionAmount'            => $amount,
        'DecreaseTotalPaid'          => $decreaseTotalPaid,
        '__RequestVerificationToken' => $token,
    ]);

    $finalUrl = curl_getinfo($ch, CURLINFO_EFFECTIVE_URL);
    if (stripos($finalUrl, '/deduction/listdeductions') !== false) {
        return [
            'success'        => true,
            'message'        => 'Deduction updated successfully',
            'deduction_code' => $deductionCode,
        ];
    }

    return [
        'success' => false,
        'error'   => 'Failed to update deduction',
        'raw'     => substr((string)$response, 0, 500),
    ];
}

function listProducts(\CurlHandle $ch): array {
    $html = curlGet($ch, BASE_URL . '/product/products');
    $rows = extractTableRows($html, 'tblProducts');

    $items = [];
    foreach ($rows as $row) {
        $cols = array_map('htmlText', $row['cells']);
        if (count($cols) < 10) continue;

        $item = [
            'row_no'           => $cols[0] ?? '',
            'type'             => $cols[3] ?? '',
            'category_id'      => $cols[4] ?? '',
            'category'         => $cols[5] ?? '',
            'product_code'     => $cols[6] ?? '',
            // Η στήλη «Taric Code» (κρυφή στη σελίδα της ΑΑΔΕ, αλλά γεμάτη).
            'taric'            => $cols[7] ?? '',
            'description'      => $cols[8] ?? '',
            'unit_price'       => $cols[9] ?? '',
            'vat'              => $cols[10] ?? '',
            'measurement_unit' => $cols[11] ?? '',
        ];

        if (preg_match('/btnDeleteProduct[^>]*data-id="([^"]+)"/', $row['html'], $m)) {
            $item['delete_code'] = $m[1];
        }

        $items[] = $item;
    }

    return [
        'success'  => true,
        'count'    => count($items),
        'products' => $items,
    ];
}

function deleteProductByCode(\CurlHandle $ch, string $productCode): array {
    if ($productCode === '') {
        return ['success' => false, 'error' => 'Missing product code'];
    }

    $response = curlPost($ch, BASE_URL . '/Product/Delete', [
        'PrdCode' => $productCode,
    ]);
    $decoded = json_decode($response, true);

    if (is_array($decoded)) {
        return ['success' => true, 'result' => $decoded];
    }

    return [
        'success' => true,
        'note'    => 'Delete request sent',
        'raw'     => substr((string)$response, 0, 500),
    ];
}

function listProductCategories(\CurlHandle $ch): array {
    $html = curlGet($ch, BASE_URL . '/product/productCategories');
    $rows = extractTableRows($html, 'tblPrdCategories');

    $items = [];
    foreach ($rows as $row) {
        $cols = array_map('htmlText', $row['cells']);
        if (count($cols) < 4) continue;

        $item = [
            'row_no'      => $cols[0] ?? '',
            'category_id' => $cols[1] ?? '',
            'company_vat' => $cols[2] ?? '',
            'name'        => $cols[3] ?? '',
        ];

        if (preg_match('/btnDeletePrdCategory[^>]*data-id="([^"]+)"/', $row['html'], $m)) {
            $item['delete_id'] = $m[1];
        }

        $items[] = $item;
    }

    return [
        'success'            => true,
        'count'              => count($items),
        'product_categories' => $items,
    ];
}

function deleteProductCategoryById(\CurlHandle $ch, string $id): array {
    if ($id === '') {
        return ['success' => false, 'error' => 'Missing product category id'];
    }

    $response = curlPost($ch, BASE_URL . '/Product/DeleteCategory', ['id' => $id]);
    $decoded = json_decode($response, true);

    if (is_array($decoded)) {
        return ['success' => true, 'result' => $decoded];
    }

    return [
        'success' => true,
        'note'    => 'Delete request sent',
        'raw'     => substr((string)$response, 0, 500),
    ];
}

function getCompanyProfile(\CurlHandle $ch): array {
    $html = curlGet($ch, BASE_URL . '/company/company');

    $profile = [
        'name'                    => htmlInputValue($html, 'company.Name'),
        'job_description'         => htmlInputValue($html, 'company.JobDescription'),
        'address'                 => htmlInputValue($html, 'company.Address'),
        'phone'                   => htmlInputValue($html, 'company.Phone'),
        'doy'                     => htmlInputValue($html, 'company.Doy'),
        'language'                => htmlInputValue($html, 'company.Language'),
        'logo_name'               => htmlInputValue($html, 'company.LogoName'),
        'send_email_on_issuing'   => htmlInputValue($html, 'company.SendEmailOnIssuing') === 'true',
        'digital_client'          => htmlInputValue($html, 'company.DigitalClient') === 'true',
        'websrv_taxis_username'   => htmlInputValue($html, 'company.WebSrvTaxisUserName'),
        'websrv_taxis_password'   => htmlInputValue($html, 'company.WebSrvTaxisPassoword'),
        'has_accepted_terms'      => htmlInputValue($html, 'company.HasAcceptedTerms') === 'true',
    ];

    return [
        'success' => true,
        'company' => $profile,
    ];
}

function getCompanyFromTaxis(\CurlHandle $ch): array {
    $response = curlGet($ch, BASE_URL . '/Company/GetCompanyByTaxis?' . http_build_query([
        'companyVat' => COMPANY_VAT,
    ]));

    $decoded = json_decode($response, true);
    if (is_array($decoded)) {
        return [
            'success' => true,
            'company' => $decoded,
        ];
    }

    return [
        'success' => false,
        'error'   => 'Could not decode company response',
        'raw'     => substr((string)$response, 0, 500),
    ];
}

// --- PRODUCT CRUD -------------------------------------------------------

function createProduct(
    \CurlHandle $ch,
    string $productType,
    string $productCode,
    string $productDescription,
    string $productCategory = '',
    string $taricCode = '',
    string $unitPrice = '0',
    string $vatCategory = '1',
    string $unit = '',
    string $specialType = '',
    string $feesWithVAT = '',
    string $otherTaxesWithVAT = ''
): array {
    if ($productCode === '' || $productType === '' || $productDescription === '') {
        return ['success' => false, 'error' => 'Product code, type, and description are required'];
    }

    $token = getToken($ch, BASE_URL . '/product/products');
    if ($token === '') {
        return ['success' => false, 'error' => 'Could not load product form'];
    }

    $formData = [
        'productType'           => $productType,
        'productCode'           => $productCode,
        'productCategory'       => $productCategory,
        'taricCode'             => $taricCode,
        'productDescription'    => $productDescription,
        'unitPrice'             => $unitPrice,
        'vatCategory'           => $vatCategory,
        'unit'                  => $unit,
        'specialType'           => $specialType,
        'feesWithVAT'           => $feesWithVAT,
        'otherTaxesWithVAT'     => $otherTaxesWithVAT,
        '__RequestVerificationToken' => $token,
    ];

    $response = curlPost($ch, BASE_URL . '/product/create', $formData);
    $decoded = json_decode($response, true);
    
    // Server returns JSON with success=true when product is created
    if (is_array($decoded) && ($decoded['success'] === true || $decoded['success'] === 'true')) {
        return ['success' => true, 'message' => 'Product created successfully', 'code' => $productCode];
    }

    return [
        'success' => false,
        'error'   => $decoded['message'] ?? 'Failed to create product',
        'raw'     => $decoded,
    ];
}

function updateProduct(
    \CurlHandle $ch,
    string $productCode,
    string $productType,
    string $productDescription,
    string $productCategory = '',
    string $taricCode = '',
    string $unitPrice = '0',
    string $vatCategory = '1',
    string $unit = '',
    string $specialType = '',
    string $feesWithVAT = '',
    string $otherTaxesWithVAT = ''
): array {
    if ($productCode === '' || $productType === '' || $productDescription === '') {
        return ['success' => false, 'error' => 'Product code, type, and description are required'];
    }

    $token = getToken($ch, BASE_URL . '/product/products');
    if ($token === '') {
        return ['success' => false, 'error' => 'Could not load product form'];
    }

    $formData = [
        'productCode'           => $productCode,
        'productType'           => $productType,
        'productCategory'       => $productCategory,
        'taricCode'             => $taricCode,
        'productDescription'    => $productDescription,
        'unitPrice'             => $unitPrice,
        'vatCategory'           => $vatCategory,
        'unit'                  => $unit,
        'specialType'           => $specialType,
        'feesWithVAT'           => $feesWithVAT,
        'otherTaxesWithVAT'     => $otherTaxesWithVAT,
        '__RequestVerificationToken' => $token,
    ];

    // ⚠️ Η ενημέρωση ΔΕΝ είναι το `/product/create`. Εκεί πήγαινε μέχρι τώρα, και
    // η ΑΑΔΕ απαντούσε σε κάθε επεξεργασία «Ο κωδικός είδους υπάρχει»: καμία
    // αλλαγή είδους δεν αποθηκεύτηκε ποτέ. Η σελίδα της ΑΑΔΕ στέλνει στο
    // `/Product/update` ένα αντικείμενο `prd`, και απαντά 200 χωρίς σώμα.
    $prd = $formData;
    unset($prd['__RequestVerificationToken']);
    curl_setopt($ch, CURLOPT_HTTPHEADER, ['X-Requested-With: XMLHttpRequest']);
    $response = curlPost($ch, BASE_URL . '/Product/update', [
        'prd' => $prd,
        '__RequestVerificationToken' => $token,
    ]);
    $code = (int)curl_getinfo($ch, CURLINFO_HTTP_CODE);
    curl_setopt($ch, CURLOPT_HTTPHEADER, []);
    $decoded = json_decode((string)$response, true);

    $failed = is_array($decoded) && (($decoded['success'] ?? null) === false || isset($decoded['message']));
    if ($code === 200 && !$failed) {
        return ['success' => true, 'message' => 'Product updated successfully', 'code' => $productCode];
    }

    return [
        'success' => false,
        'error'   => (is_array($decoded) ? ($decoded['message'] ?? null) : null) ?? ('Η ΑΑΔΕ δεν δέχτηκε την αλλαγή (HTTP ' . $code . ')'),
        'raw'     => $decoded,
    ];
}

// --- PRODUCT CATEGORY CRUD -------------------------------------------------------

function createProductCategory(
    \CurlHandle $ch,
    string $categoryName
): array {
    if ($categoryName === '') {
        return ['success' => false, 'error' => 'Category name is required'];
    }

    $token = getToken($ch, BASE_URL . '/product/productCategories');
    if ($token === '') {
        return ['success' => false, 'error' => 'Could not load category form'];
    }

    $formData = [
        'prdCategoryName'       => $categoryName,
        '__RequestVerificationToken' => $token,
    ];

    $response = curlPost($ch, BASE_URL . '/product/createCategory', $formData);
    $decoded = json_decode($response, true);
    
    // Server returns JSON with success=true when category is created
    if (is_array($decoded) && ($decoded['success'] === true || $decoded['success'] === 'true')) {
        return ['success' => true, 'message' => 'Category created successfully', 'name' => $categoryName];
    }

    return [
        'success' => false,
        'error'   => $decoded['message'] ?? 'Failed to create category',
        'raw'     => $decoded,
    ];
}

function updateProductCategory(
    \CurlHandle $ch,
    string $categoryId,
    string $categoryName
): array {
    if ($categoryId === '' || $categoryName === '') {
        return ['success' => false, 'error' => 'Category id and name are required'];
    }

    $token = getToken($ch, BASE_URL . '/product/productCategories');
    if ($token === '') {
        return ['success' => false, 'error' => 'Could not load category form'];
    }

    $formData = [
        'prdCategoryId'         => $categoryId,
        'prdCategoryName'       => $categoryName,
        '__RequestVerificationToken' => $token,
    ];

    $response = curlPost($ch, BASE_URL . '/product/createCategory', $formData);
    $decoded = json_decode($response, true);
    
    // Server returns JSON with success=true when category is updated
    if (is_array($decoded) && ($decoded['success'] === true || $decoded['success'] === 'true')) {
        return ['success' => true, 'message' => 'Category updated successfully', 'id' => $categoryId];
    }

    return [
        'success' => false,
        'error'   => $decoded['message'] ?? 'Failed to update category',
        'raw'     => $decoded,
    ];
}

// --- CATEGORY-LEVEL CLASSIFICATIONS (χαρακτηρισμοί ανά κατηγορία, manual §9) ---
// e-timologio lets you attach default classifications to a product CATEGORY, one
// per invoice type (+ optional self-pricing variant). These are applied to items of
// that category. The real UI posts a nested `prdCategory` object to create/updateCategory.

// The invoice-type dropdown (value => label) as rendered on the ProductCategories page.
function getClassificationInvoiceTypes(\CurlHandle $ch): array {
    $html = curlGet($ch, BASE_URL . '/product/productCategories');
    $types = [];
    if (preg_match('/id="clsInvoiceType"(.*?)<\/select>/s', $html, $m)) {
        if (preg_match_all('/<option[^>]*value="([^"]*)"[^>]*>(.*?)<\/option>/s', $m[1], $opts, PREG_SET_ORDER)) {
            foreach ($opts as $o) {
                $val = trim($o[1]);
                if ($val === '') continue;
                $types[] = ['value' => $val, 'label' => html_entity_decode(trim(strip_tags($o[2])), ENT_QUOTES, 'UTF-8')];
            }
        }
    }
    return $types;
}

// Invoice taxes (Νέος Φόρος): the 5 taxType category lists as rendered in the
// new-invoice form. taxType: 1=Παρακρατούμενοι, 2=Τέλη, 3=Άλλοι φόροι,
// 4=Ψηφιακό Τέλος Συναλλαγής, 5=Κρατήσεις (account-specific, from Deductions CRUD).
function getTaxCategories(\CurlHandle $ch): array {
    $html = curlGet($ch, BASE_URL . '/invoice/newinvoice');
    $extract = function (string $selectId) use ($html): array {
        if (!preg_match('/<select[^>]*id=["\']' . preg_quote($selectId, '/') . '["\'][^>]*>(.*?)<\/select>/s', $html, $m)) return [];
        $out = [];
        if (preg_match_all('/<option[^>]*value=["\']([^"\']*)["\'][^>]*>(.*?)<\/option>/s', $m[1], $o, PREG_SET_ORDER)) {
            foreach ($o as $opt) {
                $val = trim($opt[1]);
                $label = trim(html_entity_decode(strip_tags($opt[2]), ENT_QUOTES, 'UTF-8'));
                if ($val === '' || stripos($label, 'Διεγράφη') !== false) continue;  // skip placeholder + deleted deductions
                $out[] = ['code' => $val, 'label' => $label];
            }
        }
        return $out;
    };
    return [
        'success'  => true,
        'withheld' => $extract('withheldList'),      // taxType 1
        'fees'     => $extract('feesList'),           // taxType 2
        'other'    => $extract('othertaxesList'),     // taxType 3
        'digital'  => $extract('stampList'),          // taxType 4 (Ψηφιακό Τέλος Συναλλαγής)
        'deductions' => $extract('deductionsList'),   // taxType 5 (account-specific)
    ];
}

// Allowed income classification categories + codes for an invoice type (from the
// myDATA validation document that drives the UI's dynamic dropdowns).
function getClassificationOptions(\CurlHandle $ch, string $invType, bool $selfPrice = false): array {
    if ($invType === '') return ['success' => false, 'error' => 'Λείπει ο τύπος παραστατικού (type)'];
    $url = BASE_URL . '/Product/GetValidationDoc?' . http_build_query([
        'invType'   => $invType,
        'selfPrice' => $selfPrice ? 'true' : 'false',
    ]);
    $doc = json_decode(curlGet($ch, $url), true);
    if (!is_array($doc) || !isset($doc['IncomeClassificationCategories'])) {
        return ['success' => false, 'error' => $doc['message'] ?? 'Δεν βρέθηκαν κανόνες χαρακτηρισμού για τον τύπο ' . $invType];
    }
    $strip = function (string $s): string {                 // "Label (E3_xxx)" -> "Label"
        return trim(preg_replace('/\s*\([^()]*\)\s*$/', '', $s));
    };
    $cats = [];
    foreach ($doc['IncomeClassificationCategories'] as $c) {
        if (!empty($c['isDisabled'])) continue;
        $codes = [];
        $tiles = $c['incomeCategoryCodesTiles'] ?? [];
        foreach (($c['classificationCodes_E3_VAT'] ?? []) as $i => $code) {
            if ($code === '') continue;
            $codes[] = ['code' => $code, 'title' => $strip((string)($tiles[$i] ?? $code))];
        }
        $cats[] = [
            'category' => $c['classificationCategory_9'] ?? '',
            'title'    => $c['classificationCategory_9_Title'] ?? ($c['classificationCategory_9'] ?? ''),
            'codes'    => $codes,
        ];
    }
    return ['success' => true, 'invoice_type' => $invType, 'self_pricing' => $selfPrice, 'categories' => $cats];
}

// List product categories together with their existing classifications (parsed
// from each row's data-classifications attribute on the ProductCategories page).
function listCategoryClassifications(\CurlHandle $ch): array {
    $html = curlGet($ch, BASE_URL . '/product/productCategories');
    $rows = extractTableRows($html, 'tblPrdCategories');
    $items = [];
    foreach ($rows as $row) {
        $cols = array_map('htmlText', $row['cells']);
        $id   = $cols[1] ?? '';
        $name = $cols[3] ?? '';
        $cls  = [];
        if (preg_match('/data-classifications=(["\'])(.*?)\1/s', $row['html'], $m)) {
            $decoded = json_decode(html_entity_decode($m[2], ENT_QUOTES, 'UTF-8'), true);
            if (is_array($decoded)) {
                foreach ($decoded as $c) {
                    $cls[] = [
                        'invoice_type'       => (string)($c['i'] ?? ''),
                        'invoice_type_label' => $c['it'] ?? '',
                        'self_pricing'       => !empty($c['sp']),
                        'category'           => $c['cc'] ?? '',
                        'category_title'     => $c['ct'] ?? '',
                        'code'               => $c['tc'] ?? '',
                        'code_title'         => $c['tt'] ?? '',
                    ];
                }
            }
        }
        if ($id === '' && $name === '') continue;
        $items[] = ['category_id' => $id, 'name' => $name, 'classifications' => $cls];
    }
    return ['success' => true, 'count' => count($items), 'categories' => $items];
}

// Create/update a product category WITH its classifications. $cls entries:
//   {invoice_type, category, code, self_pricing}. id=0/'' => create, else update.
function saveCategoryClassifications(\CurlHandle $ch, string $id, string $name, array $cls): array {
    if (trim($name) === '') return ['success' => false, 'error' => 'Λείπει η ονομασία κατηγορίας'];
    $token = getToken($ch, BASE_URL . '/product/productCategories');
    if ($token === '') return ['success' => false, 'error' => 'Δεν φορτώθηκε η φόρμα κατηγοριών'];

    $categoryClassifications = [];
    foreach ($cls as $c) {
        $it = trim((string)($c['invoice_type'] ?? ''));
        $cc = trim((string)($c['category'] ?? ''));
        if ($it === '' || $cc === '') continue;
        $entry = [
            '_invoiceType'             => $it,
            'selfPricing'              => !empty($c['self_pricing']) ? 'true' : 'false',
            'classificationCategoryCode' => $cc,
        ];
        $tc = trim((string)($c['code'] ?? ''));
        if ($tc !== '') $entry['classificationTypeCode'] = $tc;
        $categoryClassifications[] = $entry;
    }

    $isUpdate = ((int)$id) > 0;
    $prdCategory = [
        'id'                      => $isUpdate ? (int)$id : 0,
        'name'                    => trim($name),
        'categoryClassifications' => $categoryClassifications,
    ];
    // jQuery posts the object as `prdCategory[...]`; http_build_query matches that shape.
    $fields = ['prdCategory' => $prdCategory, '__RequestVerificationToken' => $token];
    $action = $isUpdate ? '/Product/updateCategory' : '/Product/createCategory';

    $response = curlPost($ch, BASE_URL . $action, $fields);
    $decoded  = json_decode($response, true);
    // On validation failure the controller returns JSON `{message:"err1~err2"}`.
    // On success it returns a plain body (e.g. "0") — anything without a message is OK.
    $err = (is_array($decoded) && !empty($decoded['message'])) ? (string)$decoded['message'] : '';
    if ($err === '') {
        return ['success' => true, 'id' => $id, 'name' => trim($name), 'count' => count($categoryClassifications)];
    }
    return ['success' => false, 'error' => str_replace('~', ' · ', $err),
            'raw' => substr((string)$response, 0, 400)];
}

// --- 5. GET PRODUCT DATA (classifications, description) ----------------------

function getProductData(\CurlHandle $ch, string $productCode, string $invoiceType): ?array {
    $url = BASE_URL . '/Product/GetProduct?' . http_build_query([
        'sCompanyVat' => COMPANY_VAT,
        'productCode' => $productCode,
        'invoiceType' => $invoiceType,
        'selfPrice'   => 'false',
    ]);
    $response = curlGet($ch, $url);
    return json_decode($response, true) ?: null;
}

// --- Classifications (χαρακτηρισμοί) for a product within an invoice type -----
// myDATA requires each line to carry income (E3_*) and, where applicable, VAT
// classifications. e-timologio derives them per product+type via GetProduct.
function getInvoiceClassifications(\CurlHandle $ch, string $productCode, string $invoiceType): array {
    $p = getProductData($ch, $productCode, $invoiceType);
    if ($p === null) return ['success' => false, 'error' => 'Δεν βρέθηκε είδος ' . $productCode];
    $cls = [];
    foreach (($p['cl'] ?? []) as $cl) {
        $cls[] = [
            'kind'          => isset($cl['k']) ? (int)$cl['k'] : 1,
            'category'      => $cl['cc'] ?? '',
            'category_name' => $cl['ct'] ?? '',
            'code'          => $cl['tc'] ?? '',
            'code_name'     => $cl['tt'] ?? '',
        ];
    }
    return [
        'success'         => true,
        'product'         => $productCode,
        'type'            => $invoiceType,
        'vat_category'    => $p['v'] ?? null,
        'classifications' => $cls,
    ];
}

// myDATA VAT category code -> effective rate
function vatRateFromCategory(int $cat): float {
    $map = [1 => 0.24, 2 => 0.13, 3 => 0.06, 4 => 0.17, 5 => 0.09, 6 => 0.04, 7 => 0.0, 8 => 0.0];
    return $map[$cat] ?? 0.24;
}

// Build a single invoice line (with per-line product classifications + VAT).
// quantity is sent only when != 1 (some invoice types forbid it for services).
// $disc = per-line discount: percentage (0-100) when $discIsPct, else absolute €.
// $clsOverride = explicit classifications [{k?,cc,tc}] replacing the product defaults.
function buildInvoiceLine(
    \CurlHandle $ch, int $n, string $code, float $qty, float $unitNet,
    string $invoiceType, float $rateOverride = -1.0, int $catOverride = 0,
    float $disc = 0.0, bool $discIsPct = true, array $clsOverride = [],
    bool $isDeliveryNote = false, int $deliveryMovePurpose = 1
): array {
    $isZeroType = in_array($invoiceType, ZERO_VAT_TYPES);
    $product = getProductData($ch, $code, $invoiceType);
    $descr = (is_array($product) && isset($product['d'])) ? $code . ' - ' . $product['d'] : $code;

    if ($rateOverride >= 0) {
        $rate = $rateOverride; $cat = $catOverride > 0 ? $catOverride : vatCategoryFromRate($rate);
    } elseif ($isZeroType) {
        $rate = 0.0; $cat = 7;
    } elseif (is_array($product) && !empty($product['v'])) {
        $cat = (int)$product['v']; $rate = vatRateFromCategory($cat);
    } else {
        $cat = $catOverride > 0 ? $catOverride : 1; $rate = vatRateFromCategory($cat);
    }
    $isZero = ($rate == 0.0);
    if ($qty <= 0) $qty = 1.0;
    // Η ΑΑΔΕ δέχεται ΜΟΝΟ 2 δεκαδικά σε κάθε ποσό (AmountType, fractionDigits=2).
    // Μια τιμή που προέκυψε από «σύνολο με ΦΠΑ ÷ 1,24» (2419.3548) περνούσε την
    // προεπισκόπηση και κοβόταν στην ΟΡΙΣΤΙΚΗ έκδοση με σφάλμα XSD.
    $unitNet = round($unitNet, 2);

    // Gross (before discount) → discount → net (after discount) → VAT.
    $gross = round($unitNet * $qty, 2);
    $discAmount = 0.0;
    if ($disc > 0) {
        $discAmount = $discIsPct ? round($gross * $disc / 100.0, 2) : round($disc, 2);
        if ($discAmount > $gross) $discAmount = $gross;   // never discount below zero
    }
    $net   = round($gross - $discAmount, 2);
    $vat   = round($net * $rate, 2);
    $total = round($net + $vat, 2);

    // A δελτίο διακίνησης (dispatch note) is a pure GOODS-MOVEMENT document: it must
    // NOT carry monetary values — only the item and its quantity. Zero every amount.
    if ($isDeliveryNote) {
        $unitNet = 0.0; $gross = 0.0; $net = 0.0; $vat = 0.0; $total = 0.0; $discAmount = 0.0; $disc = 0.0;
    }

    // Classifications: explicit override wins, else product defaults, else a sane fallback.
    // Each carries the line's *net (post-discount)* amount, as myDATA expects.
    $cls = [];
    $clsTrusted = false;   // true = explicit override OR the product's AADE per-type classification
    if (!empty($clsOverride)) {
        foreach ($clsOverride as $cl) {
            if (empty($cl['cc']) || empty($cl['tc'])) continue;
            $cls[] = [
                'classificationKind'     => isset($cl['k']) && (int)$cl['k'] > 0 ? (int)$cl['k'] : 1,
                'classificationCategory' => $cl['cc'],
                'classificationType'     => $cl['tc'],
                'amount'                 => $net,
            ];
        }
        if (!empty($cls)) $clsTrusted = true;
    }
    if (empty($cls)) {
        // GetProduct is queried with invoiceType=$invoiceType, so $product['cl'] is the
        // AADE-authoritative classification FOR THIS type — trust it verbatim.
        foreach (((is_array($product) ? ($product['cl'] ?? null) : null) ?? []) as $cl) {
            if (empty($cl['cc'])) continue;
            $cls[] = [
                'classificationKind'     => isset($cl['k']) && (int)$cl['k'] > 0 ? (int)$cl['k'] : 1,
                'classificationCategory' => $cl['cc'],
                'classificationType'     => $cl['tc'] ?? '',
                'amount'                 => $net,
            ];
        }
        if (!empty($cls)) $clsTrusted = true;
    }
    if (empty($cls)) {
        $cls[] = ['classificationKind' => 1, 'classificationCategory' => 'category1_3',
                  'classificationType' => $isZero ? 'E3_561_006' : 'E3_561_003', 'amount' => $net];
    }
    // The income classification CODE must match the invoice type: wholesale/B2B
    // documents accept E3_561_001/002, retail (11.x → 57..61) accept E3_561_003/006.
    // A code valid for one type is rejected by the other (generic «Αδυναμία
    // προεπισκόπησης»), and a product may carry a wholesale code while being billed on
    // a retail receipt — so remap any plain sale code to the type-appropriate one.
    // Remap the sale code to the type-appropriate one ONLY when we guessed (no explicit /
    // per-type classification). Never touch an authoritative classification — that would
    // corrupt legitimately different codes (e.g. E3_561_007 «Λοιπά»).
    if (!$isDeliveryNote && !$clsTrusted) {
        $retail = in_array($invoiceType, ['57', '58', '59', '60', '61'], true);
        $incomeCode = $isZero ? ($retail ? 'E3_561_006' : 'E3_561_002')
                              : ($retail ? 'E3_561_003' : 'E3_561_001');
        foreach ($cls as &$c) {
            if (isset($c['classificationType']) && strncmp((string)$c['classificationType'], 'E3_561_00', 9) === 0) {
                $c['classificationType'] = $incomeCode;
            }
        }
        unset($c);
    }
    // A δελτίο διακίνησης uses the movement classification category «category3»
    // (Διακίνηση), which carries NO E3 income code — the income categories/codes
    // (category1_*/E3_561_*) are invalid for it and make AADE reject the preview.
    if ($isDeliveryNote) {
        $cls = [['classificationKind' => 1, 'classificationCategory' => 'category3', 'classificationType' => '', 'amount' => $net]];
    }

    // discountType: 1 = percentage, 2 = absolute value (e-timologio convention).
    $line = [
        'lineNumber'                   => $n,
        'itemId'                       => $n,
        'itemCode'                     => $code,
        'itemDescr'                    => $descr,
        'unitPrice'                    => $unitNet,
        'vatCategory'                  => $cat,
        'vatExemptionCategory'         => $isZero ? 4 : '',
        'netValueWithoutDiscount'      => $gross,
        'discountValue'                => $disc > 0 ? ($discIsPct ? $disc : $discAmount) : 0,
        'netValueWithDiscount'         => $net,
        'vatAmount'                    => $vat,
        'totalValue'                   => $total,
        'otherMeasurementUnitTitle'    => '',
        'otherMeasurementUnitQuantity' => '',
        // Per-line tax buckets — the real e-timologio form posts these (all 0 for a
        // plain line). Their absence makes PrintPreviewInvoice2PdfNew reject the model.
        'withheldAmount'               => 0,
        'stampAmount'                  => 0,
        'feesAmount'                   => 0,
        'otherTaxesAmount'             => 0,
        'deductionsAmount'             => 0,
        'discountAmount'               => $discAmount,
        'discountType'                 => $discIsPct ? 1 : 2,
        'isGiftVoucher'                => 'false',
        'classifications'              => $cls,
    ];
    // Quantity + measurement unit: delivery notes (δελτίο διακίνησης) REQUIRE a
    // measurement unit ("η μονάδα μέτρησης είναι υποχρεωτική"), but pure service
    // invoices (e.g. ΤΠΥ/type 20) FORBID quantity/unit (myDATA forbiddenFields) and
    // reject the preview if present. So only emit them for delivery notes or when the
    // quantity is not the implicit 1 (goods lines). 1 = τεμάχια (default unit).
    if ($isDeliveryNote || $qty != 1.0) {
        $line['quantity']        = $qty;
        $line['measurementUnit'] = 1;
    }
    // Delivery-note lines carry NO VAT — vatCategory 8 (Άνευ ΦΠΑ) — and each line needs a
    // movement purpose. Captured verbatim from a WORKING 9.3 PrintPreview request; sending
    // the product's real vatCategory (e.g. 1=24%) makes AADE reject the δελτίο generically.
    if ($isDeliveryNote) {
        $line['vatCategory']     = 8;
        $line['movePurposeLine'] = (int)$deliveryMovePurpose;
    }

    return ['line' => $line, 'net' => $net, 'vat' => $vat, 'total' => $total, 'discount' => $discAmount, 'gross' => $gross];
}

// --- 6. CREATE INVOICE (draft by default, live if $live=true) ----------------

function createInvoice(
    \CurlHandle $ch,
    float $amount,
    string $invoiceType = '58',
    int $paymentType = 3,
    string $description = 'ΥΠ001',
    string $issueDate = '',
    string $afm = '',
    string $name = '',
    string $address = '',
    string $city = '',
    string $zip = '',
    string $country = 'GR',
    string $branch = '0',
    int $withholdingCategory = 0,
    float $withholdingAmount = 0.0,
    bool $live = false,
    string $correlatedMark = '',
    string $invoiceNotes = '',
    float $vatRateOverride = -1.0,
    int $vatCategoryOverride = 0,
    array $delivery = [],
    array $lines = [],
    string $series = 'A',
    array $taxes = [],
    bool $preview = false,
    string $issueLang = 'el',
    array $paymentMethods = [],
    string $reuseTempId = ''
): array {

    if ($issueDate === '') {
        // Live issue uses the form's canonical Y-n-j (no zero-padding, e.g. 2026-7-3);
        // temp/draft saves accept d-m-Y. Preview saves the draft first (d-m-Y) and then
        // re-stamps the header to Y-n-j just before PrintPreviewInvoice2PdfNew below.
        $issueDate = $live ? date('Y-n-j') : date('d-m-Y');
    }

    // VAT rate: explicit override (e.g. mirroring an original invoice) wins,
    // otherwise 0% for non-EU types, else the standard 24%.
    $isZeroVat = in_array($invoiceType, ZERO_VAT_TYPES);
    if ($vatRateOverride >= 0) {
        $vatRate   = $vatRateOverride;
        $isZeroVat = ($vatRateOverride == 0.0);
    } else {
        $vatRate   = $isZeroVat ? 0.0 : 0.24;
    }
    $netValue  = round($amount, 2);
    $vatAmount = round($netValue * $vatRate, 2);
    $total     = round($netValue + $vatAmount, 2);
    // myDATA VAT category code (24%=1,13%=2,6%=3,17%=4,9%=5,4%=6,0%=7)
    $vatCatCode = $vatCategoryOverride > 0
        ? $vatCategoryOverride
        : vatCategoryFromRate($vatRate, $isZeroVat);

    // Enrich counterpart — Taxisnet for GR clients, e-timologio database for foreign
    if ($afm !== '') {
        if (preg_match('/^\d{9}$/', $afm) && $country === 'GR') {
            // Ελληνικό ΑΦΜ: η επωνυμία ΔΕΝ είναι επιλογή του χρήστη. Ό,τι κι αν
            // έγραφε η φόρμα, το παραστατικό παίρνει την επίσημη (βλ.
            // authoritativeCounterpart) και η διαφορά επιστρέφεται ως προειδοποίηση.
            $auth = authoritativeCounterpart($ch, $afm);
            if ($auth['name'] !== '') {
                if ($name !== '' && custNameNorm($name) !== custNameNorm($auth['name'])) {
                    $GLOBALS['__nameCorrected'] = ['from' => $name, 'to' => $auth['name'], 'source' => $auth['source']];
                    // Η διεύθυνση της φόρμας ανήκε κατά πάσα πιθανότητα στον ίδιο
                    // «λάθος» πελάτη: δεν την κρατάμε.
                    $address = ''; $city = ''; $zip = '';
                }
                $name = $auth['name'];
                if ($address === '') $address = $auth['address'];
                if ($city    === '') $city    = $auth['city'];
                if ($zip     === '') $zip     = $auth['zip'];
            }
        } elseif (!preg_match('/^\d{9}$/', $afm)) {
            // Foreign client — fetch from e-timologio customer database
            $dbData = getCustomerFromDatabase($ch, $afm, $invoiceType);
            if ($dbData) {
                if ($name    === '') $name    = $dbData['name'];
                if ($address === '') $address = $dbData['address'];
                if ($city    === '') $city    = $dbData['city'];
                if ($zip     === '') $zip     = $dbData['zip'];
                if ($country === 'GR') $country = $dbData['country'];
            }
        }
    }

    // Ο Τ.Κ. και η πόλη είναι ΥΠΟΧΡΕΩΤΙΚΑ μέσα στη διεύθυνση (myDATA AddressType).
    // Η λίστα πελατών δεν έχει Τ.Κ., οπότε η φόρμα συχνά ερχόταν χωρίς αυτόν —
    // και η οριστική έκδοση κοβόταν με «postalCode expected».
    if (empty($delivery) && defined('COMPANY_VAT') && ($zip === '' || $city === '')) {
        $det = custDetailsFind(COMPANY_VAT, preg_match('/^\d{9}$/', $afm) ? $afm : '');
        if (!$det && preg_match('/^\d{9}$/', $afm)) {
            // Άγνωστος στη μνήμη: μία ματιά στη σελίδα του στην ΑΑΔΕ.
            try {
                $loc = findCustomerViewUrl($ch, $afm, '');
                if (!empty($loc['view_url'])) $det = customerDetailsFromView($ch, (string)$loc['view_url']);
            } catch (\Throwable $e) {}
        }
        if ($det) {
            if ($zip === '')  $zip  = (string)($det['zip'] ?? '');
            if ($city === '') $city = (string)($det['city'] ?? '');
        }
        if ($zip === '' || $city === '') {
            // Καλύτερα παραστατικό χωρίς διεύθυνση λήπτη παρά απόρριψη από την ΑΑΔΕ.
            $address = ''; $zip = ''; $city = '';
            $GLOBALS['__addressDropped'] = true;
        }
    }

    // Normalise to a list of lines. Single-amount calls become one line (qty 1).
    if (empty($lines)) {
        $lines = [[
            'code'  => $description,
            'qty'   => 1,
            'price' => round($amount, 2),
            'rate'  => $vatRateOverride,
            'cat'   => $vatCategoryOverride,
        ]];
    }
    $invoiceLines = [];
    $netValue = 0.0; $vatAmount = 0.0; $total = 0.0; $discountTotal = 0.0;
    $ln = 1;
    $isDN = !empty($delivery);
    foreach ($lines as $row) {
        // Discount: `disc` = percentage (default) or absolute € when discType='amount'/2.
        $disc      = (float)($row['disc'] ?? 0);
        $discIsPct = !in_array((string)($row['discType'] ?? 'pct'), ['amount', '2', 'eur'], true);
        $built = buildInvoiceLine(
            $ch, $ln++,
            (string)($row['code'] ?? $description),
            (float)($row['qty'] ?? 1),
            (float)($row['price'] ?? 0),
            $invoiceType,
            isset($row['rate']) ? (float)$row['rate'] : -1.0,
            (int)($row['cat'] ?? 0),
            $disc, $discIsPct,
            (is_array($row['cls'] ?? null)) ? $row['cls'] : [],
            $isDN,
            $isDN ? (int)($delivery['movePurpose'] ?? 1) : 1
        );
        $invoiceLines[]  = $built['line'];
        $netValue       += $built['net'];
        $vatAmount      += $built['vat'];
        $total          += $built['total'];
        $discountTotal  += $built['discount'];
    }
    $discountTotal = round($discountTotal, 2);
    $netValue  = round($netValue, 2);
    $vatAmount = round($vatAmount, 2);
    $total     = round($total, 2);

    // Build invoice taxes. Legacy single withholding params still work; the general
    // $taxes array carries any mix of withheld/fees/other/digital/deductions.
    $invoiceTaxes = [];
    // Το ΠΛΗΡΩΤΕΟ δεν είναι πάντα «καθαρή + ΦΠΑ»: οι παρακρατούμενοι φόροι και
    // οι κρατήσεις το ΜΕΙΩΝΟΥΝ, τα τέλη / το χαρτόσημο / οι λοιποί φόροι το
    // αυξάνουν. Το `ccr_grossValue` παρακάτω είναι ακριβώς αυτό το πληρωτέο —
    // και σε ένα πιστωτικό είναι το νούμερο με το οποίο η ΑΑΔΕ το συγκρίνει με
    // το συσχετιζόμενο. Στέλνοντας 12.400 € για τιμολόγιο 12.100 € πιστώναμε
    // 300 € που ο πελάτης δεν είχε ποτέ χρεωθεί.
    $taxAdjust = 0.0;
    $tid = 1;
    if ($withholdingCategory > 0 && $withholdingAmount > 0) {
        $whAmount = round($withholdingAmount, 2);
        $invoiceTaxes[] = [
            'id'              => $tid++,
            'taxType'         => 1,
            'taxCategory'     => $withholdingCategory,
            'underlyingValue' => $netValue,
            'taxAmount'       => (string)$whAmount,
            'taxNotes'        => '',
        ];
        $taxAdjust -= $whAmount;
    }
    foreach ($taxes as $t) {
        $ttype = (int)($t['type'] ?? 0);
        $tamt  = round((float)($t['amount'] ?? 0), 2);
        if ($ttype < 1 || $ttype > 5 || $tamt <= 0) continue;
        $invoiceTaxes[] = [
            'id'              => $tid++,
            'taxType'         => $ttype,
            'taxCategory'     => (string)($t['category'] ?? ''),
            'underlyingValue' => $netValue,
            'taxAmount'       => (string)$tamt,
            'taxNotes'        => (string)($t['notes'] ?? ''),
        ];
        // 1 = παρακρατούμενοι, 5 = κρατήσεις: μειώνουν. 2 = τέλη, 3 = λοιποί
        // φόροι, 4 = ψηφιακό τέλος: αυξάνουν. Όταν αντιγράφουμε παραστατικό, η
        // ίδια η ΑΑΔΕ μας λέει την κατεύθυνση ανά φόρο (`taxDecreaseTotalPaid`)
        // — μια κράτηση μπορεί να μη μειώνει το πληρωτέο — και τη σεβόμαστε.
        $down = array_key_exists('decrease', $t)
            ? !empty($t['decrease'])
            : in_array($ttype, [1, 5], true);
        $taxAdjust += $down ? -$tamt : $tamt;
    }
    $payable = round($total + $taxAdjust, 2);

    $invoice = [
        '_invoiceType'              => $invoiceType,
        'CorrelatedInvoice'         => $correlatedMark,
        'selfPricing'               => 'false',
        'toWeigh'                   => 'false',
        'paymentType'               => (string)$paymentType,
        'invoiceFormat'             => 1,
        'DispatchTime'              => '',
        'isDeliveryNote'            => 'false',
        'trans'                     => 'false',
        'isB2G'                     => 'false',
        'tempInvoiceId'             => '',
        'timologioIssueLanguage'    => ($issueLang === 'en' ? 'en' : 'el'),
        'invoiceNotes'              => $invoiceNotes,
        'transmissionFailure'       => '',
        // Document totals the form always posts: total net (with discount) + gross.
        // For a CREDIT NOTE these are REQUIRED — with them empty the server cannot
        // compare the credit's payable against the correlated invoice and rejects with
        // «Το πληρωτέο/η καθαρή αξία του πιστωτικού δεν μπορεί να είναι μεγαλύτερη του
        // συσχετιζόμενου». (Confirmed by diffing our request against the live form's
        // working PrintPreview body — these two empty fields were the ONLY difference.)
        'ccr_totalNetValueWithDisc' => (string)$netValue,
        'ccr_grossValue'            => (string)$payable,

        'invoiceHeader' => [
            'series'                     => ($series !== '' ? $series : 'A'),
            'aa'                         => '',
            'issueDate'                  => $issueDate,
            'vehicleNumber'              => '',
            'movePurpose'                => '',
            'vatPaymentSuspension'       => 'false',
            'currency'                   => '0',
            'exchangeRate'               => '',
            'specialInvoiceCategoryType' => '',
            'otherCorrelatedEntities'    => [],
        ],

        // The real form posts an EMPTY issuer (only branch/country); the server fills
        // the full company identity from the authenticated session for both the saved
        // draft and the rendered PDF. Sending a populated issuer block made
        // PrintPreviewInvoice2PdfNew reject the model.
        'issuer' => [
            'vatNumber' => '',
            'branch'    => '0',
            'country'   => 'GR',
        ],

        'counterpart' => [
            'vatNumber'         => $afm,
            'branch'            => $branch,
            'country'           => $country,
            'name'              => $name,
            'documentIdNo'      => '',
            'countryDocumentId' => '',
            'customerCode'      => '',
            'emailAddress'      => '',
            // Ο «αριθμός» μόνος του είναι παγίδα: η ΑΑΔΕ βλέπει διεύθυνση που
            // υπάρχει αλλά της λείπει ο υποχρεωτικός Τ.Κ. και κόβει το
            // παραστατικό στην έκδοση («address … incomplete content»). Χωρίς
            // Τ.Κ. και πόλη φεύγει ΟΛΟΚΛΗΡΗ κενή, οπότε δεν μπαίνει καθόλου.
            'address'           => [
                'street'     => $address,
                'postalCode' => $zip,
                'city'       => $city,
                'number'     => ($zip !== '' && $city !== '') ? '0' : '',
            ],
        ],

        'invoiceTaxes' => $invoiceTaxes,

        'invoiceLines' => $invoiceLines,
    ];

    // Payment methods (paymentMethodDetails) — needed by credit notes so their
    // «πληρωτέο» (payable) matches the correlated invoice's; each entry {type, amount}.
    if (!empty($paymentMethods)) {
        $invoice['paymentMethods'] = ['paymentMethodDetails' => $paymentMethods];
    }

    // Delivery note (δελτίο αποστολής/επιστροφής) header — applied when $delivery set
    if (!empty($delivery)) {
        $invoice['isDeliveryNote'] = 'true';
        $invoice['trans']          = 'true';
        // A δελτίο διακίνησης carries NO payment / currency / document-total fields. A
        // WORKING 9.3 PrintPreview posts paymentType, invoiceHeader.currency and both
        // ccr_* totals as EMPTY strings. Our defaults (paymentType=3, currency='0',
        // ccr_*='0') make AADE reject the preview generically, so blank them here.
        $invoice['paymentType']               = '';
        $invoice['invoiceHeader']['currency'] = '';
        $invoice['ccr_totalNetValueWithDisc'] = '';
        $invoice['ccr_grossValue']            = '';
        $invoice['DispatchTime']   = $delivery['dispatchTime'] ?? '';
        $invoice['invoiceHeader']['vehicleNumber'] = $delivery['vehicleNumber'] ?? '';
        $invoice['invoiceHeader']['movePurpose']   = (string)($delivery['movePurpose'] ?? '1');
        if (!empty($delivery['dispatchDate'])) {
            // dispatchDate must be Y-n-j (e.g. 2026-7-7), exactly like issueDate — this is
            // what the e-timologio form posts (verified by capturing a WORKING 9.3 preview).
            // Accept dd/mm/yyyy, dd-mm-yyyy or yyyy-mm-dd on input and normalize.
            $dd = trim((string)$delivery['dispatchDate']);
            $ts = false;
            if (preg_match('#^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$#', $dd, $mD)) {
                $ts = mktime(0, 0, 0, (int)$mD[2], (int)$mD[1], (int)$mD[3]);
            } elseif (preg_match('#^(\d{4})[/-](\d{1,2})[/-](\d{1,2})$#', $dd, $mD)) {
                $ts = mktime(0, 0, 0, (int)$mD[2], (int)$mD[3], (int)$mD[1]);
            }
            $invoice['invoiceHeader']['dispatchDate'] = $ts ? date('Y-n-j', $ts) : $dd;
        }
        $invoice['invoiceHeader']['otherDeliveryNoteHeader'] = [
            'loadingAddress'  => [
                'street'     => $delivery['load_street'] ?? '',
                'number'     => $delivery['load_number'] ?? '',
                'postalCode' => $delivery['load_zip'] ?? '',
                'city'       => $delivery['load_city'] ?? '',
            ],
            'deliveryAddress' => [
                'street'     => $delivery['deliv_street'] ?? '',
                'number'     => $delivery['deliv_number'] ?? '',
                'postalCode' => $delivery['deliv_zip'] ?? '',
                'city'       => $delivery['deliv_city'] ?? '',
            ],
            // Branches: the working request leaves them empty when it's the central
            // establishment (0); send '' rather than '0' to match.
            'startShippingBranch'    => ((string)($delivery['load_branch']  ?? '0') === '0') ? '' : (string)$delivery['load_branch'],
            'completeShippingBranch' => ((string)($delivery['deliv_branch'] ?? '0') === '0') ? '' : (string)$delivery['deliv_branch'],
        ];
        // 9.x delivery notes always carry the reverse-delivery flag + purpose (the
        // real form posts them unconditionally for δελτίο 9.3); leaving them out makes
        // the preview fail with a generic "Αδυναμία προεπισκόπησης".
        $isReverse = !empty($delivery['reverse']);
        $invoice['reverseDeliveryNote'] = $isReverse ? 'true' : 'false';
        $invoice['invoiceHeader']['reverseDeliveryNotePurpose'] = $isReverse ? (string)($delivery['movePurpose'] ?? '') : '';
    }

    curlGet($ch, BASE_URL . '/invoice/newinvoice');

    if ($preview) {
        // PREVIEW = "πάτα προεπισκόπηση → αποθηκεύεται στο e-timologio + PDF".
        // 1) Persist the draft (savetempinvoice) so it stays saved in e-timologio.
        // 2) POST the SAME model to /Invoice/PrintPreviewInvoice2PdfNew. Contrary to
        //    our earlier assumption, this endpoint does NOT return a `data2print` JSON
        //    for client-side rendering — the AADE server renders the real PDF itself
        //    and returns it directly as `application/pdf` (verified against a captured
        //    browser request). We just base64 it back to the UI to display.
        // REUSE an existing draft when the caller passes its id: setting tempInvoiceId in
        // the model makes e-timologio UPDATE that draft in place instead of creating a new
        // one, so repeated previews/saves of the same document don't pile up in Πρόχειρα.
        if ($reuseTempId !== '') {
            $invoice['tempInvoiceId'] = $reuseTempId;
        }
        $saveResp = curlPostInvoice($ch, BASE_URL . '/TempInvoice/savetempinvoice', $invoice);
        $saveData = json_decode($saveResp, true);
        $tempId   = $saveData['resultData'][0] ?? '';
        if ($tempId === '' && $reuseTempId !== '') {
            $tempId = $reuseTempId;   // some update responses don't echo the id back
        }
        if ($tempId === '') {
            return [
                'success' => false,
                'error'   => $saveData['message'] ?? 'Η αποθήκευση για προεπισκόπηση απέτυχε',
                'raw'     => substr($saveResp, 0, 400),
            ];
        }
        // The preview endpoint validates the issue date like a live issue: it must be
        // "today" in Greece and in the form's Y-n-j shape (no zero-padding).
        $invoice['tempInvoiceId']              = $tempId;
        $invoice['invoiceHeader']['issueDate'] = date('Y-n-j');
        $resp = curlPostInvoice($ch, BASE_URL . '/Invoice/PrintPreviewInvoice2PdfNew', $invoice);
        if (substr($resp, 0, 4) === '%PDF') {
            // Real AADE PDF.
            return ['success' => true, 'preview' => true, 'saved' => true, 'temp_id' => $tempId, 'pdf_b64' => base64_encode($resp)];
        }
        // Anything non-PDF is an error payload — the draft is still saved.
        $d2p = json_decode($resp, true);
        return [
            'success' => true, 'preview' => true, 'saved' => true, 'temp_id' => $tempId,
            'preview_error' => is_array($d2p) ? ($d2p['message'] ?? $d2p['genericMsg'] ?? 'render failed') : (trim($resp) !== '' ? substr(strip_tags($resp), 0, 300) : 'render failed'),
            'type' => $invoiceType, 'amount_net' => $netValue, 'amount_vat' => $vatAmount, 'amount_total' => $total,
        ];
    }

    if ($live) {
        // LIVE — submit to AADE, get MARK
        $response = curlPostInvoice($ch, BASE_URL . '/Invoice/create', $invoice);
        $data     = json_decode($response, true);

        if (!$data) {
            return [
                'success' => false,
                'error'   => 'Invalid JSON response',
                'raw'     => substr($response, 0, 500),
            ];
        }

        if (isset($data['mark'])) {
            return [
                'success'      => true,
                'live'         => true,
                'mark'         => $data['mark'],
                'aa'           => $data['aa']    ?? '',
                'qrUrl'        => $data['qrUrl'] ?? '',
                'type'         => $invoiceType,
                'amount_net'   => $netValue,
                'amount_vat'   => $vatAmount,
                'amount_total' => $total,
                'amount_discount' => $discountTotal,
            ];
        }

        return [
            'success' => false,
            'error'   => $data['genericMsg'] ?? $data['message'] ?? 'Unknown error',
            'raw'     => $data,
        ];

    } else {
        // DRAFT — safe for testing, nothing submitted to AADE
        // Ίδιο πρόχειρο όταν δίνεται id (π.χ. «αποθήκευση ως πρόχειρο» πριν την
        // αλλαγή πελάτη, μετά από προεπισκόπηση): ενημερώνεται αντί να διπλασιαστεί.
        if ($reuseTempId !== '') {
            $invoice['tempInvoiceId'] = $reuseTempId;
        }
        $response = curlPostInvoice($ch, BASE_URL . '/TempInvoice/savetempinvoice', $invoice);
        $data     = json_decode($response, true);

        if (!$data) {
            return [
                'success' => false,
                'error'   => 'Invalid JSON response',
                'raw'     => substr($response, 0, 500),
            ];
        }

        if (isset($data['resultData'][0])) {
            return [
                'success'      => true,
                'live'         => false,
                'temp_id'      => $data['resultData'][0],
                'type'         => $invoiceType,
                'amount_net'   => $netValue,
                'amount_vat'   => $vatAmount,
                'amount_total' => $total,
                'amount_discount' => $discountTotal,
                'note'         => 'DRAFT only - not submitted to AADE, no MARK assigned',
            ];
        }

        return [
            'success' => false,
            'error'   => $data['message'] ?? 'Unknown error',
            'raw'     => $data,
        ];
    }
}

// --- 6b. CREDIT NOTE / CANCELLATION (πιστωτικό συσχετιζόμενο) -----------------
// In myDATA you cannot "delete" an issued invoice — you cancel it by issuing a
// CORRELATED credit note that references the original MARK:
//   • B2B invoices (1.x / 2.x)  → 5.1 Πιστωτικό Τιμολόγιο (Συσχετιζόμενο)  = type 50
//   • Retail (11.x ΑΛΠ/ΑΠΥ)     → 11.4 Πιστωτικό Στοιχείο Λιανικής (Συσχ.) = type 61
// The credit note mirrors the original net amount; CorrelatedInvoice = MARK.

function findInvoiceByMark(\CurlHandle $ch, string $mark): ?array {
    $res = searchInvoices($ch, '01/01/2010', date('d/m/Y'), '', $mark, '', '', '0');
    foreach (($res['invoices'] ?? []) as $iv) {
        if ((string)($iv['mark'] ?? '') === (string)$mark) return $iv;
    }
    return $res['invoices'][0] ?? null;
}

// Fetch the FULL original (correlated) invoice by MARK via the same endpoint the
// e-timologio form calls when you set a credit note's correlated MARK. Returns the
// `correlatedInvoice` object (issuer/counterpart/invoiceLines/…) or null.
function getCorrelatedInvoice(\CurlHandle $ch, string $mark, string $creditType): ?array {
    $q = http_build_query(['invType' => $creditType, 'selfPrice' => 'false', 'correlatedMark' => $mark, 'fromNewInvoice' => 'true']);
    $doc = json_decode(curlGet($ch, BASE_URL . '/Invoice/GetValidationDoc?' . $q), true);
    return (is_array($doc) && !empty($doc['correlatedInvoice']) && is_array($doc['correlatedInvoice'])) ? $doc['correlatedInvoice'] : null;
}

function createCreditNote(
    \CurlHandle $ch,
    string $originalMark,
    bool $live = false,
    string $reason = '',
    string $description = 'ΥΠ001',
    float $amountOverride = 0.0,
    bool $preview = false,
    string $issueLang = 'el',
    string $reuseTempId = ''
): array {
    $orig = findInvoiceByMark($ch, $originalMark);
    if (!$orig) {
        return ['success' => false, 'error' => 'Δεν βρέθηκε παραστατικό με ΜΑΡΚ ' . $originalMark];
    }

    $typeLabel  = (string)($orig['type'] ?? '');
    $isRetail   = (bool)preg_match('#(^|\s)11\.#', $typeLabel);
    $creditType = $isRetail ? '61' : '50';

    $origNet = parseMoney((string)($orig['net_value'] ?? '0'));
    $origVat = parseMoney((string)($orig['vat_value'] ?? '0'));

    $net = $amountOverride > 0 ? $amountOverride : $origNet;
    if ($net <= 0) {
        $total = parseMoney((string)($orig['total'] ?? '0'));
        $net = $total > 0 ? round($total / 1.24, 2) : 0.0;
    }
    if ($net <= 0) {
        return ['success' => false, 'error' => 'Δεν προσδιορίστηκε ποσό για το πιστωτικό (δώσε amount)'];
    }

    // Mirror the EXACT VAT rate of the original (vat/net), instead of assuming 24%.
    $rate = ($origNet > 0) ? round($origVat / $origNet, 2) : -1.0;
    $vatCat = $rate >= 0 ? vatCategoryFromRate($rate) : 0;

    $buyer = trim((string)($orig['buyer_vat'] ?? ''));
    $notes = $reason !== '' ? $reason : ('Ακύρωση/Πιστωτικό για ΜΑΡΚ ' . $originalMark);

    // Pick a registered series for the credit type (50 = πιστωτικό, 61 = λιανικό
    // πιστωτικό). Posting a non-existent series makes the preview/issue fail, so we
    // resolve it from the account's series list instead of hardcoding 'A'.
    $creditSeries = 'A';
    $seriesList = listSeries($ch);
    foreach (($seriesList['series'] ?? []) as $s) {
        if ((string)($s['invoice_type_code'] ?? '') === $creditType) {
            $creditSeries = (string)($s['series_code'] ?? 'A');
            break;
        }
    }

    // Mirror the ORIGINAL invoice's exact line(s) — item, values and classifications —
    // exactly like the e-timologio credit-note form does. A generic single line makes
    // AADE reject with «το πληρωτέο/η καθαρή αξία του πιστωτικού δεν μπορεί να είναι
    // μεγαλύτερη του συσχετιζόμενου». For a partial credit the lines are scaled pro-rata.
    $corr = getCorrelatedInvoice($ch, $originalMark, $creditType);
    $mirrorLines = [];
    $mirrorTaxes = [];
    $counterName = '';
    // ΚΑΙ η διεύθυνση του λήπτη, από το ΙΔΙΟ το πρωτότυπο. Χωρίς αυτήν το
    // πιστωτικό έφευγε με άδεια διεύθυνση και η ΑΑΔΕ το έκοβε στην οριστική
    // έκδοση: «address … has incomplete content … expected postalCode». Ο Τ.Κ.
    // δεν βρισκόταν αλλού: το Taxisnet δεν επιστρέφει τίποτα για ιδιώτες.
    $counterStreet = $counterCity = $counterZip = '';
    $counterCountry = 'GR';
    // Mirror the ORIGINAL's payment TYPE (5=επί πιστώσει, 3=μετρητά …). The credit note
    // is correlated to the original via the top-level `CorrelatedInvoice` = MARK scalar,
    // which is what lets AADE validate «πληρωτέο ≤ συσχετιζόμενο». It just needs a
    // paymentType set.
    $payType = ($corr && !empty($corr['paymentType'])) ? (int)$corr['paymentType'] : 3;
    // NOTE: do NOT send a `paymentMethods` block. Captured live from the e-timologio
    // credit-note form (PrintPreviewInvoice2PdfNew), the WORKING request carries only
    // `paymentType` and NO paymentMethods at all. Our earlier attempt to mirror
    // paymentMethodDetails is what triggered the «TId/PaymentMethodInfo required» chain
    // (and did nothing for «πληρωτέο», which is governed by CorrelatedInvoice + matching
    // line values). So we pass an empty paymentMethods to createInvoice.
    if ($corr) {
        $cp = $corr['counterpart'] ?? [];
        $counterName = (string)($cp['name'] ?? '');
        if ($buyer === '') $buyer = (string)($cp['vatNumber'] ?? '');
        $cAddr = is_array($cp['address'] ?? null) ? $cp['address'] : [];
        $counterStreet = (string)($cAddr['street'] ?? '');
        $counterZip    = (string)($cAddr['postalCode'] ?? '');
        $counterCity   = (string)($cAddr['city'] ?? '');
        $cCountry = (string)($cp['country'] ?? '');
        if ($cCountry !== '' && $cCountry !== '0') $counterCountry = $cCountry;
        $factor = ($amountOverride > 0 && $origNet > 0) ? min(1.0, round($amountOverride / $origNet, 6)) : 1.0;
        foreach (($corr['invoiceLines'] ?? []) as $ol) {
            $lnNet = round((float)($ol['netValueWithDiscount'] ?? 0) * $factor, 2);
            $lnVat = round((float)($ol['vatAmount'] ?? 0) * $factor, 2);
            $lrate = $lnNet > 0 ? round($lnVat / $lnNet, 2) : 0.0;
            $cls = [];
            foreach (($ol['classifications'] ?? []) as $c) {
                if (empty($c['classificationCategory'])) continue;
                $cls[] = ['cc' => $c['classificationCategory'], 'tc' => (string)($c['classificationType'] ?? ''), 'k' => (int)($c['classificationKind'] ?? 1)];
            }
            $mirrorLines[] = [
                'code'  => (string)($ol['itemCode'] ?? $description),
                'qty'   => 1,
                'price' => $lnNet,
                'rate'  => $lrate,
                'cat'   => (int)($ol['vatCategory'] ?? 0),
                'cls'   => $cls,
            ];
        }
        // ΚΑΙ οι φόροι του πρωτοτύπου. Χωρίς αυτούς, ένα τιμολόγιο 10.000 € με
        // 3% παρακράτηση (πληρωτέο 12.100 €) ακυρωνόταν με πιστωτικό 12.400 €:
        // η παρακράτηση εξαφανιζόταν και το πιστωτικό ήταν μεγαλύτερο από αυτό
        // που ακύρωνε. Σε μερική πίστωση μοιράζονται αναλογικά, όπως οι γραμμές.
        $rawTaxes = $corr['invoiceTaxes'] ?? null;
        if (!is_array($rawTaxes) || !$rawTaxes) {
            $rawTaxes = $corr['taxesTotals']['taxes'] ?? [];
        }
        foreach ((array)$rawTaxes as $t) {
            $tamt = round((float)($t['taxAmount'] ?? 0) * $factor, 2);
            $ttyp = (int)($t['taxType'] ?? 0);
            if ($tamt <= 0 || $ttyp < 1 || $ttyp > 5) continue;
            $mirrorTaxes[] = [
                'type'     => $ttyp,
                'category' => (string)($t['taxCategory'] ?? ''),
                'amount'   => $tamt,
                'notes'    => (string)($t['taxNotes'] ?? ''),
                // Η κατεύθυνση έρχεται από την ΑΑΔΕ, δεν τη μαντεύουμε.
                'decrease' => !empty($t['taxDecreaseTotalPaid']),
            ];
        }
    }

    $result = createInvoice(
        $ch, round($net, 2), $creditType, $payType, $description, '',
        $buyer, $counterName, $counterStreet, $counterCity, $counterZip, $counterCountry, '0',
        0, 0.0, $live, $originalMark, $notes, $rate, $vatCat,
        [], $mirrorLines, $creditSeries, $mirrorTaxes, $preview, $issueLang, [], $reuseTempId
    );

    $result['credit_note']     = true;
    $result['credit_type']     = $creditType;
    $result['correlated_mark'] = $originalMark;
    $result['original']        = [
        'type'      => $typeLabel,
        'buyer_vat' => $buyer,
        'net'       => round($net, 2),
        'vat'       => round($origVat, 2),
        'vat_rate'  => $rate >= 0 ? $rate : null,
        // Ό,τι αντιγράφηκε πέρα από τις γραμμές, ώστε να φαίνεται στην οθόνη:
        // ένα πιστωτικό που «ξέχασε» μια παρακράτηση δεν διαφέρει οπτικά από
        // ένα σωστό, και το λάθος βγαίνει μήνες μετά.
        'taxes'     => $mirrorTaxes,
    ];
    return $result;
}

// --- 7. GET INVOICE PDF BY MARK ----------------------------------------------

// Fetch raw PDF bytes for a MARK (null if not a valid PDF)
function fetchInvoicePdfBytes(\CurlHandle $ch, string $mark): ?string {
    $resp = curlGet($ch, BASE_URL . '/Invoice/PrintInvoice2PdfNew?' . http_build_query(['mark' => $mark]));
    if (!$resp || substr($resp, 0, 4) !== '%PDF') return null;
    return $resp;
}

// Stream a ZIP of multiple invoice PDFs (bulk / per-customer download).
// Built with zipwriter.php rather than ZipArchive: the zip extension is absent
// from the portable PHP the desktop bundles and from slim container images, so
// this path works identically offline, on the thin client and on the VPS.
// `$meta` maps a MARK to its row (issue_date/series/aa) so entries are named the
// same way the desktop names them.
function streamInvoicesZip(\CurlHandle $ch, array $marks, string $zipName = 'invoices.zip', array $meta = []): void {
    $files = []; $fail = []; $used = [];
    foreach ($marks as $m) {
        $m = trim((string)$m);
        if ($m === '') continue;
        $pdf = fetchInvoicePdfBytes($ch, $m);
        if ($pdf === null) { $fail[] = $m; continue; }
        $name = zip_invoice_name($meta[$m] ?? [], $m);
        // Never let one document silently overwrite another.
        if (isset($used[$name])) {
            $n = 2;
            $base = preg_replace('/\.pdf$/u', '', $name);
            while (isset($used["$base ($n).pdf"])) $n++;
            $name = "$base ($n).pdf";
        }
        $used[$name] = true;
        $files[$name] = $pdf;
    }
    if (!$files) jsonError('Κανένα έγκυρο PDF για συμπίεση');
    if ($fail) $files['_δεν-βρέθηκαν.txt'] = "Δεν βρέθηκαν PDF για:\n" . implode("\n", $fail);
    $data = zip_build($files);
    header('Content-Type: application/zip');
    header('Content-Disposition: attachment; filename="' . preg_replace('/[^\w\-. ]+/u', '', $zipName) . '"');
    header('Content-Length: ' . strlen($data));
    echo $data;
    exit;
}

function getInvoicePdf(\CurlHandle $ch, string $mark): void {
    $url      = BASE_URL . '/Invoice/PrintInvoice2PdfNew?' . http_build_query(['mark' => $mark]);
    $response = curlGet($ch, $url);

    if (!$response || substr($response, 0, 4) !== '%PDF') {
        jsonError('PDF not found or invalid MARK');
    }

    // ?pdf_raw=1 → stream binary directly (browser/download use)
    // default    → return base64 JSON (API use)
    if (isset($_GET['pdf_raw'])) {
        // `inline` δείχνει το PDF μέσα στη σελίδα· `attachment` το κατεβάζει.
        // Η εφαρμογή υπολογιστή ζητά ρητά `dl=1`: εκεί δεν υπάρχει προβολέας
        // PDF μέσα στο παράθυρο, οπότε το αρχείο πρέπει να φτάσει στον δίσκο
        // και να ανοίξει με τον προβολέα του συστήματος.
        $disp = !empty($_GET['dl']) ? 'attachment' : 'inline';
        header('Content-Type: application/pdf');
        header('Content-Disposition: ' . $disp . '; filename="invoice-' . $mark . '.pdf"');
        header('Content-Length: ' . strlen($response));
        echo $response;
        exit;
    }

    jsonResponse([
        'success'    => true,
        'mark'       => $mark,
        'filename'   => 'invoice-' . $mark . '.pdf',
        'mime'       => 'application/pdf',
        'size'       => strlen($response),
        'pdf_base64' => base64_encode($response),
    ]);
}

// --- 8. STATISTICS ----------------------------------------------------------
// The e-timologio dashboard reports GROSS turnover (net + VAT). For statistics we
// want the NET turnover (καθαρή αξία) per document type, so we aggregate the net
// values of the issued invoices in the period ourselves. (The καρτέλα deliberately
// keeps GROSS totals — that's the amount actually owed/paid.)
function getStatistics(\CurlHandle $ch, string $period = 'month'): array {
    $period = in_array($period, ['month', 'preMonth', 'year'], true) ? $period : 'month';
    if ($period === 'year') {
        $from = '01/01/' . date('Y');  $to = '31/12/' . date('Y');
    } elseif ($period === 'preMonth') {
        $ts = strtotime('first day of previous month');
        $from = date('01/m/Y', $ts);   $to = date('t/m/Y', $ts);
    } else { // current month
        $from = date('01/m/Y');        $to = date('t/m/Y');
    }

    $res = searchInvoices($ch, $from, $to, '', '', '', '', '0');
    $invoices = $res['invoices'] ?? [];

    $agg = [];  // dotted code => ['count'=>, 'value'=> net, 'vat'=>, 'gross'=>]
    $totalCount = 0; $totalNet = 0.0; $totalVat = 0.0; $totalGross = 0.0;
    foreach ($invoices as $iv) {
        // type comes as "2.1 - Τιμολόγιο …"; key the breakdown by the dotted code.
        $label = (string)($iv['type'] ?? '');
        $code  = preg_match('/^\s*([\d.]+)/', $label, $m) ? $m[1] : $label;
        // Τα πιστωτικά ΜΕΙΩΝΟΥΝ τον τζίρο· η ΑΑΔΕ τα γράφει με θετικά ποσά.
        $sign  = in_array($code, ['5.1', '5.2', '11.4'], true) ? -1.0 : 1.0;
        $net   = $sign * abs(parseMoney((string)($iv['net_value'] ?? '0')));
        $vat   = $sign * abs(parseMoney((string)($iv['vat_value'] ?? '0')));
        // «Με ΦΠΑ» = καθαρή + ΦΠΑ. Η στήλη «Σύνολο» της ΑΑΔΕ είναι το ΠΛΗΡΩΤΕΟ,
        // μετά από παρακρατήσεις — άλλο νούμερο, που θα διαβαζόταν λάθος.
        $gross = $net + $vat;
        if (!isset($agg[$code])) $agg[$code] = ['count' => 0, 'value' => 0.0, 'vat' => 0.0, 'gross' => 0.0];
        $agg[$code]['count']++;
        $agg[$code]['value'] += $net;
        $agg[$code]['vat']   += $vat;
        $agg[$code]['gross'] += $gross;
        $totalCount++;
        $totalNet += $net; $totalVat += $vat; $totalGross += $gross;
    }

    $breakdown = [];
    foreach ($agg as $code => $a) {
        $breakdown[] = ['type' => (string)$code, 'count' => $a['count'], 'value' => round($a['value'], 2),
                        'vat' => round($a['vat'], 2), 'gross' => round($a['gross'], 2)];
    }
    usort($breakdown, fn($x, $y) => $y['value'] <=> $x['value']);

    return [
        'success'      => true,
        'period'       => $period,
        'from'         => $from,
        'to'           => $to,
        'breakdown'    => $breakdown,
        'total_count'  => $totalCount,
        'total_value'  => round($totalNet, 2),   // NET turnover (χωρίς ΦΠΑ)
        'total_vat'    => round($totalVat, 2),
        'total_gross'  => round($totalGross, 2), // με ΦΠΑ
    ];
}

// --- 9. CUSTOMER LEDGER / ΚΑΡΤΕΛΑ -------------------------------------------
// Combines issued invoices (from e-timologio) with LOCAL payments to produce a
// running balance. e-timologio itself stores neither payments nor balances.
// Map an effective VAT rate (0.24, 0.13, …) to the myDATA vatCategory code.
function vatCategoryFromRate(float $rate, bool $isZeroVat = false): int {
    if ($isZeroVat || $rate == 0.0) return 7;
    $pct = (int)round($rate * 100);
    $map = [24 => 1, 13 => 2, 6 => 3, 17 => 4, 9 => 5, 4 => 6, 0 => 7];
    return $map[$pct] ?? 1;
}

/**
 * Ποσό από κείμενο, ελληνικό ή αγγλικό.
 *
 * «1.234,56» → 1234.56 · «1234.56» → 1234.56 · «12.100» → 12100.0
 *
 * Το τελευταίο είναι που έλειπε, και κόστισε: όταν η ΑΑΔΕ δίνει στρογγυλό ποσό
 * χωρίς δεκαδικά, δεν υπάρχει κόμμα για να μας πει ότι η τελεία είναι
 * χιλιάδες. Το `(float)"12.100"` της PHP σταματά στην τελεία και δίνει **12.1**
 * — ένα τιμολόγιο 12.100 € εμφανιζόταν ως 12,10 €.
 *
 * Ο κανόνας: σκέτες τελείες που χωρίζουν ΑΚΡΙΒΩΣ τριάδες ψηφίων είναι
 * χιλιάδες. Ό,τι άλλο («1234.56») είναι υποδιαστολή.
 */
function parseMoney(string $s): float {
    $s = trim($s);
    if ($s === '') return 0.0;
    $s = preg_replace('/[^\d,.\-]/', '', $s);
    if (strpos($s, ',') !== false) {
        // Ελληνική μορφή: η τελεία είναι χιλιάδες, το κόμμα υποδιαστολή.
        $s = str_replace('.', '', $s);
        $s = str_replace(',', '.', $s);
    } elseif (preg_match('/^-?\d{1,3}(\.\d{3})+$/', $s)) {
        // Μόνο τελείες, και όλες χωρίζουν τριάδες: χιλιάδες, όχι υποδιαστολή.
        $s = str_replace('.', '', $s);
    }
    return (float)$s;
}

/**
 * Ποιον αφορά μια απόδειξη χωρίς ΑΦΜ αγοραστή.
 *
 * Η λίστα παραστατικών της ΑΑΔΕ έχει έντεκα στήλες και ΚΑΜΙΑ δεν ταυτοποιεί
 * τον ιδιώτη: η στήλη «ΑΦΜ αγοραστή» είναι κενή σε κάθε απόδειξη λιανικής. Ο
 * κωδικός πελάτη όμως υπάρχει μέσα στο ίδιο το παραστατικό, μία κλήση μακριά.
 */
function counterpartOfMark(\CurlHandle $ch, string $mark, string $typeLabel = ''): array {
    $creditType = preg_match('#(^|\s)11\.#', $typeLabel) ? '61' : '50';
    $corr = getCorrelatedInvoice($ch, $mark, $creditType);
    $cp   = is_array($corr) ? ($corr['counterpart'] ?? []) : [];
    return [
        'code' => trim((string)($cp['customerCode'] ?? '')),
        'name' => trim((string)($cp['name'] ?? '')),
    ];
}

/**
 * Τα παραστατικά μιας καρτέλας. Το κλειδί είναι είτε ΑΦΜ είτε `#<κωδικός>`.
 *
 * Για τον ιδιώτη πληρώνουμε μία κλήση ανά ΑΠΟΔΕΙΞΗ ΧΩΡΙΣ ΑΦΜ — όχι ανά
 * παραστατικό — και τη θυμόμαστε: το ΜΑΡΚ δεν αλλάζει ποτέ κάτοχο, οπότε η
 * απάντηση ισχύει για πάντα και η δεύτερη φόρτωση της καρτέλας είναι ακαριαία.
 */
function ledgerInvoices(\CurlHandle $ch, string $ledgerKey, string $from, string $to): array {
    // ΠΡΟΣΟΧΗ: το φίλτρο BuyerVatNumber της ΑΑΔΕ **αγνοείται σιωπηλά για τις
    // ΑΠΥ (11.2)** — η αναζήτηση γυρίζει άδεια παρότι τα παραστατικά υπάρχουν
    // με ακριβώς αυτό το ΑΦΜ αγοραστή (επαληθεύτηκε ζωντανά σε 4 περιπτώσεις).
    // Γι' αυτό ζητάμε ΟΛΑ τα παραστατικά του διαστήματος και φιλτράρουμε εδώ:
    // ίδιο κόστος (μία κλήση), σωστό αποτέλεσμα για κάθε τύπο.
    $inv  = searchInvoices($ch, $from, $to, '', '', '', '', '0');
    $rows = $inv['invoices'] ?? [];

    if (strncmp($ledgerKey, '#', 1) !== 0) {
        $out = [];
        foreach ($rows as $iv) {
            if (trim((string)($iv['buyer_vat'] ?? '')) === $ledgerKey) $out[] = $iv;
        }
        return $out;
    }

    $code = substr($ledgerKey, 1);
    if ($code === '') return [];
    $known = [];
    foreach ((cache_get(COMPANY_VAT, 'ledger_counterparts')['rows'] ?? []) as $r) {
        $m = (string)($r['mark'] ?? '');
        if ($m !== '') $known[$m] = $r;
    }
    $out = [];
    $dirty = false;
    foreach ($rows as $iv) {
        if (trim((string)($iv['buyer_vat'] ?? '')) !== '') continue;   // έχει ΑΦΜ: άλλος
        $mark = trim((string)($iv['mark'] ?? ''));
        if ($mark === '') continue;
        if (!isset($known[$mark])) {
            $cp = counterpartOfMark($ch, $mark, (string)($iv['type'] ?? ''));
            $known[$mark] = ['mark' => $mark, 'code' => $cp['code'], 'name' => $cp['name']];
            $dirty = true;
        }
        if ((string)($known[$mark]['code'] ?? '') === $code) $out[] = $iv;
    }
    if ($dirty) cache_set(COMPANY_VAT, 'ledger_counterparts', array_values($known));
    return $out;
}

function buildLedger(\CurlHandle $ch, string $buyerVat, string $from, string $to): array {
    $invoices = ledgerInvoices($ch, $buyerVat, $from, $to);

    $entries = [];
    $totalDebit = 0.0; // invoiced (customer owes)
    foreach ($invoices as $iv) {
        $amt = parseMoney((string)($iv['total'] ?? '0'));
        $totalDebit += $amt;
        $entries[] = [
            'kind'   => 'invoice',
            'date'   => $iv['issue_date'] ?? '',
            'mark'   => $iv['mark'] ?? '',
            'type'   => $iv['type'] ?? '',
            'series' => $iv['series'] ?? '',
            'aa'     => $iv['aa'] ?? '',
            'debit'  => round($amt, 2),
            'credit' => 0.0,
        ];
    }

    $payments = payments_list(COMPANY_VAT, $buyerVat, toDbDate($from), toDbDate($to));
    $totalCredit = 0.0;
    foreach ($payments as $p) {
        $totalCredit += (float)$p['amount'];
        $entries[] = [
            'kind'       => 'payment',
            // Ηη/μμ/εεεε, όπως ΚΑΘΕ άλλη ημερομηνία της εφαρμογής. Η στήλη
            // ανακάτευε «24/08/2026» (τιμολόγιο) με «2026-08-24» (πληρωμή) στην
            // ίδια λίστα — δύο μορφές, μία στήλη, ο ίδιος αναγνώστης.
            'date'       => payment_date_gr((string)$p['pay_date']),
            // Το UI ανοίγει τη γραμμή για επεξεργασία με διπλό κλικ και πρέπει
            // να ξαναγεμίσει το πεδίο ημερομηνίας· το `pay_date` είναι μορφή
            // εμφάνισης, το ISO είναι αυτό που καταλαβαίνει η φόρμα.
            'date_iso'   => $p['pay_date_iso'] ?? payment_date_iso((string)$p['pay_date']),
            'payment_id' => (int)$p['id'],
            'method'     => (int)$p['method'],
            'bank'       => (string)($p['bank'] ?? ''),
            'bank_account' => (string)($p['bank_account'] ?? ''),
            'notes'      => $p['notes'],
            'debit'      => 0.0,
            'credit'     => round((float)$p['amount'], 2),
        ];
    }

    $meta    = customer_meta_get(COMPANY_VAT, $buyerVat);
    $opening = (float)($meta['opening_balance'] ?? 0);

    // Sort entries by date ascending, then compute running balance
    usort($entries, fn($a, $b) => strcmp(normDate($a['date']), normDate($b['date'])));
    $running = $opening;
    foreach ($entries as &$e) {
        $running += $e['debit'] - $e['credit'];
        $e['balance'] = round($running, 2);
    }
    unset($e);

    return [
        'success'         => true,
        'account_vat'     => COMPANY_VAT,
        // Το κλειδί μπορεί να είναι `#<κωδικός>` (ιδιώτης χωρίς ΑΦΜ): το ΑΦΜ
        // που δείχνει η οθόνη πρέπει να μείνει κενό, όχι να γράψει «#34».
        'customer_key'    => $buyerVat,
        'customer_code'   => strncmp($buyerVat, '#', 1) === 0 ? substr($buyerVat, 1) : '',
        'customer_vat'    => strncmp($buyerVat, '#', 1) === 0 ? '' : $buyerVat,
        'customer_name'   => $meta['customer_name'] ?? '',
        'opening_balance' => round($opening, 2),
        'total_invoiced'  => round($totalDebit, 2),
        'total_paid'      => round($totalCredit, 2),
        'balance'         => round($opening + $totalDebit - $totalCredit, 2),
        'notes'           => $meta['notes'] ?? '',
        'entries'         => $entries,
    ];
}

// Normalise a display date (dd/mm/yyyy or yyyy-mm-dd) to yyyy-mm-dd for sorting
function normDate(string $d): string {
    $d = trim($d);
    if (preg_match('#^(\d{2})/(\d{2})/(\d{4})#', $d, $m)) return "$m[3]-$m[2]-$m[1]";
    if (preg_match('#^(\d{4})-(\d{2})-(\d{2})#', $d, $m)) return "$m[1]-$m[2]-$m[3]";
    return $d;
}
// Convert a search date (yyyy-mm-dd or dd/mm/yyyy) to yyyy-mm-dd for the local DB
function toDbDate(string $d): string {
    $d = trim($d);
    if ($d === '') return '';
    return normDate($d);
}

// --- Issuance notifications (TODO 91) ---------------------------------------
// Human label for an e-timologio invoice-type id (numeric). Falls back to the
// raw code. δελτία αποστολής (9.x → ids 50x) are handled by the caller (never
// notified) but mapped here for completeness.
function docTypeLabel(string $code): string {
    static $m = [
        '1'  => 'Τιμολόγιο Πώλησης (1.1)',   '2'  => 'Τιμολόγιο Ενδοκοινοτικό (1.2)',
        '3'  => 'Τιμολόγιο Τρίτων Χωρών (1.3)',
        '20' => 'Τιμολόγιο Παροχής Υπηρεσιών (2.1)', '21' => 'ΤΠΥ Ενδοκοινοτικό (2.2)',
        '22' => 'ΤΠΥ Τρίτων Χωρών (2.3)',    '23' => 'ΤΠΥ Τρίτων Χωρών',
        '57' => 'ΑΛΠ (11.1)',               '58' => 'ΑΠΥ (11.2)',
        '59' => 'Απόδειξη Λιανικής (11.3)',  '60' => 'Απόδειξη (11.4)',
        '61' => 'Απόδειξη (11.5)',
        '50' => 'Πιστωτικό Τιμολόγιο (5.1)',
    ];
    return $m[$code] ?? ('Παραστατικό τύπου ' . $code);
}

// Movement category for notification email filtering: 'invoice' | 'receipt' | 'credit'.
function notif_category(string $docType, string $docLabel = ''): string {
    if (mb_stripos($docLabel, 'Πιστωτικ') !== false || mb_stripos($docLabel, 'Ακύρωσ') !== false) return 'credit';
    if (in_array($docType, ['57', '58', '59', '60', '61'], true)) return 'receipt';
    if (in_array($docType, ['50', '51'], true)) return 'credit';
    return 'invoice';
}

// Record a notification (and optionally email the admin) after a successful REAL
// issue. NEVER call this for δελτία αποστολής (9.x). Safe to call with a draft/
// ===========================================================================
// ΑΠΟΣΤΟΛΗ ΜΕ EMAIL — κοινά εργαλεία για παραστατικό και καρτέλα
// ---------------------------------------------------------------------------
// Ένα σημείο φτιάχνει το κείμενο, τα συνημμένα και τον παραλήπτη, ώστε το ίδιο
// μήνυμα να βγαίνει είτε το πατήσει ο χρήστης, είτε φύγει αυτόματα μετά την
// έκδοση, είτε το στείλει η προγραμματισμένη αποστολή καρτελών.
// ===========================================================================

/** Ποσό σε ελληνική μορφή, χωρίς πρόσημο. */
function moneyGr(float $v): string { return number_format(abs($v), 2, ',', '.'); }

/**
 * Πώς λέγεται ένα υπόλοιπο στα ελληνικά.
 *
 * Θετικό = ο πελάτης χρωστά («προς πληρωμή»), αρνητικό = έχει πληρώσει
 * παραπάνω («πιστωτικό»). Το πρόσημο από μόνο του δεν λέει τίποτα σε όποιον
 * δεν κρατά λογιστικά βιβλία.
 */
function balanceWording(float $balance): array {
    if ($balance > 0.005)  return ['label' => 'υπόλοιπο προς πληρωμή', 'title' => 'Υπόλοιπο προς πληρωμή', 'amount' => moneyGr($balance), 'debit' => true];
    if ($balance < -0.005) return ['label' => 'πιστωτικό υπόλοιπο',    'title' => 'Πιστωτικό υπόλοιπο',    'amount' => moneyGr($balance), 'debit' => false];
    return ['label' => 'μηδενικό υπόλοιπο', 'title' => 'Υπόλοιπο', 'amount' => '0,00', 'debit' => false];
}

/**
 * Οι λογαριασμοί που έχει επιλέξει η εταιρεία να μπαίνουν στα email, σε απλό
 * κείμενο. Επιστρέφει '' όταν δεν υπάρχει κανένας επιλεγμένος.
 */
function bankBlockText(string $accountVat): string {
    $rows = array_values(array_filter(bank_accounts_get($accountVat), fn($r) => !empty($r['in_email'])));
    if (!$rows) return '';
    $out = "\nτραπεζικοί λογαριασμοί για την εξόφληση:\n";
    foreach ($rows as $r) {
        $out .= '• ' . ($r['bank'] !== '' ? $r['bank'] : 'τράπεζα') . ': ' . iban_pretty($r['iban']);
        if ($r['holder'] !== '') $out .= ' (δικαιούχος: ' . $r['holder'] . ')';
        $out .= "\n";
    }
    return $out;
}

/** Το ίδιο σε HTML, για το σώμα του μηνύματος. */
function bankBlockHtml(string $accountVat): string {
    $rows = array_values(array_filter(bank_accounts_get($accountVat), fn($r) => !empty($r['in_email'])));
    if (!$rows) return '';
    $items = '';
    foreach ($rows as $r) {
        $items .= '<tr><td style="padding:5px 14px 5px 0;color:#5b6b84;white-space:nowrap">'
               . htmlspecialchars($r['bank'] !== '' ? $r['bank'] : 'Τράπεζα', ENT_QUOTES) . '</td>'
               . '<td style="padding:5px 0;font-weight:600;font-family:Consolas,monospace">'
               . htmlspecialchars(iban_pretty($r['iban']), ENT_QUOTES) . '</td></tr>';
        if ($r['holder'] !== '') {
            $items .= '<tr><td></td><td style="padding:0 0 6px;color:#5b6b84;font-size:13px">δικαιούχος: '
                   . htmlspecialchars($r['holder'], ENT_QUOTES) . '</td></tr>';
        }
    }
    return '<div style="background:#f1f5f9;border-radius:8px;padding:14px 16px;margin:18px 0">'
        . '<strong>Τραπεζικοί λογαριασμοί</strong>'
        . '<table style="border-collapse:collapse;font-size:14px;margin-top:8px">' . $items . '</table></div>';
}

/**
 * Τα στοιχεία επικοινωνίας ενός πελάτη, ζωντανά από την ΑΑΔΕ.
 *
 * Δεν υπάρχει «read-only» endpoint: εντοπίζουμε την καρτέλα του πελάτη και
 * διαβάζουμε τα πεδία της φόρμας, ακριβώς όπως κάνει και η `updateCustomer()`
 * πριν γράψει.
 */
function customerContactFetch(\CurlHandle $ch, string $customerVat): array {
    $blank = ['email' => '', 'phone1' => '', 'phone2' => '', 'name' => ''];
    $located = findCustomerViewUrl($ch, $customerVat, '');
    if (empty($located['success']) || empty($located['view_url'])) return $blank;
    $html = curlGet($ch, (string)$located['view_url']);
    if (!$html) return $blank;
    return [
        'email'  => trim(htmlInputValue($html, 'customer.CustomerEmail')),
        'phone1' => trim(htmlInputValue($html, 'customer.CustomerPhone1')),
        'phone2' => trim(htmlInputValue($html, 'customer.CustomerPhone2')),
        'name'   => trim(htmlInputValue($html, 'customer.CustomerName')),
    ];
}

// --- Πλήρη στοιχεία πελάτη (Τ.Κ., email, τηλέφωνα, ΔΟΥ, επάγγελμα) -------------
//
// Η λίστα πελατών της ΑΑΔΕ δίνει μόνο κωδικό, ΑΦΜ, επωνυμία, διεύθυνση, πόλη.
// Ο Τ.Κ. ζει μόνο στη σελίδα του πελάτη — και χωρίς αυτόν η ΟΡΙΣΤΙΚΗ έκδοση
// κόβεται («address has incomplete content … postalCode»), ενώ η φόρμα
// «Επεξεργασία πελάτη» έδειχνε κενά πεδία που στην ΑΑΔΕ ήταν γεμάτα.
//
// Κάθε πελάτης διαβάζεται ΜΙΑ φορά και μένει στη βάση (`custdetails`)· ξανα-
// ελέγχεται στο παρασκήνιο όταν περάσει το CUST_DETAILS_TTL.
const CUST_DETAILS_TTL = 86400;

function custDetailsKey(string $code, string $vat): string {
    return trim($code) . '|' . trim($vat);
}

/** Διαβάζει τη σελίδα «Προβολή πελάτη». `null` = δεν απάντησε. */
function customerDetailsFromView(\CurlHandle $ch, string $viewUrl): ?array {
    if ($viewUrl === '') return null;
    $url = preg_match('#^https?://#i', $viewUrl) ? $viewUrl
         : (preg_replace('#/timologio$#', '', BASE_URL) . '/' . ltrim($viewUrl, '/'));
    $html = curlGet($ch, $url);
    if ($html === '' || stripos($html, 'customer.CustomerZipCode') === false) return null;
    $v = static fn(string $n): string => trim(htmlInputValue($html, $n));
    return [
        'zip'             => $v('customer.CustomerZipCode'),
        'email'           => $v('customer.CustomerEmail'),
        'phone1'          => $v('customer.CustomerPhone1'),
        'phone2'          => $v('customer.CustomerPhone2'),
        'doy'             => $v('customer.Doy'),
        'job_description' => $v('customer.JobDescription'),
        'address'         => $v('customer.CustomerAddress'),
        'city'            => $v('customer.CustomerCity'),
        'fetched_at'      => time(),
    ];
}

function custDetailsAll(string $accountVat): array {
    try { return (array)((cache_get($accountVat, 'custdetails') ?? [])['rows'] ?? []); }
    catch (\Throwable $e) { return []; }
}

/** Τα ΓΝΩΣΤΑ στοιχεία ενός πελάτη, χωρίς ταξίδι στην ΑΑΔΕ. */
function custDetailsFind(string $accountVat, string $vat = '', string $code = ''): ?array {
    $all = custDetailsAll($accountVat);
    if ($code !== '' || $vat !== '') {
        $k = custDetailsKey($code, $vat);
        if (isset($all[$k])) return $all[$k];
    }
    if ($vat !== '') {
        foreach ($all as $k => $d) {
            if (substr((string)$k, -strlen('|' . $vat)) === '|' . $vat) return $d;
        }
    }
    return null;
}

/**
 * Συμπληρώνει τα στοιχεία που λείπουν από τη λίστα πελατών.
 *
 * Ό,τι είναι στη βάση μπαίνει αμέσως. Ό,τι λείπει (ή πάλιωσε) διαβάζεται από την
 * ΑΑΔΕ όσο προλαβαίνει ο χρόνος· τα υπόλοιπα γυρίζουν στο `details_pending` και
 * τα ζητά η σελίδα στο παρασκήνιο.
 */
function enrichCustomerDetails(\CurlHandle $ch, array &$rows, float $budget = 8.0): int {
    if (!defined('COMPANY_VAT') || COMPANY_VAT === '') return 0;
    $all = custDetailsAll(COMPANY_VAT);
    $t0 = microtime(true);
    $changed = false;
    $pending = 0;
    foreach ($rows as &$r) {
        $k = custDetailsKey((string)($r['code'] ?? ''), (string)($r['vat'] ?? ''));
        $have = $all[$k] ?? null;
        $stale = !$have || (time() - (int)($have['fetched_at'] ?? 0)) > CUST_DETAILS_TTL;
        if ($stale && !empty($r['view_url']) && microtime(true) - $t0 <= $budget) {
            $got = null;
            try { $got = customerDetailsFromView($ch, (string)$r['view_url']); } catch (\Throwable $e) {}
            if ($got !== null) { $all[$k] = $have = $got; $changed = true; $stale = false; }
        }
        if ($stale) $pending++;
        if ($have) {
            foreach (['zip', 'email', 'phone1', 'phone2', 'doy', 'job_description'] as $f) {
                if ((string)($have[$f] ?? '') !== '') $r[$f] = (string)$have[$f];
            }
            // Το email πάει ΚΑΙ στο αντίγραφο επαφών που διαβάζει η αποστολή.
            $cv = trim((string)($r['vat'] ?? ''));
            if ($changed && $cv !== '' && (string)($have['email'] ?? '') !== '') {
                try {
                    $known = customer_contact_get(COMPANY_VAT, $cv);
                    if ($known['email'] === '') customer_contact_set(COMPANY_VAT, $cv, [
                        'email' => $have['email'], 'phone1' => $have['phone1'] ?? '',
                        'phone2' => $have['phone2'] ?? '', 'name' => (string)($r['name'] ?? ''),
                    ]);
                } catch (\Throwable $e) {}
            }
        }
        unset($r['view_url']);
    }
    unset($r);
    if ($changed) { try { cache_set(COMPANY_VAT, 'custdetails', $all); } catch (\Throwable $e) {} }
    return $pending;
}

// --- Μνήμη λιστών χωρίς σύνδεση στην ΑΑΔΕ ------------------------------------
//
// Κάθε αίτημα προς την ΑΑΔΕ ξεκινά με ΠΛΗΡΗ σύνδεση (~1 δευτ.), και ο τοπικός
// server εξυπηρετεί ένα αίτημα τη φορά: πέντε «ανανεώσεις» στο παρασκήνιο
// έκαναν τον οδηγό της Έκδοσης να περιμένει πίσω τους. Μια λίστα που
// επιβεβαιώθηκε πρόσφατα απαντιέται από τη βάση, χωρίς σύνδεση.
//
// Η μνήμη είναι η ΠΗΓΗ για το UI· η ΑΑΔΕ ρωτιέται μόνο όταν (α) αλλάξαμε εμείς
// κάτι (σημάδι dirty), (β) ο έλεγχος «νέα στην ΑΑΔΕ» βρήκε κίνηση που δεν
// έγινε από εδώ (σημαδεύει dirty τα σχετικά είδη), (γ) πέρασε το παράθυρο
// εμπιστοσύνης, ή (δ) ο χρήστης πάτησε ρητά «Ανανέωση» (force). Στον server ο
// scheduler ξαναβεβαιώνει τη μνήμη στο παρασκήνιο (`sync_all`), οπότε ο χρήστης
// δεν περιμένει ποτέ την ΑΑΔΕ για να δει μια λίστα.
const SYNC_TRUST_SECONDS = 21600;      // 6 ώρες για πελάτες/είδη/σειρές/κατηγορίες/κρατήσεις
const DOCS_TRUST_SECONDS = 1800;       // παραστατικά: 30' (ο έλεγχος newdocs τρέχει ωριαία)
const BG_SYNC_KINDS = ['customers', 'products', 'series', 'deductions', 'categories', 'prodcats', 'invtypes', 'drafts', 'newdocs'];

/** Μπορεί η μνήμη ενός είδους να απαντήσει χωρίς ΑΑΔΕ; */
function cacheTrusted(string $vat, string $kind, ?array $c = null): bool {
    $c = $c ?? cache_get($vat, $kind);
    $age = cacheAgeSeconds($c);
    if (!$c || $age === null) return false;
    if (setting_get(cacheDirtyKey($vat, $kind)) !== '') return false;
    return $age < ($kind === 'docs' ? DOCS_TRUST_SECONDS : SYNC_TRUST_SECONDS);
}

function cacheAgeSeconds(?array $c): ?int {
    if (!$c) return null;
    $ts = strtotime((string)$c['synced_at'] . ' UTC');
    return $ts ? max(0, time() - $ts) : null;
}

function cacheDirtyKey(string $vat, string $kind): string { return 'cache.dirty.' . $vat . '.' . $kind; }

/** Σημαδεύει λίστες που ΑΛΛΑΞΑΜΕ εμείς: η επόμενη ανανέωση πάει στην ΑΑΔΕ. */
function cacheMarkDirty(string $vat, array $kinds): void {
    if ($vat === '') return;
    foreach ($kinds as $k) { try { setting_set(cacheDirtyKey($vat, $k), '1'); } catch (\Throwable $e) {} }
}

/**
 * Αν η έκδοση άλλαξε την επωνυμία της φόρμας (βλ. authoritativeCounterpart),
 * το λέμε στον χρήστη και επιστρέφουμε την επωνυμία που ΠΡΑΓΜΑΤΙΚΑ μπήκε —
 * αυτή πάει και στην ειδοποίηση, όχι η λάθος της φόρμας.
 */
function annotateNameCorrection(&$result, string $name): string {
    $nc = $GLOBALS['__nameCorrected'] ?? null;
    if (!is_array($nc)) return $name;
    if (is_array($result)) {
        $result['name_corrected'] = $nc;
        $msg = 'Η επωνυμία διορθώθηκε σε «' . $nc['to'] . '» (από '
             . ($nc['source'] === 'taxis' ? 'Taxisnet' : 'την καρτέλα πελάτη') . ') — η φόρμα έγραφε «' . $nc['from'] . '».';
        $result['warning'] = trim(($result['warning'] ?? '') . ' ' . $msg);
    }
    return (string)$nc['to'];
}

// --- Χαιρετισμός email ---------------------------------------------------------
/** «Καλημέρα» ως τις 12:00, μετά «Καλησπέρα» — με την ώρα ΑΠΟΣΤΟΛΗΣ, ώρα Ελλάδας. */
function mailGreeting(?int $ts = null): string {
    $d = new \DateTime('@' . ($ts ?? time()));
    $d->setTimezone(new \DateTimeZone('Europe/Athens'));
    return (int)$d->format('G') < 12 ? 'Καλημέρα' : 'Καλησπέρα';
}

/** Το κείμενο γράφτηκε νωρίτερα· ο χαιρετισμός διορθώνεται τη στιγμή που φεύγει. */
function mailFixGreeting(string $body, ?int $ts = null): string {
    return (string)preg_replace('/^(\s*)(Καλημέρα|Καλησπέρα)\b/u', '${1}' . mailGreeting($ts), $body, 1);
}

/** Η επωνυμία της εταιρείας για την υπογραφή — ΧΩΡΙΣ το ΑΦΜ. */
function mailCompanyName(string $accountVat): string {
    try { $a = account_by_vat($accountVat); } catch (\Throwable $e) { $a = null; }
    $label = trim((string)($a['label'] ?? ''));
    return trim((string)preg_replace('/\s*[\(\[]?\s*(ΑΦΜ[:\s]*)?\d{9}\s*[\)\]]?\s*$/u', '', $label));
}

/**
 * Το email του πελάτη: πρώτα από το τοπικό αντίγραφο, αλλιώς ζωντανά από την
 * ΑΑΔΕ (και τότε το κρατάμε, ώστε να μη ξαναρωτήσουμε).
 */
function customerEmailFor(\CurlHandle $ch, string $accountVat, string $customerVat): string {
    $customerVat = trim($customerVat);
    if ($customerVat === '') return '';
    $known = customer_contact_get($accountVat, $customerVat);
    if ($known['email'] !== '') return $known['email'];
    $det = custDetailsFind($accountVat, $customerVat);
    if ($det && (string)($det['email'] ?? '') !== '') return (string)$det['email'];
    try { $info = customerContactFetch($ch, $customerVat); }
    catch (\Throwable $e) { return ''; }
    if (trim($info['email']) !== '') customer_contact_set($accountVat, $customerVat, $info);
    return trim($info['email']);
}

/**
 * Στέλνει το εκδοθέν παραστατικό στον πελάτη, αν η εταιρεία το έχει ζητήσει.
 *
 * Τρέχει μέσα από το `notifyIssue()`, δηλαδή ΜΕΤΑ την επιτυχή έκδοση: μια
 * αποτυχία εδώ δεν πρέπει ποτέ να «χαλάσει» ένα παραστατικό που έχει ήδη πάρει
 * ΜΑΡΚ, γι' αυτό κάθε σφάλμα καταλήγει στο ημερολόγιο ενεργειών αντί για
 * εξαίρεση.
 */
function autoSendIssuedDocument(string $accountVat, array $d): void {
    if (!function_exists('mail_enabled') || !mail_enabled()) return;
    $prefs = mail_prefs_get($accountVat);
    if (empty($prefs['auto_send_doc'])) return;

    global $ch;
    if (!isset($ch) || !($ch instanceof \CurlHandle)) return;

    $actor    = (int)($d['actor_user_id'] ?? 0);
    $buyerVat = trim((string)($d['buyer_vat'] ?? ''));
    $to = customerEmailFor($ch, $accountVat, $buyerVat);
    if ($to === '') {
        audit_log_add($actor, $accountVat, 'auto_email_skipped',
                      ['mark' => $d['mark'] ?? '', 'reason' => 'χωρίς email πελάτη', 'buyer_vat' => $buyerVat]);
        return;
    }

    $mark = (string)($d['mark'] ?? '');
    $pdf = fetchInvoicePdfBytes($ch, $mark);
    if ($pdf === null) {
        audit_log_add($actor, $accountVat, 'auto_email_failed', ['mark' => $mark, 'reason' => 'δεν κατέβηκε το PDF']);
        return;
    }

    $ref     = trim(((string)($d['series'] ?? '')) . ' ' . ((string)($d['aa'] ?? '')));
    $label   = trim((string)($d['doc_label'] ?? 'Παραστατικό'));
    $subject = trim($label . ' ' . $ref);
    $total   = moneyGr((float)($d['amount_total'] ?? 0));

    $buyerName = trim((string)($d['buyer_name'] ?? ''));
    $hello     = mailGreeting() . ($buyerName !== '' ? ' ' . $buyerName : ' σας') . ',';
    $company   = mailCompanyName($accountVat);
    $lines = [
        $hello,
        '',
        'σας αποστέλλουμε συνημμένο το παραστατικό ' . $ref . ' με ημερομηνία ' . date('d/m/Y')
            . ', συνολικής αξίας ' . $total . ' €.',
    ];
    $bank = bankBlockText($accountVat);
    if ($bank !== '') $lines[] = $bank;
    if ($company !== '') { $lines[] = ''; $lines[] = 'Με εκτίμηση,'; $lines[] = $company; }

    $inner = '<p>' . htmlspecialchars($hello, ENT_QUOTES) . '</p><p>σας αποστέλλουμε συνημμένο το παραστατικό σας.</p>'
        . mail_kv([
            ['Παραστατικό', $subject],
            ['Ημερομηνία', date('d/m/Y')],
            ['Σύνολο', $total . ' €'],
            ['ΜΑΡΚ', $mark],
          ])
        . bankBlockHtml($accountVat)
        . ($company !== '' ? '<p>Με εκτίμηση,<br>' . htmlspecialchars($company, ENT_QUOTES) . '</p>' : '');

    $files = [['name' => 'ΠΑΡΑΣΤΑΤΙΚΟ-' . $mark . '.pdf', 'mime' => 'application/pdf', 'data' => $pdf]];
    $html  = mail_template($subject, $inner);
    $text  = implode("\n", $lines);

    $ok = send_mail($to, $subject, $html, $text, $files);
    audit_log_add($actor, $accountVat, $ok ? 'auto_email_sent' : 'auto_email_failed', ['mark' => $mark, 'to' => $to]);

    $bcc = trim((string)$prefs['auto_send_bcc']);
    if ($ok && $bcc !== '') {
        try { send_mail($bcc, '[αντίγραφο] ' . $subject, $html, $text, $files); } catch (\Throwable $e) {}
    }
}

/**
 * Υπόλοιπα ΟΛΩΝ των πελατών σε ένα πέρασμα.
 *
 * Η `buildLedger()` κάνει μία κλήση στην ΑΑΔΕ ανά πελάτη· για αποστολή σε
 * δεκάδες πελάτες αυτό είναι δεκάδες κλήσεις για δεδομένα που έρχονται ήδη όλα
 * μαζί. Εδώ ζητάμε μία φορά τα παραστατικά της περιόδου και τα ομαδοποιούμε.
 */
function ledgerBalancesAll(\CurlHandle $ch, string $from, string $to): array {
    $inv = searchInvoices($ch, $from, $to, '', '', '', '', '0');
    $acc = [];
    $touch = function (string $vat) use (&$acc) {
        if (!isset($acc[$vat])) $acc[$vat] = ['vat' => $vat, 'name' => '', 'debit' => 0.0, 'credit' => 0.0, 'docs' => 0, 'entries' => []];
    };
    foreach (($inv['invoices'] ?? []) as $iv) {
        $vat = trim((string)($iv['buyer_vat'] ?? ''));
        if ($vat === '') continue;
        $touch($vat);
        $amt = parseMoney((string)($iv['total'] ?? '0'));
        $acc[$vat]['debit'] += $amt;
        $acc[$vat]['docs']++;
        $acc[$vat]['entries'][] = [
            'kind' => 'invoice', 'date' => (string)($iv['issue_date'] ?? ''),
            'series' => (string)($iv['series'] ?? ''), 'aa' => (string)($iv['aa'] ?? ''),
            'debit' => round($amt, 2), 'credit' => 0.0,
        ];
    }
    foreach (payments_list(COMPANY_VAT, '', toDbDate($from), toDbDate($to)) as $p) {
        $vat = trim((string)$p['customer_vat']);
        if ($vat === '') continue;
        $touch($vat);
        $acc[$vat]['credit'] += (float)$p['amount'];
        if ($acc[$vat]['name'] === '') $acc[$vat]['name'] = trim((string)$p['customer_name']);
        $acc[$vat]['entries'][] = [
            'kind' => 'payment', 'date' => payment_date_gr((string)$p['pay_date']),
            'series' => '', 'aa' => '',
            'debit' => 0.0, 'credit' => round((float)$p['amount'], 2),
        ];
    }

    // Ονόματα: ο κατάλογος παραστατικών δίνει μόνο ΑΦΜ, οπότε η επωνυμία
    // έρχεται από τη μνήμη πελατών — και ο πελάτης πρέπει να δει το όνομά του.
    $names = [];
    foreach ((cache_get(COMPANY_VAT, 'customers')['rows'] ?? []) as $c) {
        $v = trim((string)($c['vat'] ?? ''));
        if ($v !== '') $names[$v] = trim((string)($c['name'] ?? ''));
    }
    $emails = customer_emails_all(COMPANY_VAT);

    $out = [];
    foreach ($acc as $vat => $row) {
        $meta = customer_meta_get(COMPANY_VAT, $vat);
        $opening = (float)($meta['opening_balance'] ?? 0);
        $row['opening'] = round($opening, 2);
        $row['debit']   = round($row['debit'], 2);
        $row['credit']  = round($row['credit'], 2);
        $row['balance'] = round($opening + $row['debit'] - $row['credit'], 2);
        if ($row['name'] === '') $row['name'] = $names[$vat] ?? (string)($meta['customer_name'] ?? '');
        $row['email'] = $emails[$vat] ?? '';
        usort($row['entries'], fn($a, $b) => strcmp(normDate($a['date']), normDate($b['date'])));
        $out[] = $row;
    }
    usort($out, fn($a, $b) => $b['balance'] <=> $a['balance']);
    return $out;
}

/**
 * Οι κινήσεις της περιόδου σε πίνακα HTML, για το σώμα του μηνύματος.
 *
 * Η προγραμματισμένη αποστολή τρέχει χωρίς browser, και ο server δεν έχει
 * γεννήτρια PDF με ελληνικά (η καρτέλα φτιάχνεται με jsPDF στον client). Αντί
 * να στείλει κενό μήνυμα ή να μη σταλεί τίποτα, η καρτέλα μπαίνει ΜΕΣΑ στο
 * email — ο πελάτης βλέπει ακριβώς τα ίδια στοιχεία.
 */
function ledgerTableHtml(array $entries, float $opening): string {
    $rows = '<tr>'
        . '<th style="text-align:left;padding:6px 10px 6px 0;border-bottom:1px solid #d7e0ec">Ημ/νία</th>'
        . '<th style="text-align:left;padding:6px 10px 6px 0;border-bottom:1px solid #d7e0ec">Κίνηση</th>'
        . '<th style="text-align:right;padding:6px 10px 6px 0;border-bottom:1px solid #d7e0ec">Χρέωση</th>'
        . '<th style="text-align:right;padding:6px 10px 6px 0;border-bottom:1px solid #d7e0ec">Πίστωση</th>'
        . '<th style="text-align:right;padding:6px 0;border-bottom:1px solid #d7e0ec">Υπόλοιπο</th></tr>';
    $running = $opening;
    if (abs($opening) > 0.005) {
        $rows .= '<tr><td colspan="4" style="padding:5px 10px 5px 0;color:#5b6b84">Υπόλοιπο από προηγούμενη περίοδο</td>'
              . '<td style="padding:5px 0;text-align:right;font-weight:600">' . moneyGr($opening) . '</td></tr>';
    }
    foreach ($entries as $e) {
        $running += (float)$e['debit'] - (float)$e['credit'];
        $what = $e['kind'] === 'payment'
            ? 'Πληρωμή'
            : trim('Παραστατικό ' . (string)($e['series'] ?? '') . ' ' . (string)($e['aa'] ?? ''));
        $rows .= '<tr>'
            . '<td style="padding:5px 10px 5px 0;white-space:nowrap">' . htmlspecialchars((string)$e['date'], ENT_QUOTES) . '</td>'
            . '<td style="padding:5px 10px 5px 0">' . htmlspecialchars($what, ENT_QUOTES) . '</td>'
            . '<td style="padding:5px 10px 5px 0;text-align:right">' . ((float)$e['debit'] > 0 ? moneyGr((float)$e['debit']) : '') . '</td>'
            . '<td style="padding:5px 10px 5px 0;text-align:right">' . ((float)$e['credit'] > 0 ? moneyGr((float)$e['credit']) : '') . '</td>'
            . '<td style="padding:5px 0;text-align:right;font-weight:600">' . moneyGr($running) . '</td></tr>';
    }
    return '<table style="border-collapse:collapse;font-size:13px;width:100%;margin:14px 0">' . $rows . '</table>';
}

/**
 * Η μαζική/προγραμματισμένη αποστολή καρτελών.
 *
 * `$force` = «τρέξε τώρα» από το UI· χωρίς αυτό στέλνει μόνο τη σωστή ημέρα
 * του μήνα και το πολύ μία φορά ανά μήνα (`sched_last`), ώστε ένα cron που
 * χτυπά κάθε λεπτό να μη βομβαρδίσει τους πελάτες.
 */
function runLedgerDispatch(\CurlHandle $ch, string $accountVat, string $from, string $to, bool $force = false): array {
    $prefs = mail_prefs_get($accountVat);
    if (!$force && empty($prefs['sched_enabled'])) {
        return ['success' => true, 'skipped' => 'ανενεργή προγραμματισμένη αποστολή', 'sent' => 0];
    }
    if (!mail_smtp_ready()) {
        return ['success' => false, 'error' => 'Η αποστολή καρτελών γίνεται μόνο με SMTP — λείπουν τα στοιχεία SMTP', 'sent' => 0];
    }
    $month = date('Y-m');
    if (!$force) {
        if ((int)date('j') !== (int)$prefs['sched_day']) {
            return ['success' => true, 'skipped' => 'δεν είναι η ημέρα αποστολής', 'sent' => 0];
        }
        if ((string)$prefs['sched_last'] === $month) {
            return ['success' => true, 'skipped' => 'έχει ήδη σταλεί αυτόν τον μήνα', 'sent' => 0];
        }
    }

    $rows = ledgerBalancesAll($ch, $from, $to);
    $bankPdf = bank_pdf_get($accountVat);
    $bankFile = null;
    if ($bankPdf) {
        $raw = base64_decode($bankPdf['b64'], true);
        if ($raw !== false && strlen($raw) > 100) {
            $bankFile = ['name' => $bankPdf['name'], 'mime' => 'application/pdf', 'data' => $raw];
        }
    }
    $period = $from . ' – ' . $to;
    $sent = 0; $skipped = []; $failed = [];

    foreach ($rows as $r) {
        if (!empty($prefs['sched_only_debit']) && $r['balance'] <= 0.005) continue;
        if ((float)$prefs['sched_min'] > 0 && abs($r['balance']) < (float)$prefs['sched_min']) continue;
        $to_ = trim((string)$r['email']);
        if ($to_ === '' || !filter_var($to_, FILTER_VALIDATE_EMAIL)) {
            $skipped[] = $r['name'] !== '' ? $r['name'] : $r['vat'];
            continue;
        }
        $body = ledgerMailBody($accountVat, [
            'name'    => $r['name'],
            'balance' => (float)$r['balance'],
            'period'  => $period,
        ]);
        $html = mail_template($body['subject'],
            '<p>' . htmlspecialchars(explode("\n", $body['text'])[0], ENT_QUOTES) . '</p>'
            . '<p>σας αποστέλλουμε την καρτέλα κινήσεων για το διάστημα <strong>'
            . htmlspecialchars($period, ENT_QUOTES) . '</strong>.</p>'
            . ledgerTableHtml($r['entries'] ?? [], (float)$r['opening'])
            . mail_kv([[balanceWording((float)$r['balance'])['title'], moneyGr((float)$r['balance']) . ' €']])
            . ((float)$r['balance'] > 0.005 ? bankBlockHtml($accountVat) : ''));
        $files = ((float)$r['balance'] > 0.005 && $bankFile) ? [$bankFile] : [];
        $ok = send_mail($to_, $body['subject'], $html, $body['text'], $files, 'smtp');
        if ($ok) { $sent++; } else { $failed[] = $to_; }
    }

    if (!$force) mail_prefs_set($accountVat, ['sched_last' => $month]);
    audit_log_add(0, $accountVat, 'ledger_dispatch',
                  ['sent' => $sent, 'χωρίς email' => count($skipped), 'αποτυχίες' => count($failed), 'force' => $force]);
    return [
        'success' => true, 'sent' => $sent,
        'no_email' => $skipped, 'failed' => $failed,
        'from' => $from, 'to' => $to,
    ];
}

/**
 * Το μήνυμα της καρτέλας: απευθύνεται στην **επωνυμία** του πελάτη (όχι στο
 * ΑΦΜ του — κανείς δεν αναγνωρίζει τον εαυτό του από εννιά ψηφία) και λέει με
 * λέξεις αν το υπόλοιπο είναι προς πληρωμή ή πιστωτικό.
 */
function ledgerMailBody(string $accountVat, array $info): array {
    $name    = trim((string)($info['name'] ?? ''));
    // Χαιρετισμός με την ώρα αποστολής και την επωνυμία — ποτέ το ΑΦΜ.
    $who     = mailGreeting() . ($name !== '' && !preg_match('/^\d{9}$/', $name) ? ' ' . $name : ' σας');
    if (!array_key_exists('company', $info)) $info['company'] = mailCompanyName($accountVat);
    $bal     = balanceWording((float)($info['balance'] ?? 0));
    $period  = trim((string)($info['period'] ?? ''));
    $company = trim((string)($info['company'] ?? ''));

    $subject = 'Καρτέλα πελάτη' . ($name !== '' ? ' — ' . $name : '');
    $lines = [
        $who . ',',
        '',
        'σας αποστέλλουμε συνημμένη την καρτέλα κινήσεων'
            . ($period !== '' ? ' για το διάστημα ' . $period : '') . '.',
        '',
        // Το μηδέν δεν έχει «τρέχον υπόλοιπο προς πληρωμή» — διαβάζεται σαν λάθος.
        abs((float)($info['balance'] ?? 0)) < 0.005
            ? 'το υπόλοιπό σας είναι μηδενικό — δεν εκκρεμεί πληρωμή.'
            : 'το τρέχον ' . $bal['label'] . ' είναι ' . $bal['amount'] . ' €.',
    ];
    // Οι λογαριασμοί μπαίνουν μόνο όταν υπάρχει κάτι να πληρωθεί. Σε πιστωτικό
    // υπόλοιπο θα διάβαζαν σαν απαίτηση.
    $bank = $bal['debit'] ? bankBlockText($accountVat) : '';
    if ($bank !== '') $lines[] = $bank;
    if ($company !== '') { $lines[] = ''; $lines[] = 'Με εκτίμηση,'; $lines[] = $company; }

    $inner = '<p>' . htmlspecialchars($who, ENT_QUOTES) . ',</p>'
        . '<p>σας αποστέλλουμε συνημμένη την καρτέλα κινήσεων'
        . ($period !== '' ? ' για το διάστημα <strong>' . htmlspecialchars($period, ENT_QUOTES) . '</strong>' : '') . '.</p>'
        . mail_kv([[$bal['title'], $bal['amount'] . ' €']])
        . ($bal['debit'] ? bankBlockHtml($accountVat) : '');

    return ['subject' => $subject, 'text' => implode("\n", $lines), 'html' => mail_template($subject, $inner)];
}

// failed result — it no-ops unless a ΜΑΡΚ was obtained.
/**
 * Ό,τι πήρε ΜΑΡΚ από αυτή την εφαρμογή μπαίνει αμέσως στη μνήμη του ελέγχου ΑΑΔΕ.
 *
 * ΓΙΑΤΙ: ο έλεγχος «τι νέο έχει η ΑΑΔΕ» ρωτούσε **μόνο** τον πίνακα των
 * ειδοποιήσεων για να ξεχωρίσει τα δικά μας παραστατικά από τα ξένα. Τις
 * ειδοποιήσεις όμως τις σβήνει ο χρήστης με το «✕» — και μόλις σβηστεί εκείνη
 * του τιμολογίου, ο επόμενος έλεγχος το ξαναβρίσκει σαν άγνωστο και στέλνει
 * **δεύτερο** email για το ίδιο ακριβώς παραστατικό. Ένα εκδόθηκε, δύο
 * ειδοποιήσεις: μία «Νέο παραστατικό» από την έκδοση και μία «Έλεγχος ΑΑΔΕ»
 * λίγο αργότερα.
 *
 * Η κρυφή μνήμη `newdocs` είναι το σωστό μέρος: εκεί ζει η λίστα «τι είχε η
 * ΑΑΔΕ την τελευταία φορά», ο χρήστης δεν την αγγίζει, και ο έλεγχος τη
 * συμβουλεύεται ΠΡΙΝ από οτιδήποτε άλλο.
 *
 * Καλείται και για τα δελτία αποστολής (9.x), που επίτηδες ΔΕΝ γράφουν
 * ειδοποίηση — και γι' αυτό ακριβώς εμφανίζονταν ως «νέα» της ΑΑΔΕ.
 */
function markIssuedHere(array $result): void {
    if (empty($result['success']) || empty($result['mark'])) return;
    if (!defined('COMPANY_VAT') || COMPANY_VAT === '') return;
    $mk = (string)$result['mark'];
    $c  = cache_get(COMPANY_VAT, 'newdocs');
    // Χωρίς προηγούμενη σάρωση ο έλεγχος δεν τρέχει καθόλου (βλ. `$prev`),
    // οπότε δεν υπάρχει τίποτα να προστεθεί.
    if (!$c) return;
    $rows = (array)($c['rows'] ?? []);
    foreach ($rows as $r) {
        if ((string)($r['mark'] ?? '') === $mk) return;
    }
    $rows[] = ['mark' => $mk, 'series' => (string)($result['series'] ?? ''),
               'aa' => (string)($result['aa'] ?? '')];
    try { cache_set(COMPANY_VAT, 'newdocs', $rows); } catch (\Throwable $e) {}
    // Και στη ΜΟΝΙΜΗ λίστα, που ταξιδεύει και στην άλλη πλευρά.
    try { issued_marks_add(COMPANY_VAT, [$mk]); } catch (\Throwable $e) {}
    try { pushIssuedMark(COMPANY_VAT, $mk); } catch (\Throwable $e) {}
}

/**
 * Λέει ΑΜΕΣΩΣ στην άλλη πλευρά ότι αυτό το ΜΑΡΚ βγήκε από εδώ.
 *
 * Χωρίς αυτό, η ενημέρωση θα περίμενε τον επόμενο συγχρονισμό — και ο ωριαίος
 * έλεγχος της άλλης πλευράς προλαβαίνει: ο χρήστης έπαιρνε δεύτερο email πριν
 * προλάβουν οι δύο βάσεις να συμφωνήσουν.
 *
 * Best-effort και με κοντό χρονικό όριο: η έκδοση έχει ήδη πετύχει, και δεν
 * επιτρέπεται να περιμένει ο χρήστης για μια ενημέρωση που μπορεί να γίνει και
 * αργότερα, με τον κανονικό συγχρονισμό.
 */
function pushIssuedMark(string $accountVat, string $mark): void {
    if (!function_exists('link_is_local') || !link_is_local()) return;
    $stored = setting_get('link.key');
    if ($stored === '') return;
    [$base, $secret] = link_decode_key($stored);
    if ($base === '' || $secret === '') return;
    link_call($base, ['api' => 'issued'],
              ['vat' => $accountVat, 'marks' => $mark], 6, $secret);
}

/**
 * Όλα τα ΜΑΡΚ που έχει εκδώσει η σουίτα για αυτή την εταιρεία.
 *
 * Δύο πηγές, γιατί καμία δεν αρκεί μόνη της: το **ημερολόγιο ενεργειών** ξέρει
 * μόνο ό,τι εκδόθηκε σε ΑΥΤΗ την εγκατάσταση, και η **κοινή λίστα** ξέρει και
 * ό,τι εκδόθηκε στην άλλη — αλλά μόνο για όσο διάστημα κρατά (τα τελευταία 300).
 */
function issuedMarksFor(string $accountVat): array {
    $out = issuedMarksFromAudit($accountVat);
    foreach (issued_marks_all($accountVat) as $m) $out[$m] = true;
    return $out;
}

/**
 * Τα ΜΑΡΚ που έχει εκδώσει αυτή η εγκατάσταση, από το **ημερολόγιο ενεργειών**.
 *
 * Δεύτερο δίχτυ κάτω από το `markIssuedHere()`: το ημερολόγιο δεν σβήνεται από
 * κανένα κουμπί, οπότε απαντά και για παραστατικά που εκδόθηκαν πριν μπει η
 * μνήμη — ή σε εγκατάσταση όπου η κρυφή μνήμη καθαρίστηκε.
 */
function issuedMarksFromAudit(string $accountVat, int $limit = 400): array {
    $out = [];
    try {
        foreach (audit_log_list($accountVat, ['action' => 'issue'], $limit) as $row) {
            $mk = (string)(($row['detail'] ?? [])['mark'] ?? '');
            if ($mk !== '') $out[$mk] = true;
        }
    } catch (\Throwable $e) { /* το δίχτυ δεν είναι λόγος να σπάσει ο έλεγχος */ }
    return $out;
}

function notifyIssue(array $result, array $ctx): void {
    if (empty($result['success']) || empty($result['mark'])) return;
    $accountVat = defined('COMPANY_VAT') ? COMPANY_VAT : (string)($ctx['account_vat'] ?? '');
    if ($accountVat === '') return;
    $u = function_exists('current_user') ? current_user() : null;
    $docType = (string)($ctx['doc_type'] ?? '');
    $label   = (string)($ctx['doc_label'] ?? docTypeLabel($docType));
    $data = [
        'actor_user_id' => (int)($u['id'] ?? 0),
        'actor_email'   => (string)($u['email'] ?? ''),
        'actor_name'    => (string)($u['business_name'] ?? ''),
        'doc_type'      => $docType,
        'doc_label'     => $label,
        'series'        => (string)($ctx['series'] ?? ''),
        'aa'            => (string)($result['aa'] ?? ''),
        'mark'          => (string)$result['mark'],
        'buyer_vat'     => (string)($ctx['buyer_vat'] ?? ''),
        'buyer_name'    => (string)($ctx['buyer_name'] ?? ''),
        'amount_total'  => (float)($result['amount_total'] ?? 0),
        'source'        => (string)($ctx['source'] ?? ($GLOBALS['__issueSource'] ?? 'manual')),
    ];
    markIssuedHere($result);
    rememberInvoiceName($accountVat, $data['mark'], $data['buyer_name']);
    // Η αποτυχία δεν σταματά την έκδοση, αλλά ΔΕΝ σωπαίνει κιόλας: μια
    // ειδοποίηση που δεν γράφτηκε σημαίνει καμπάνα που δεν χτύπησε.
    try { notification_add($accountVat, $data); }
    catch (\Throwable $e) { error_log('notification_add: ' . $e->getMessage()); }
    try { notifyIssueEmail($accountVat, $data); } catch (\Throwable $e) {}
    // Και στον ΠΕΛΑΤΗ, αν η εταιρεία έχει ζητήσει αυτόματη αποστολή.
    try { autoSendIssuedDocument($accountVat, $data); } catch (\Throwable $e) {}
    // Το ημερολόγιο ενεργειών κρατά ΚΑΙ τις εκδόσεις: οι ειδοποιήσεις
    // διαβάζονται και σβήνουν, το log μένει.
    audit_log_add((int)($u['id'] ?? 0), $accountVat, 'issue', [
        'mark' => $data['mark'], 'type' => $docType,
        'series' => $data['series'], 'aa' => $data['aa'],
        'buyer_vat' => $data['buyer_vat'], 'total' => $data['amount_total'],
        'source' => $data['source'],
    ]);
}

// Best-effort branded email of an issuance notification to the accountant/admins
// (Resend or SMTP, per config). Each active staff member is emailed only if their
// personal preferences opt them in for this company + movement type. Config
// fallback addresses (MASTER_ADMIN_EMAIL / NOTIFY_ADMIN_EMAIL) always receive it.
function notifyIssueEmail(string $accountVat, array $d): void {
    if (!function_exists('mail_enabled') || !mail_enabled()) return;   // no email provider
    $category = notif_category((string)($d['doc_type'] ?? ''), (string)($d['doc_label'] ?? ''));
    $recipients = [];
    foreach (users_all() as $u) {
        if (!in_array($u['role'], ['master', 'editor'], true) || $u['status'] !== 'active' || $u['email'] === '') continue;
        if (notify_prefs_match(notify_prefs_get((int)$u['id']), $accountVat, $category)) $recipients[] = $u['email'];
    }
    // Config fallback addresses have no per-user prefs — always include them.
    if (defined('NOTIFY_ADMIN_EMAIL') && trim(NOTIFY_ADMIN_EMAIL) !== '' && trim(NOTIFY_ADMIN_EMAIL) !== '-') $recipients[] = trim(NOTIFY_ADMIN_EMAIL);
    if (defined('MASTER_ADMIN_EMAIL') && trim(MASTER_ADMIN_EMAIL) !== '') $recipients[] = trim(MASTER_ADMIN_EMAIL);
    $recipients = array_values(array_unique(array_filter($recipients)));
    if (empty($recipients)) return;
    $amount = number_format((float)$d['amount_total'], 2, ',', '.');
    $srcL = $d['source'] === 'scheduled' ? 'προγραμματισμένη έκδοση' : ($d['source'] === 'bulk' ? 'μαζική έκδοση' : 'χειροκίνητη');
    $subject = 'Νέο παραστατικό: ' . $d['doc_label'] . ' · ΜΑΡΚ ' . $d['mark'];
    $rows = [
        ['Επιχείρηση (ΑΦΜ)', $accountVat],
        ['Χρήστης', $d['actor_name'] ?: $d['actor_email']],
        ['Τύπος', $d['doc_label']],
        ['Σειρά / ΑΑ', ($d['series'] !== '' ? $d['series'] . ' / ' : '') . $d['aa']],
        ['Πελάτης', $d['buyer_name'] ?: $d['buyer_vat']],
        ['Σύνολο', $amount . ' €'],
        ['ΜΑΡΚ', $d['mark']],
        ['Τρόπος', $srcL],
        ['Ημ/νία', date('d/m/Y H:i')],
    ];
    $trs = '';
    foreach ($rows as [$k, $v]) {
        $trs .= '<tr><td style="padding:4px 10px 4px 0;color:#5b6b84;white-space:nowrap">' . htmlspecialchars($k, ENT_QUOTES)
             . '</td><td style="padding:4px 0;font-weight:600">' . htmlspecialchars((string)$v, ENT_QUOTES) . '</td></tr>';
    }
    $inner = '<p>Εκδόθηκε νέο παραστατικό.</p><table style="border-collapse:collapse;font-size:14px">' . $trs . '</table>';
    $html = mail_template('Νέο παραστατικό', $inner);
    foreach ($recipients as $to) { try { send_mail($to, $subject, $html); } catch (\Throwable $e) {} }
}

/**
 * Ειδοποίηση email για παραστατικά που βρέθηκαν στην ΑΑΔΕ και δεν εκδόθηκαν εδώ.
 *
 * Η καμπάνα της οθόνης τα έδειχνε ήδη — αλλά μόνο σε όποιον είχε την εφαρμογή
 * ανοιχτή και κοίταζε. Ο λογιστής που παρακολουθεί δέκα επιχειρήσεις δεν
 * κάθεται μπροστά στην οθόνη· το μαθαίνει από το email ή δεν το μαθαίνει.
 *
 * Ίδιοι κανόνες παραληπτών με τις εκδόσεις (`notifyIssueEmail`): προτιμήσεις
 * ανά χρήστη, ανά εταιρεία και ανά είδος κίνησης.
 */
function notifyAadeDiscoveryEmail(string $accountVat, array $docs): void {
    if (!function_exists('mail_enabled') || !mail_enabled() || !$docs) return;
    $recipients = [];
    foreach (users_all() as $u) {
        if (!in_array($u['role'], ['master', 'editor'], true) || $u['status'] !== 'active' || $u['email'] === '') continue;
        if (notify_prefs_match(notify_prefs_get((int)$u['id']), $accountVat, 'invoice')) $recipients[] = $u['email'];
    }
    if (defined('NOTIFY_ADMIN_EMAIL') && trim(NOTIFY_ADMIN_EMAIL) !== '' && trim(NOTIFY_ADMIN_EMAIL) !== '-') $recipients[] = trim(NOTIFY_ADMIN_EMAIL);
    if (defined('MASTER_ADMIN_EMAIL') && trim(MASTER_ADMIN_EMAIL) !== '') $recipients[] = trim(MASTER_ADMIN_EMAIL);
    $recipients = array_values(array_unique(array_filter($recipients)));
    if (!$recipients) return;

    $acc   = account_by_vat($accountVat);
    $who   = $acc ? ((string)$acc['label'] ?: $accountVat) : $accountVat;
    $trs   = '';
    foreach ($docs as $d) {
        $trs .= '<tr>'
             . '<td style="padding:4px 10px 4px 0">' . htmlspecialchars((string)($d['series'] ?? '') . ' ' . (string)($d['aa'] ?? ''), ENT_QUOTES) . '</td>'
             . '<td style="padding:4px 10px 4px 0">' . htmlspecialchars((string)($d['date'] ?? ''), ENT_QUOTES) . '</td>'
             . '<td style="padding:4px 10px 4px 0;text-align:right">' . htmlspecialchars((string)($d['total'] ?? ''), ENT_QUOTES) . '</td>'
             . '<td style="padding:4px 0;font-family:monospace;font-size:12px">' . htmlspecialchars((string)($d['mark'] ?? ''), ENT_QUOTES) . '</td>'
             . '</tr>';
    }
    $n = count($docs);
    $subject = $n === 1
        ? ('Νέο παραστατικό στην ΑΑΔΕ — ' . $who)
        : ($n . ' νέα παραστατικά στην ΑΑΔΕ — ' . $who);
    $inner = '<p>Βρέθηκ' . ($n === 1 ? 'ε' : 'αν') . ' στην πλατφόρμα της ΑΑΔΕ για την <b>'
           . htmlspecialchars($who, ENT_QUOTES) . '</b> (ΑΦΜ ' . htmlspecialchars($accountVat, ENT_QUOTES)
           . ') και <b>δεν εκδόθηκ' . ($n === 1 ? 'ε' : 'αν') . ' από την εφαρμογή</b>:</p>'
           . '<table style="border-collapse:collapse;font-size:14px">' . $trs . '</table>';
    $html = mail_template('🛰️ Έλεγχος ΑΑΔΕ', $inner);
    foreach ($recipients as $to) { try { send_mail($to, $subject, $html); } catch (\Throwable $e) {} }
    audit_log_add(0, $accountVat, 'aade_discovery_email', ['count' => $n, 'to' => count($recipients)]);
}

// --- API ENTRY POINT ---------------------------------------------------------

// ===========================================================================
// AUTH ACTIONS (?auth=…) — public ones reachable without a session; the rest
// (and every other action below) require login. Master-only actions checked too.
// ===========================================================================
$authAction = trim($_GET['auth'] ?? $_POST['auth'] ?? '');
if ($authAction !== '') {
    switch ($authAction) {
        case 'login':
            jsonResponse(auth_login(trim($_POST['email'] ?? $_GET['email'] ?? ''), (string)($_POST['password'] ?? $_GET['password'] ?? '')));
        case 'signup':
            jsonResponse(auth_signup(trim($_POST['email'] ?? ''), (string)($_POST['password'] ?? ''),
                                     trim($_POST['business_name'] ?? ''),
                                     trim((string)($_POST['join'] ?? $_GET['join'] ?? ''))));
        case 'forgot':
            jsonResponse(auth_forgot(trim($_POST['email'] ?? $_GET['email'] ?? '')));
        case 'reset':
            jsonResponse(auth_reset(trim($_POST['token'] ?? $_GET['token'] ?? ''), (string)($_POST['password'] ?? '')));
        case 'verify_email':
            jsonResponse(auth_verify_email(trim($_POST['token'] ?? $_GET['token'] ?? '')));
        case 'resend_verification':
            jsonResponse(auth_resend_verification(trim($_POST['email'] ?? $_GET['email'] ?? '')));
        case 'login_totp':   // second login step when 2FA is enabled
            jsonResponse(auth_login_totp(trim($_POST['code'] ?? $_GET['code'] ?? '')));
        case 'logout':
            auth_logout(); jsonResponse(['success' => true]);
        // ---- 2FA enrollment (logged-in user) ----
        case 'totp_setup': {
            if (!current_user()) jsonError('Απαιτείται σύνδεση', 401);
            jsonResponse(auth_totp_setup());
        }
        case 'totp_enable': {
            if (!current_user()) jsonError('Απαιτείται σύνδεση', 401);
            jsonResponse(auth_totp_enable(trim($_POST['code'] ?? $_GET['code'] ?? '')));
        }
        case 'totp_disable': {
            if (!current_user()) jsonError('Απαιτείται σύνδεση', 401);
            jsonResponse(auth_totp_disable((string)($_POST['verify'] ?? $_GET['verify'] ?? '')));
        }
        // ---- Per-admin email notification preferences (staff only) ----
        case 'notif_prefs_get': {
            $u = current_user();
            if (!$u) jsonError('Απαιτείται σύνδεση', 401);
            if (!user_is_staff($u)) jsonError('Μόνο για λογιστή/διαχειριστή', 403);
            jsonResponse([
                'success' => true,
                'prefs'   => notify_prefs_get((int)$u['id']),
                // Μόνο οι δικές του εταιρείες: ένας λογιστής δεν έχει λόγο να
                // βλέπει (ούτε να επιλέγει) τους πελάτες άλλου λογιστή.
                'companies' => array_map(fn($a) => ['vat' => (string)$a['vat'], 'label' => $a['label'] ?: $a['vat']], auth_visible_accounts($u)),
            ]);
        }
        case 'notif_prefs_set': {
            $u = current_user();
            if (!$u) jsonError('Απαιτείται σύνδεση', 401);
            if (!user_is_staff($u)) jsonError('Μόνο για λογιστή/διαχειριστή', 403);
            $companiesRaw = trim((string)($_POST['companies'] ?? $_GET['companies'] ?? '*'));
            $typesRaw     = trim((string)($_POST['types'] ?? $_GET['types'] ?? '*'));
            $split = fn($s) => ($s === '' || $s === '*') ? ['*'] : array_values(array_filter(array_map('trim', explode(',', $s))));
            notify_prefs_set((int)$u['id'], [
                'email_enabled' => !in_array(strtolower((string)($_POST['email_enabled'] ?? $_GET['email_enabled'] ?? '1')), ['0','false','no',''], true),
                'companies'     => $split($companiesRaw),
                'types'         => $split($typesRaw),
            ]);
            jsonResponse(['success' => true, 'prefs' => notify_prefs_get((int)$u['id'])]);
        }
        case 'me': {
            $u = current_user();
            if (!$u) jsonResponse(['success' => true, 'authenticated' => false]);
            $staff = user_is_staff($u);
            $accts = auth_visible_accounts($u);
            jsonResponse([
                'success' => true, 'authenticated' => true, 'user' => user_public($u),
                'is_staff' => $staff,
                'accounts' => array_map(fn($a) => ['vat' => $a['vat'], 'label' => $a['label'] ?: $a['vat']], $accts),
                'active' => defined('COMPANY_VAT') ? COMPANY_VAT : '',
            ]);
        }
        case 'change_password': {
            $u = current_user();
            if (!$u) jsonError('Απαιτείται σύνδεση', 401);
            if (!password_verify((string)($_POST['old_password'] ?? ''), $u['password_hash'])) jsonError('Λάθος τρέχων κωδικός');
            $np = (string)($_POST['password'] ?? '');
            if (strlen($np) < 8) jsonError('Ο νέος κωδικός πρέπει να έχει ≥ 8 χαρακτήρες');
            user_update((int)$u['id'], ['password_hash' => password_hash($np, PASSWORD_DEFAULT)]);
            // Τα «να με θυμάσαι» των άλλων συσκευών ακυρώνονται· αυτή εδώ παίρνει νέο.
            if (auth_is_shell_client()) auth_remember_issue(user_by_id((int)$u['id']));
            jsonResponse(['success' => true]);
        }
        // ---- Σύνδεση εφαρμογής υπολογιστή σε server (κλειδί πρόσβασης) ----
        // ΔΗΜΟΣΙΟ endpoint (χωρίς session): το κλειδί ΕΙΝΑΙ το διαπιστευτήριο.
        // Ο χρήστης επικολλά ένα κλειδί στην εφαρμογή του, εκείνη ρωτά εδώ και
        // παίρνει πίσω τη διεύθυνση στην οποία θα δουλεύει. Δεν ανοίγει
        // συνεδρία — ο χρήστης συνδέεται κανονικά μετά.
        case 'access_provision': {
            $key = trim((string)($_POST['key'] ?? $_GET['key'] ?? ''));
            $ks  = access_key_state($key);
            $u   = $ks['user'];
            // «Δεν σε ξέρω» μένει σκέτο: δεν βοηθάμε κάποιον να μαντέψει ποια
            // κλειδιά υπάρχουν. Ένα κλειδί όμως που ΤΑΥΤΟΠΟΙΗΘΗΚΕ σημαίνει ότι
            // ο καλών κρατά ήδη το μυστικό — δικαιούται να μάθει ΓΙΑΤΙ δεν
            // δουλεύει, αντί να ξαναδοκιμάζει το ίδιο κλειδί για μέρες.
            if ($ks['state'] === 'unknown' || !$u || ($u['status'] ?? '') !== 'active') {
                usleep(300000);
                jsonError('Το κλειδί δεν αναγνωρίστηκε', 403);
            }
            if ($ks['state'] !== 'ok') {
                $row = $ks['row'];
                $why = [
                    'revoked' => 'Το κλειδί ΑΝΑΚΛΗΘΗΚΕ από τον διαχειριστή του server. '
                               . 'Ζήτησέ του καινούριο — τα δεδομένα σου δεν χάθηκαν, '
                               . 'δουλεύεις κανονικά στα τοπικά.',
                    'expired' => 'Το κλειδί ΕΛΗΞΕ στις '
                               . date('d/m/Y', strtotime((string)$row['expires_at'])) . '. '
                               . 'Ζήτησε ανανέωση από τον διαχειριστή του server.',
                    'unpaid'  => 'Η συνδρομή/δωρεά για αυτό το κλειδί κάλυπτε ως τις '
                               . date('d/m/Y', strtotime((string)$row['paid_until'])) . '. '
                               . 'Η σύνδεση με τον server σταματά μέχρι να ανανεωθεί· '
                               . 'η εφαρμογή δουλεύει κανονικά στα τοπικά δεδομένα.',
                ][$ks['state']] ?? 'Το κλειδί δεν ισχύει.';
                jsonResponse(['success' => false, 'error' => $why,
                              'key_state' => $ks['state']], 403);
            }
            // ⚠️ ΤΟ EMAIL ΤΟΥ ΚΑΤΟΧΟΥ ΔΕΝ ΤΑΞΙΔΕΥΕΙ. Το κλειδί το εκδίδει ο
            // διαχειριστής και το δίνει σε ΑΛΛΟΝ: η απάντηση κατέληγε σε ξένη
            // οθόνη, που έγραφε «καταχωρήθηκε για τον λογαριασμό <το email του
            // διαχειριστή>» — πληροφορία που ούτε χρειάζεται ούτε του ανήκει.
            // Ταυτότητα του κλειδιού είναι η ΠΕΡΙΓΡΑΦΗ του.
            $row   = access_key_row($key);
            $keyId = (int)($row['id'] ?? 0);
            $claim = (string)($row['claim_token'] ?? '');
            $mine  = (int)($row['claimed_uid'] ?? 0);
            $owner = $mine > 0 ? user_by_id($mine) : null;
            // «Έτοιμο» σημαίνει: υπάρχει λογαριασμός ΓΙ' ΑΥΤΟ το κλειδί, με
            // επιβεβαιωμένο email και εγκεκριμένος. Οτιδήποτε λιγότερο και ο
            // παραλήπτης θα δει φόρμα σύνδεσης που δεν μπορεί να περάσει — που
            // ήταν ακριβώς αυτό που συνέβαινε.
            $ready = $owner && ($owner['status'] ?? '') === 'active'
                            && (int)($owner['email_verified'] ?? 1) === 1;
            $base  = rtrim(app_base_url(), '/');
            jsonResponse([
                'success'    => true,
                'url'        => $base,
                'label'      => (string)($row['label'] ?? '') ?: ($u['business_name'] ?: 'λογαριασμός server'),
                'role'       => $u['role'],
                'key_id'     => $keyId,
                'ready'      => $ready,
                'signup_url' => ($ready || $claim === '') ? '' : $base . '/app.php?join=' . $claim,
                // Κατάσταση εγγραφής, ΧΩΡΙΣ email: «ξεκίνησε αλλά δεν
                // επιβεβαιώθηκε» είναι άλλο πράγμα από «δεν ξεκίνησε καν».
                'signup_state' => $owner
                    ? ((int)($owner['email_verified'] ?? 1) === 0 ? 'unverified' : $owner['status'])
                    : 'none',
            ]);
        }
        // Τα κλειδιά πρόσβασης είναι ΜΟΝΟ του διαχειριστή. Ένα κλειδί δένει
        // ολόκληρη εγκατάσταση υπολογιστή με αυτόν τον server — δεν είναι
        // προσωπική ρύθμιση, και δεν πρέπει να το βγάζει μόνος του ο λογιστής.
        case 'access_keys_list': {
            if (!is_master()) jsonError('Απαιτείται διαχειριστής', 403);
            // Χωρίς ρητό χρήστη: ΟΛΑ τα κλειδιά της εγκατάστασης — δες
            // `access_keys_all()` για το γιατί.
            $uid = (int)($_POST['user_id'] ?? 0);
            jsonResponse(['success' => true,
                          'keys' => $uid > 0 ? access_keys_for_user($uid) : access_keys_all()]);
        }
        case 'access_key_create': {
            if (!is_master()) jsonError('Απαιτείται διαχειριστής', 403);
            $u = current_user();
            $uid = (int)($_POST['user_id'] ?? $u['id']);
            $made = access_key_create($uid, (string)($_POST['label'] ?? ''));
            // Η λήξη ορίζεται τη στιγμή της δημιουργίας, αν δόθηκε.
            if (trim((string)($_POST['expires_at'] ?? '')) !== ''
                || trim((string)($_POST['paid_until'] ?? '')) !== '') {
                $st = localdb()->prepare("SELECT id FROM access_keys WHERE key_hash = :h");
                $st->execute([':h' => hash('sha256', $made['secret'])]);
                $newId = (int)$st->fetchColumn();
                if ($newId > 0) access_key_set_dates($newId, (string)($_POST['expires_at'] ?? ''),
                                                             (string)($_POST['paid_until'] ?? ''));
            }
            // Το κλειδί που δίνεται στον χρήστη κουβαλά ΚΑΙ τη διεύθυνση, ώστε η
            // εφαρμογή να μη ρωτά «σε ποιον server;» — αλλιώς το κλειδί δεν
            // μπορεί να επαληθευτεί χωρίς να ξέρεις ήδη πού να ρωτήσεις.
            $host = preg_replace('#^https?://#', '', app_base_url());
            $token = 'etim1_' . rtrim(strtr(base64_encode($host), '+/', '-_'), '=') . '_' . $made['secret'];
            jsonResponse(['success' => true, 'key' => $token,
                          'signup_url' => rtrim(app_base_url(), '/') . '/app.php?join=' . $made['claim'],
                          'note' => 'Φυλάξτε το — δεν εμφανίζεται ξανά.']);
        }
        case 'access_key_revoke': {
            if (!is_master()) jsonError('Απαιτείται διαχειριστής', 403);
            $id = (int)($_POST['key_id'] ?? 0);
            jsonResponse(['success' => access_key_revoke($id, 0)]);
        }
        // Η ανάκληση κρατά τη γραμμή για το ιστορικό· η διαγραφή τη σβήνει.
        // Χρειάζονται και τα δύο: ένα κλειδί που δόθηκε κατά λάθος δεν είναι
        // ιστορικό, είναι θόρυβος που κρύβει τα υπόλοιπα.
        case 'access_key_delete': {
            if (!is_master()) jsonError('Απαιτείται διαχειριστής', 403);
            $id = (int)($_POST['key_id'] ?? 0);
            if ($id <= 0) jsonError('Λείπει το κλειδί');
            jsonResponse(['success' => access_key_delete($id)]);
        }
        // Λήξη και «πληρωμένο ως». Κενό = χωρίς όριο· ημερομηνία στο παρελθόν
        // κόβει τη σύνδεση με μήνυμα που λέει τον λόγο (δες `access_key_state`).
        case 'access_key_dates': {
            if (!is_master()) jsonError('Απαιτείται διαχειριστής', 403);
            $id = (int)($_POST['key_id'] ?? 0);
            if ($id <= 0) jsonError('Λείπει το κλειδί');
            access_key_set_dates($id, (string)($_POST['expires_at'] ?? ''),
                                      (string)($_POST['paid_until'] ?? ''));
            jsonResponse(['success' => true, 'keys' => access_keys_all()]);
        }

        // ---- Προτιμήσεις UI ανά χρήστη (πλάτη/σειρά στηλών, φάκελος λήψεων) ----
        // Η διάταξη των πινάκων είναι προσωπική: ο λογιστής που στένεψε μια
        // στήλη πρέπει να τη βρει έτσι και αύριο, και σε άλλον υπολογιστή.
        case 'ui_prefs_get': {
            $u = current_user();
            if (!$u) jsonError('Απαιτείται σύνδεση', 401);
            jsonResponse(['success' => true, 'prefs' => user_prefs_all((int)$u['id'])]);
        }
        case 'ui_prefs_set': {
            $u = current_user();
            if (!$u) jsonError('Απαιτείται σύνδεση', 401);
            $key = trim((string)($_POST['key'] ?? $_GET['key'] ?? ''));
            if ($key === '' || !preg_match('/^[A-Za-z0-9_.\-]{1,64}$/', $key)) jsonError('Άκυρο κλειδί προτίμησης');
            user_pref_set((int)$u['id'], $key, (string)($_POST['value'] ?? $_GET['value'] ?? ''));
            jsonResponse(['success' => true]);
        }

        // ---- Διαχείριση εταιρειών: διαχειριστής παντού, λογιστής στις δικές του ----
        case 'admin_scope': {
            $u = current_user();
            if (!$u) jsonError('Απαιτείται σύνδεση', 401);
            if (!user_is_staff($u)) jsonError('Μόνο για λογιστή/διαχειριστή', 403);
            $master = is_master();
            $accounts = $master ? accounts_all() : array_map(function ($a) {
                unset($a['subkey']);
                $a['manager_ids'] = account_manager_ids((int)$a['id']);
                return $a;
            }, accounts_for_manager((int)$u['id']));
            $staff = [];
            if ($master) {
                foreach (users_all() as $row) {
                    if (($row['role'] ?? '') !== 'editor') continue;
                    $staff[] = [
                        'id' => (int)$row['id'],
                        'email' => $row['email'],
                        'name' => $row['business_name'] ?? '',
                        'status' => $row['status'] ?? '',
                        'account_ids' => manager_account_ids((int)$row['id']),
                    ];
                }
            }
            jsonResponse([
                'success' => true, 'is_master' => $master,
                'accounts' => $accounts, 'accountants' => $staff,
            ]);
        }
        case 'admin_account_get': {
            $u = current_user();
            if (!$u) jsonError('Απαιτείται σύνδεση', 401);
            if (!user_is_staff($u)) jsonError('Μόνο για λογιστή/διαχειριστή', 403);
            $id = (int)($_POST['account_id'] ?? $_GET['account_id'] ?? 0);
            $a = account_get($id);
            if (!$a) jsonError('Η εταιρεία δεν βρέθηκε', 404);
            if (!is_master() && !in_array((int)$u['id'], account_manager_ids($id), true)) {
                jsonError('Η εταιρεία δεν σας έχει ανατεθεί', 403);
            }
            $owner = user_by_id((int)$a['user_id']);
            // Το subscription key ΔΕΝ επιστρέφεται ποτέ — μόνο αν έχει οριστεί.
            $a['subkey_set'] = ($a['subkey'] ?? '') !== '';
            unset($a['subkey']);
            $a['owner_email'] = $owner['email'] ?? '';
            $a['owner_name']  = $owner['business_name'] ?? '';
            $a['manager_ids'] = account_manager_ids($id);
            jsonResponse(['success' => true, 'account' => $a]);
        }
        case 'admin_account_save': {
            $u = current_user();
            if (!$u) jsonError('Απαιτείται σύνδεση', 401);
            if (!user_is_staff($u)) jsonError('Μόνο για λογιστή/διαχειριστή', 403);
            $id = (int)($_POST['account_id'] ?? 0);
            $a = account_get($id);
            if (!$a) jsonError('Η εταιρεία δεν βρέθηκε', 404);
            if (!is_master() && !in_array((int)$u['id'], account_manager_ids($id), true)) {
                jsonError('Η εταιρεία δεν σας έχει ανατεθεί', 403);
            }
            // Κενό «subkey» = «κράτα το υπάρχον»: η φόρμα δεν το κατεβάζει ποτέ,
            // οπότε μια αποθήκευση ετικέτας δεν πρέπει να σβήνει το κλειδί.
            $subkey = (string)($_POST['subkey'] ?? '');
            if ($subkey === '' || $subkey === '__SET__') $subkey = (string)$a['subkey'];
            account_update($id, [
                'vat'      => (string)($_POST['vat'] ?? $a['vat']),
                'label'    => (string)($_POST['label'] ?? $a['label']),
                'username' => (string)($_POST['username'] ?? $a['username']),
                'subkey'   => $subkey,
            ]);
            if (is_master() && array_key_exists('manager_ids', $_POST)) {
                $ids = array_filter(array_map('intval', explode(',', (string)$_POST['manager_ids'])));
                account_set_managers($id, $ids);
            }
            jsonResponse(['success' => true]);
        }
        // Επωνυμία από ΑΦΜ χωρίς συνεδρία ΑΑΔΕ. Ζητείται από το παράθυρο
        // «Νέα εταιρεία», όπου καμία εταιρεία δεν είναι ακόμη επιλεγμένη.
        case 'vies_name': {
            $u = current_user();
            if (!$u) jsonError('Απαιτείται σύνδεση', 401);
            $vat = preg_replace('/\\D/', '', (string)($_POST['vat'] ?? $_GET['vat'] ?? ''));
            if (strlen($vat) !== 9) jsonError('ΑΦΜ 9 ψηφίων');
            $name = viesName($vat);
            if ($name === '') jsonError('Το VIES δεν έχει επωνυμία για το ΑΦΜ ' . $vat, 404);
            jsonResponse(['success' => true, 'vat' => $vat, 'name' => $name]);
        }
        // Δοκιμή διαπιστευτηρίων πριν την αποθήκευση.
        case 'account_test': {
            $u = current_user();
            if (!$u) jsonError('Απαιτείται σύνδεση', 401);
            if (!user_is_staff($u)) jsonError('Μόνο για λογιστή/διαχειριστή', 403);
            $vat = preg_replace('/\\D/', '', (string)($_POST['vat'] ?? ''));
            if (strlen($vat) !== 9) jsonError('ΑΦΜ 9 ψηφίων');
            $username = trim((string)($_POST['username'] ?? ''));
            $subkey   = trim((string)($_POST['subkey'] ?? ''));
            // Σε ΕΠΕΞΕΡΓΑΣΙΑ εταιρείας το κλειδί μένει κενό όταν δεν αλλάζει:
            // τότε δοκιμάζουμε το αποθηκευμένο, αλλιώς ο έλεγχος θα ήταν
            // άχρηστος ακριβώς εκεί που τον θέλεις («γιατί δεν συνδέεται;»).
            $accountId = (int)($_POST['account_id'] ?? 0);
            if ($subkey === '' && $accountId > 0) {
                $acc = account_get($accountId);
                $mine = $acc && (is_master()
                        || in_array((int)$u['id'], account_manager_ids($accountId), true));
                if ($mine) {
                    $subkey = (string)($acc['subkey'] ?? '');
                    if ($username === '') $username = (string)($acc['username'] ?? '');
                }
            }
            if ($username === '' || $subkey === '') jsonError('Συμπλήρωσε username και subscription key');
            // ΧΩΡΙΣ myDATA: αυτή η εφαρμογή εκδίδει μέσα από το e-timologio.
            jsonResponse(['success' => true] + aadeCredentialTest($vat, $username, $subkey, false));
        }
        case 'staff_add_company': {
            // Ο λογιστής ανοίγει ΜΟΝΟΣ του εταιρεία. Μέχρι τώρα έπρεπε να
            // περάσει από τον διαχειριστή για μια ανάθεση που ούτως ή άλλως
            // θα του έδινε — μια περιττή στάση σε κάθε νέο πελάτη του γραφείου.
            // Ο διαχειριστής τη βλέπει αμέσως: το `accounts_all_full()` δεν
            // φιλτράρει ποτέ.
            $u = current_user();
            if (!$u) jsonError('Απαιτείται σύνδεση', 401);
            if (!user_is_staff($u)) jsonError('Μόνο για λογιστή/διαχειριστή', 403);
            $vat = preg_replace('/\D/', '', (string)($_POST['vat'] ?? ''));
            if (strlen($vat) !== 9) jsonError('ΑΦΜ 9 ψηφίων');
            $username = trim((string)($_POST['username'] ?? ''));
            $subkey   = trim((string)($_POST['subkey'] ?? ''));
            if ($username === '' || $subkey === '') jsonError('Συμπλήρωσε username και subscription key AADE');
            $label = trim((string)($_POST['label'] ?? '')) ?: $vat;
            // Ο κάτοχος είναι ο ίδιος ο λογιστής: η εταιρεία ανήκει στο γραφείο
            // του, όχι σε λογαριασμό επιχείρησης που δεν υπάρχει ακόμη.
            $id = account_add((int)$u['id'], $vat, $label, $username, $subkey);
            // Και ανατίθεται αμέσως σε αυτόν, αλλιώς θα δημιουργούσε εταιρεία
            // που ο ίδιος δεν βλέπει.
            if (($u['role'] ?? '') === 'editor') {
                manager_set_accounts((int)$u['id'],
                    array_merge(manager_account_ids((int)$u['id']), [$id]));
            }
            jsonResponse(['success' => true, 'account_id' => $id]);
        }
        case 'staff_invite_client': {
            // Ο λογιστής καλεί τον ΠΕΛΑΤΗ του σε εταιρεία που ήδη διαχειρίζεται.
            // Μέχρι τώρα κάθε πρόσκληση περνούσε από τον διαχειριστή, ακόμη κι
            // όταν επρόκειτο για δικό του πελάτη σε δική του εταιρεία.
            //
            // ΔΥΟ φύλακες, και οι δύο απαραίτητοι:
            //   1. η εταιρεία πρέπει να του έχει ανατεθεί (αλλιώς θα έδινε
            //      πρόσβαση σε ξένα βιβλία),
            //   2. ο ρόλος είναι ΠΑΝΤΑ `business` — ένας λογιστής δεν φτιάχνει
            //      διαχειριστές ούτε άλλους λογιστές.
            // ΤΟΠΙΚΗ ΕΓΚΑΤΑΣΤΑΣΗ ΧΩΡΙΣ SERVER: η πρόσκληση δεν έχει πού να
            // οδηγήσει. Ο σύνδεσμος δείχνει στο `127.0.0.1` αυτού του
            // υπολογιστή — διεύθυνση που για τον πελάτη είναι ο ΔΙΚΟΣ ΤΟΥ
            // υπολογιστής, όχι ο δικός μας. Στελνόταν κανονικά, ο πελάτης
            // πατούσε, και έπεφτε σε σελίδα που δεν υπάρχει.
            if (link_is_local() && setting_get('link.ready') !== '1') {
                jsonError('Η πρόσκληση πελάτη χρειάζεται σύνδεση με web server: ο σύνδεσμος '
                        . 'πρέπει να δείχνει σε διεύθυνση που φτάνει ο πελάτης, όχι σε αυτόν '
                        . 'τον υπολογιστή. Ρυθμίσεις → «☁️ Σύνδεση με web server».', 409);
            }
            $u = current_user();
            if (!$u) jsonError('Απαιτείται σύνδεση', 401);
            if (!user_is_staff($u)) jsonError('Μόνο για λογιστή/διαχειριστή', 403);
            $id = (int)($_POST['account_id'] ?? 0);
            $a  = account_get($id);
            if (!$a) jsonError('Η εταιρεία δεν βρέθηκε', 404);
            if (!is_master() && !in_array((int)$u['id'], account_manager_ids($id), true)) {
                jsonError('Η εταιρεία δεν σας έχει ανατεθεί', 403);
            }
            $email = strtolower(trim((string)($_POST['email'] ?? '')));
            $name  = trim((string)($_POST['name'] ?? '')) ?: (string)$a['label'];
            $existing = user_by_email($email);
            if ($existing) {
                // Υπάρχων λογαριασμός: δεν στέλνουμε πρόσκληση, τον συνδέουμε.
                // Ποτέ σε λογαριασμό προσωπικού — θα του έπαιρνε τον ρόλο.
                if (user_is_staff($existing)) jsonError('Το email ανήκει σε λογιστή/διαχειριστή', 409);
                account_set_owner($id, (int)$existing['id']);
                jsonResponse(['success' => true, 'linked' => true,
                              'note' => 'Ο λογαριασμός υπήρχε ήδη και συνδέθηκε με την εταιρεία.']);
            }
            $r = auth_invite($email, 'business', $name, (int)$u['id']);
            if (empty($r['success'])) jsonResponse($r);
            account_set_owner($id, (int)$r['id']);
            $r['linked'] = true;
            jsonResponse($r);
        }
        // ---- Αντίγραφα ασφαλείας ΤΟΥ SERVER (μόνο διαχειριστής) ----
        case 'srv_backup_status': case 'srv_backup_run': case 'srv_backup_settings':
        case 'srv_backup_restore': {
            if (!is_master()) jsonError('Απαιτείται διαχειριστής', 403);
            switch ($authAction) {
                case 'srv_backup_status':
                    jsonResponse(['success' => true] + srv_backup_status());
                case 'srv_backup_run': {
                    // Χειροκίνητο αντίγραφο. Αργεί (dump + κρυπτογράφηση +
                    // ανέβασμα), γι' αυτό η οθόνη δείχνει αναμονή.
                    $r = srv_backup_run('manual');
                    jsonResponse(['success' => !empty($r['ok'])] + $r);
                }
                case 'srv_backup_restore': {
                    // Η μόνη ενέργεια της εφαρμογής που ΣΒΗΝΕΙ δουλειά όλων.
                    // Ένα διπλό confirm() στη σελίδα δεν αρκεί: ένα κακόβουλο
                    // ή λανθασμένο αίτημα δεν περνά από κανένα confirm. Το
                    // endpoint ζητά ρητή λέξη, ώστε να μην ΓΙΝΕΤΑΙ κατά λάθος.
                    if ((string)($_POST['confirm'] ?? '') !== 'ΕΠΑΝΑΦΟΡΑ') {
                        jsonError('Λείπει η επιβεβαίωση.', 400);
                    }
                    $src = (string)($_POST['source'] ?? 'local');
                    if (!in_array($src, ['local', 'drive', 'upload'], true)) jsonError('Άγνωστη πηγή.');
                    $blob = '';
                    if ($src === 'upload') {
                        $up = $_FILES['backup'] ?? null;
                        // Το πιο συχνό «δεν δουλεύει» εδώ δεν είναι σφάλμα του
                        // κώδικα αλλά όριο της PHP: ένα αντίγραφο δεκάδων MB
                        // κόβεται σιωπηλά από το `upload_max_filesize` και
                        // φτάνει άδειο. Το λέμε ονομαστικά.
                        if (!$up || ($up['error'] ?? UPLOAD_ERR_NO_FILE) !== UPLOAD_ERR_OK) {
                            $code = (int)($up['error'] ?? UPLOAD_ERR_NO_FILE);
                            $why = in_array($code, [UPLOAD_ERR_INI_SIZE, UPLOAD_ERR_FORM_SIZE], true)
                                ? 'Το αρχείο ξεπερνά το όριο μεταφόρτωσης του server ('
                                  . ini_get('upload_max_filesize') . '). Ανέβασέ το στο Drive, '
                                  . 'ή αύξησε το PHP_UPLOAD_MAX_FILESIZE.'
                                : 'Δεν ανέβηκε αρχείο.';
                            jsonError($why, 400);
                        }
                        $blob = (string)@file_get_contents($up['tmp_name']);
                        @unlink($up['tmp_name']);
                        if ($blob === '') jsonError('Το αρχείο ήρθε άδειο.', 400);
                        $ref = (string)($up['name'] ?? 'upload');
                    } else {
                        $ref = trim((string)($_POST['ref'] ?? ''));
                        if ($ref === '') jsonError('Λείπει το αρχείο.');
                    }
                    $r = srv_backup_restore($src, $ref, $blob);
                    jsonResponse(['success' => !empty($r['ok'])] + $r);
                }
                case 'srv_backup_settings': {
                    $on = !empty($_POST['auto']) && $_POST['auto'] !== '0' ? '1' : '0';
                    $hour = max(0, min(23, (int)($_POST['hour'] ?? 3)));
                    setting_set('srvbackup.auto', $on);
                    setting_set('srvbackup.hour', (string)$hour);
                    jsonResponse(['success' => true, 'auto' => $on === '1', 'hour' => $hour]);
                }
            }
        }
        case 'admin_set_managers': {
            if (!is_master()) jsonError('Απαιτείται διαχειριστής', 403);
            $uid = (int)($_POST['user_id'] ?? 0);
            $target = user_by_id($uid);
            if (!$target) jsonError('Ο χρήστης δεν βρέθηκε', 404);
            $ids = array_filter(array_map('intval', explode(',', (string)($_POST['account_ids'] ?? ''))));
            manager_set_accounts($uid, $ids);
            jsonResponse(['success' => true, 'account_ids' => manager_account_ids($uid)]);
        }

        // ---- Σύνδεση με web server (μόνο σε εγκατάσταση γραφείου) ----
        // Ο server δεν χρειάζεται αυτά τα endpoints: εκεί τα δεδομένα ΕΙΝΑΙ ήδη
        // στον server. Σε εγκατάσταση χωρίς DESKTOP_TOKEN απαντούν 404, ώστε να
        // μην υπάρχει καν επιφάνεια για κατάχρηση.
        case 'link_get': case 'link_connect': case 'link_disconnect':
        case 'link_use_server': case 'link_use_local':
        case 'link_sync': case 'backup_status': case 'backup_run':
        case 'backup_auto': case 'local_tick': {
            if (!link_is_local()) jsonError('Διαθέσιμο μόνο στην εφαρμογή υπολογιστή', 404);
            // Ο διακόπτης `?auth=` τρέχει ΠΡΙΝ την πύλη σύνδεσης (εκεί ζουν και
            // τα login/signup), οπότε η σύνδεση ελέγχεται εδώ ρητά.
            $me = current_user();
            if (!$me) jsonError('Απαιτείται σύνδεση', 401);
            switch ($authAction) {
                case 'link_get': {
                    // ⚠️ ΞΑΝΑΡΩΤΑΜΕ ΤΟΝ SERVER όσο λείπει ο λογαριασμός. Η
                    // σφραγίδα γράφεται στην καταχώρηση του κλειδιού, αλλά η
                    // εγγραφή γίνεται ΜΕΤΑ, σε browser, σε άλλη στιγμή: χωρίς
                    // επανέλεγχο η οθόνη θα έλεγε «κάνε εγγραφή» για πάντα,
                    // ακόμη κι όταν η εγγραφή είχε ολοκληρωθεί προ ώρας.
                    // Μία κλήση το λεπτό, και μόνο σε αυτή την κατάσταση.
                    $storedKey = setting_get('link.key');
                    if ($storedKey !== '' && setting_get('link.ready') !== '1'
                        && time() - (int)setting_get('link.ready_at', '0') > 60) {
                        setting_set('link.ready_at', (string)time());
                        [$rb, $rs] = link_decode_key($storedKey);
                        if ($rb !== '' && $rs !== '') {
                            $probe = link_call($rb, ['auth' => 'access_provision'], ['key' => $rs], 12);
                            if ($probe['ok']) {
                                setting_set('link.ready', !empty($probe['data']['ready']) ? '1' : '0');
                                setting_set('link.signup_url', (string)($probe['data']['signup_url'] ?? ''));
                                setting_set('link.blocked', '');
                                setting_set('link.blocked_msg', '');
                            } elseif (($probe['data']['key_state'] ?? '') !== '') {
                                // Το κλειδί ανακλήθηκε/έληξε ΑΦΟΥ είχε δεθεί. Χωρίς αυτό,
                                // η εφαρμογή απλώς σταματούσε να συγχρονίζει και ο χρήστης
                                // δεν είχε κανέναν τρόπο να μάθει γιατί.
                                setting_set('link.blocked', (string)$probe['data']['key_state']);
                                setting_set('link.blocked_msg', (string)$probe['error']);
                                setting_set('link.ready', '0');
                            }
                        }
                    }
                    $conf = link_service_conf();
                    $url  = (string)($conf['server_url'] ?? '');
                    $items = [];
                    foreach (auth_visible_accounts($me) as $a) {
                        $items[] = ['vat' => (string)$a['vat'], 'label' => (string)$a['label']];
                    }
                    // ΤΡΕΙΣ καταστάσεις, όχι δύο. Το «έχω κλειδί» δεν σημαίνει
                    // «δουλεύω πάνω στον server»: ανάμεσά τους στέκεται μια ρητή
                    // απόφαση του χρήστη, γιατί η δεύτερη αλλάζει το πού ζουν τα
                    // δεδομένα που βλέπει και με ποια στοιχεία μπαίνει.
                    $thin = ($conf['mode'] ?? 'offline') === 'thin' && $url !== '';
                    jsonResponse([
                        'success'   => true,
                        'connected' => $thin,
                        'thin'      => $thin,
                        'has_key'   => setting_get('link.key') !== '',
                        'url'       => $url,
                        'web_link'  => $url !== '' ? rtrim($url, '/') . '/app.php' : '',
                        'label'     => setting_get('link.label'),
                        'since'     => setting_get('link.since'),
                        'last_sync' => setting_get('link.last_sync'),
                        'can_sync'  => setting_get('link.key') !== '',
                        // Υπάρχει λογαριασμός σε αυτόν τον server για το κλειδί;
                        // Χωρίς αυτό, το «Χρήση δεδομένων server» φαινόταν
                        // διαθέσιμο και οδηγούσε σε φόρμα σύνδεσης χωρίς κωδικό.
                        'ready'      => setting_get('link.ready') === '1',
                        'signup_url' => setting_get('link.signup_url'),
                        'blocked'     => setting_get('link.blocked'),
                        'blocked_msg' => setting_get('link.blocked_msg'),
                        'items'     => $items,
                    ]);
                }
                case 'link_connect': {
                    $key = trim((string)($_POST['key'] ?? ''));
                    if ($key === '') jsonError('Επικόλλησε το κλειδί πρόσβασης');
                    // Το κλειδί κουβαλά τη διεύθυνση (etim1_<base64 host>_<μυστικό>),
                    // γι' αυτό δεν ζητάμε URL: ο λογιστής δεν χρειάζεται να ξέρει
                    // πού ζει ο server, μόνο να επικολλήσει ό,τι του έδωσαν.
                    [$base, $secret] = link_decode_key($key);
                    if ($base === '') jsonError('Το κλειδί δεν έχει τη σωστή μορφή');

                    $r = link_call($base, ['auth' => 'access_provision'], ['key' => $secret]);
                    if (!$r['ok']) {
                        // Το «λάθος κλειδί» δεν είναι σφάλμα δικτύου και δεν
                        // πρέπει να διαβάζεται σαν τέτοιο: ο server απάντησε
                        // κανονικά, απλώς δεν αναγνώρισε ό,τι επικολλήθηκε.
                        // Χωρίς τον διαχωρισμό, ο χρήστης ξαναδοκίμαζε το ίδιο
                        // κλειδί περιμένοντας να «στρώσει το δίκτυο».
                        // Ο server ξέρει ΓΙΑΤΙ (ανακληθέν / ληγμένο / απλήρωτο) και
                        // το λέει με το όνομά του· εδώ απλώς το προωθούμε.
                        $state = (string)($r['data']['key_state'] ?? '');
                        if ($state !== '') {
                            setting_set('link.blocked', $state);
                            setting_set('link.blocked_msg', (string)$r['error']);
                            jsonResponse(['success' => false, 'key_state' => $state,
                                          'error' => (string)$r['error']], 403);
                        }
                        if ((int)($r['http'] ?? 0) === 403) {
                            jsonError('Το κλειδί δεν αναγνωρίστηκε από τον server: έχει ανακληθεί, '
                                    . 'ή αντιγράφηκε λειψό. Ζήτα καινούριο από τον διαχειριστή — '
                                    . 'τα κλειδιά αρχίζουν με etim1_ και δεν έχουν κενά.', 400);
                        }
                        jsonError('Η σύνδεση απέτυχε: ' . $r['error']);
                    }
                    $d   = $r['data'];
                    $url = rtrim((string)($d['url'] ?? $base), '/');

                    // ⚠️ ΔΕΝ γράφουμε εδώ `mode: thin`. Το κάναμε, και ήταν
                    // παγίδα: στο επόμενο άνοιγμα η εφαρμογή μιλούσε στον server,
                    // ο οποίος ΔΕΝ ήξερε τον τοπικό λογαριασμό — ο λογιστής
                    // έβλεπε φόρμα σύνδεσης, τα τοπικά του στοιχεία δεν
                    // δούλευαν εκεί (σωστά: είναι άλλη βάση), και τα δεδομένα
                    // του έμεναν άθικτα στον δίσκο αλλά απρόσιτα.
                    //
                    // Το κλειδί μόνο του δεν φτιάχνει λογαριασμό: τον φτιάχνει ο
                    // διαχειριστής του server (εγγραφή, επιβεβαίωση email,
                    // ρόλος λογιστή) και ΜΕΤΑ βγάζει κλειδί γι' αυτόν. Εδώ
                    // λοιπόν καταχωρούμε το κλειδί, ανεβάζουμε τα δεδομένα, και
                    // η μετάβαση σε λειτουργία server μένει ξεχωριστή απόφαση.
                    setting_set('link.blocked', '');
                    setting_set('link.blocked_msg', '');
                    setting_set('link.key', $key);
                    // Ταυτότητα του κλειδιού είναι η ΠΕΡΙΓΡΑΦΗ του, όχι το email
                    // εκείνου που το εξέδωσε — δες `access_provision`.
                    setting_set('link.label', (string)($d['label'] ?? ''));
                    setting_set('link.since', date('Y-m-d H:i'));
                    setting_set('link.ready', !empty($d['ready']) ? '1' : '0');
                    setting_set('link.signup_url', (string)($d['signup_url'] ?? ''));
                    // Πρώτος συγχρονισμός αμέσως: αλλιώς ο server μένει άδειος
                    // και η «σύνδεση» δεν έχει δείξει τίποτα.
                    $sync = link_sync_all($me);
                    // Τα σφάλματα του ανεβάσματος ΤΑΞΙΔΕΥΟΥΝ. Έμεναν μέσα στο
                    // `link_sync_all` και η οθόνη έγραφε μόνο «Ανέβηκαν 0
                    // εταιρείες» — η πιο άχρηστη μορφή αποτυχίας: ξέρεις ότι
                    // κάτι πήγε στραβά και τίποτα για το τι.
                    jsonResponse(['success' => true, 'url' => $url,
                                  'label' => (string)($d['label'] ?? ''),
                                  'role'  => (string)($d['role'] ?? ''),
                                  'ready'        => !empty($d['ready']),
                                  'signup_url'   => (string)($d['signup_url'] ?? ''),
                                  'signup_state' => (string)($d['signup_state'] ?? ''),
                                  'synced'   => $sync,
                                  'errors'   => (array)($sync['errors'] ?? []),
                                  'web_link' => $url . '/app.php']);
                }
                case 'link_sync': {
                    // Αποθηκευμένο είναι ΟΛΟΚΛΗΡΟ το κλειδί (κουβαλά και τη
                    // διεύθυνση)· ο server όμως αναγνωρίζει μόνο το μυστικό του
                    // κομμάτι — το hash που κρατά είναι εκείνου.
                    [$keyBase, $key] = link_decode_key(setting_get('link.key'));
                    $url = link_url() ?: $keyBase;
                    if ($key === '' || $url === '') {
                        jsonError('Δεν υπάρχει αποθηκευμένο κλειδί. Ξανασύνδεσε τον server από εδώ, ώστε να μπορεί να συγχρονίζει.');
                    }
                    $only = preg_replace('/\D/', '', (string)($_POST['vat'] ?? ''));
                    $done = [];
                    foreach (auth_visible_accounts($me) as $a) {
                        $vat = (string)$a['vat'];
                        if ($only !== '' && $only !== $vat) continue;
                        $full = account_by_vat($vat) ?: [];
                        $payload = [
                            'vat'           => $vat,
                            'label'         => (string)($full['label'] ?? ''),
                            'username'      => (string)($full['username'] ?? ''),
                            'subkey'        => (string)($full['subkey'] ?? ''),
                            'payments'      => sync_payments($vat),
                            'customer_meta' => sync_customer_meta($vat),
                            'issued_marks'  => issued_marks_all($vat),
                        ];
                        $r = link_call($url, ['api' => 'sync'],
                                       ['payload' => json_encode($payload, JSON_UNESCAPED_UNICODE)],
                                       120, $key);
                        if (!$r['ok']) {
                            // Ανακληθέν/ληγμένο κλειδί: ίδιο σφάλμα για κάθε εταιρεία.
                            // Το κρατάμε ώστε η κάρτα να το δείξει αμέσως, χωρίς να
                            // περιμένει τον περιοδικό επανέλεγχο.
                            $ks = (string)($r['data']['key_state'] ?? '');
                            if ($ks !== '') {
                                setting_set('link.blocked', $ks);
                                setting_set('link.blocked_msg', (string)$r['error']);
                                setting_set('link.ready', '0');
                            }
                            $done[] = ['vat' => $vat, 'ok' => false, 'error' => $r['error']];
                            continue;
                        }
                        // Η άλλη κατεύθυνση: ό,τι είχε ο server και δεν έχουμε.
                        $back = sync_apply($vat, (array)($r['data']['payments'] ?? []),
                                                 (array)($r['data']['customer_meta'] ?? []));
                        issued_marks_add($vat, (array)($r['data']['issued_marks'] ?? []));
                        $sent = (array)($r['data']['applied'] ?? []);
                        $done[] = [
                            'vat'   => $vat,
                            'ok'    => true,
                            'sent'  => ['payments' => (int)($sent['payments_added'] ?? 0),
                                        'meta'     => (int)($sent['customer_meta_updated'] ?? 0)],
                            'recv'  => ['payments' => (int)$back['payments_added'],
                                        'meta'     => (int)$back['customer_meta_updated']],
                        ];
                    }
                    setting_set('link.last_sync', date('Y-m-d H:i'));
                    jsonResponse(['success' => true, 'companies' => $done,
                                  'at' => setting_get('link.last_sync')]);
                }
                case 'backup_status': {
                    $dir = link_backup_dir();
                    $files = link_backup_files();
                    $last  = $files ? $files[0] : null;
                    jsonResponse([
                        'success' => true,
                        'folder'  => $dir,
                        'count'   => count($files),
                        'auto'       => setting_get('link.backup.auto', '1') === '1',
                        'auto_last'  => setting_get('link.backup.last_auto'),
                        'auto_error' => setting_get('link.backup.last_error'),
                        'last'    => $last ? ['name' => basename($last),
                                              'size' => filesize($last),
                                              'at'   => date('Y-m-d H:i', (int)filemtime($last))] : null,
                    ]);
                }
                case 'backup_auto': {
                    setting_set('link.backup.auto', !empty($_POST['on']) ? '1' : '0');
                    jsonResponse(['success' => true, 'auto' => setting_get('link.backup.auto', '1') === '1']);
                }
                // Ο παλμός της τοπικής εγκατάστασης. Δεν υπάρχει cron εδώ: η
                // εφαρμογή υπολογιστή δεν στήνει εργασία των Windows, και ο
                // `scheduler.php` τρέχει μόνο στον server. Ό,τι πρέπει να γίνει
                // «κάθε τόσο» τοπικά, γίνεται όσο η εφαρμογή είναι ανοιχτή.
                case 'local_tick': {
                    jsonResponse(['success' => true, 'backup' => link_backup_tick()]);
                }
                case 'backup_run': {
                    $r = link_backup_run();
                    if (!$r['ok']) jsonError('Το αντίγραφο απέτυχε: ' . $r['error']);
                    jsonResponse(['success' => true] + $r);
                }
                case 'link_use_server': {
                    // Η ρητή μετάβαση: από εδώ και πέρα η εφαρμογή μιλά στον
                    // server. Απαιτεί καταχωρημένο κλειδί — χωρίς αυτό θα
                    // έγραφε «thin» χωρίς διεύθυνση και η εφαρμογή δεν θα
                    // άνοιγε ΚΑΘΟΛΟΥ στο επόμενο ξεκίνημα.
                    [$base, $secret] = link_decode_key(setting_get('link.key'));
                    if ($base === '' || $secret === '') {
                        jsonError('Καταχώρησε πρώτα κλειδί πρόσβασης');
                    }
                    // Και ελέγχουμε ΤΩΡΑ ότι ο server απαντά: μια μετάβαση σε
                    // server που δεν σηκώνεται αφήνει τον χρήστη με λευκή οθόνη.
                    $r = link_call($base, ['auth' => 'access_provision'], ['key' => $secret]);
                    if (!$r['ok']) jsonError('Ο server δεν απαντά: ' . $r['error']);
                    $url = rtrim((string)($r['data']['url'] ?? $base), '/');
                    setting_set('link.ready', !empty($r['data']['ready']) ? '1' : '0');
                    setting_set('link.signup_url', (string)($r['data']['signup_url'] ?? ''));
                    // Η μετάβαση σε λογαριασμό που δεν υπάρχει ακόμη είναι
                    // λευκή οθόνη με άλλο όνομα: ο χρήστης βλέπει φόρμα
                    // σύνδεσης που δεν μπορεί να περάσει, και τα τοπικά του
                    // στοιχεία ΔΕΝ ισχύουν εκεί — είναι άλλη βάση.
                    if (empty($r['data']['ready'])) {
                        $link = (string)($r['data']['signup_url'] ?? '');
                        jsonError('Δεν υπάρχει ακόμη λογαριασμός σε αυτόν τον server για το κλειδί σου. '
                                . 'Κάνε πρώτα εγγραφή' . ($link !== '' ? ' εδώ: ' . $link : ' στη σελίδα του server')
                                . ' και επιβεβαίωσε το email σου. Μέχρι τότε η εφαρμογή δουλεύει '
                                . 'κανονικά στα τοπικά δεδομένα και συνεχίζει να τα ανεβάζει.', 409);
                    }
                    if (!link_service_write(['mode' => 'thin', 'server_url' => $url])) {
                        jsonError('Δεν μπόρεσα να γράψω το service.json δίπλα στα δεδομένα');
                    }
                    jsonResponse(['success' => true, 'url' => $url]);
                }
                case 'link_use_local': {
                    // Επιστροφή στα τοπικά δεδομένα ΧΩΡΙΣ να χαθεί το κλειδί:
                    // ο λογιστής γυρίζει μπρος-πίσω, δεν ξαναρχίζει από την αρχή.
                    if (!link_service_write(['mode' => 'offline'])) {
                        jsonError('Δεν μπόρεσα να γράψω το service.json δίπλα στα δεδομένα');
                    }
                    jsonResponse(['success' => true]);
                }
                case 'link_disconnect': {
                    if (!link_service_write(['mode' => 'offline'])) {
                        jsonError('Δεν μπόρεσα να γράψω το service.json δίπλα στα δεδομένα');
                    }
                    setting_set('link.key', '');
                    setting_set('link.label', '');
                    setting_set('link.since', '');
                    setting_set('link.ready', '');
                    setting_set('link.signup_url', '');
                    setting_set('link.ready_at', '');
                    setting_set('link.blocked', '');
                    setting_set('link.blocked_msg', '');
                    jsonResponse(['success' => true]);
                }
            }
        }

        // ---- Master-admin only ----
        case 'admin_users': case 'admin_approve': case 'admin_set_status':
        case 'admin_reset_pw': case 'admin_add_account': case 'admin_update_account':
        case 'admin_delete_account': case 'admin_user_accounts': case 'admin_create_user':
        case 'admin_accounts': case 'admin_invite': case 'admin_set_role':
        case 'admin_delete_user': case 'mail_settings_get': case 'mail_settings_set':
        case 'mail_test': {
            if (!is_master()) jsonError('Απαιτείται διαχειριστής', 403);
            switch ($authAction) {
                case 'admin_users': {
                    // Κάθε γραμμή κουβαλά και τι της έχει ανατεθεί: χωρίς αυτό η
                    // λίστα δείχνει «Λογιστής» χωρίς να λέει ΠΟΙΩΝ.
                    $rows = array_map(function ($row) {
                        $row['account_ids'] = ($row['role'] ?? '') === 'editor'
                            ? manager_account_ids((int)$row['id'])
                            : array_map(fn($a) => (int)$a['id'], accounts_for_user((int)$row['id']));
                        return $row;
                    }, users_all());
                    jsonResponse(['success' => true, 'users' => $rows]);
                }
                case 'admin_accounts':
                    jsonResponse(['success' => true, 'accounts' => accounts_all()]);
                case 'admin_create_user': {
                    $r = auth_signup(trim($_POST['email'] ?? ''), (string)($_POST['password'] ?? ''), trim($_POST['business_name'] ?? ''));
                    if ($r['success']) user_update((int)$r['id'], ['status' => 'active']);   // admin-created = active
                    jsonResponse($r);
                }
                case 'admin_invite': {
                    $me = current_user();
                    jsonResponse(auth_invite(
                        trim($_POST['email'] ?? ''),
                        trim($_POST['role'] ?? 'editor'),
                        trim($_POST['name'] ?? $_POST['business_name'] ?? ''),
                        (int)($me['id'] ?? 0)
                    ));
                }
                case 'admin_set_role': {
                    $uid = (int)($_POST['user_id'] ?? 0);
                    $role = in_array($_POST['role'] ?? '', ['master','editor','business'], true) ? $_POST['role'] : 'business';
                    $me = current_user();
                    if ($uid === (int)($me['id'] ?? 0)) jsonError('Δεν μπορείτε να αλλάξετε τον δικό σας ρόλο');
                    user_update($uid, ['role' => $role]);
                    jsonResponse(['success' => true]);
                }
                case 'admin_approve': {
                    $uid = (int)($_POST['user_id'] ?? 0);
                    user_update($uid, ['status' => 'active']);
                    $tu = user_by_id($uid);
                    if ($tu) auth_email_account_approved($tu['email'], $tu['business_name']);
                    jsonResponse(['success' => true]);
                }
                case 'admin_set_status': {
                    $uid = (int)($_POST['user_id'] ?? 0);
                    $newSt = in_array($_POST['status'] ?? '', ['active','pending','disabled'], true) ? $_POST['status'] : 'pending';
                    $prev = user_by_id($uid);
                    user_update($uid, ['status' => $newSt]);
                    if ($newSt === 'active' && $prev && $prev['status'] !== 'active') auth_email_account_approved($prev['email'], $prev['business_name']);
                    jsonResponse(['success' => true]);
                }
                case 'admin_reset_pw': {
                    $uid = (int)($_POST['user_id'] ?? 0);
                    $token = bin2hex(random_bytes(24));
                    user_update($uid, ['reset_token' => $token, 'reset_expires' => time() + 86400]);
                    jsonResponse(['success' => true, 'token' => $token, 'reset_link' => auth_reset_link($token)]);
                }
                case 'admin_user_accounts':
                    jsonResponse(['success' => true, 'accounts' => array_map(fn($a) => ['id'=>$a['id'],'vat'=>$a['vat'],'label'=>$a['label'],'username'=>$a['username']], accounts_for_user((int)($_GET['user_id'] ?? $_POST['user_id'] ?? 0)))]);
                case 'admin_add_account':
                    account_add((int)($_POST['user_id'] ?? 0), trim($_POST['vat'] ?? ''), trim($_POST['label'] ?? ''), trim($_POST['username'] ?? ''), trim($_POST['subkey'] ?? ''));
                    jsonResponse(['success' => true]);
                case 'admin_update_account':
                    account_update((int)($_POST['account_id'] ?? 0), ['vat'=>trim($_POST['vat'] ?? ''),'label'=>trim($_POST['label'] ?? ''),'username'=>trim($_POST['username'] ?? ''),'subkey'=>trim($_POST['subkey'] ?? '')]);
                    jsonResponse(['success' => true]);
                case 'mail_settings_get': {
                    // Τα μυστικά ΔΕΝ επιστρέφονται: μόνο αν έχουν οριστεί.
                    $keys = ['MAIL_PROVIDER','RESEND_API_KEY','RESEND_EMAIL_SENDER',
                             'SMTP_FROM','SMTP_HOST','SMTP_PORT','SMTP_SECURE','SMTP_USER','SMTP_PASS',
                             'NOTIFY_ADMIN_EMAIL'];
                    $out = [];
                    foreach ($keys as $k) {
                        $value = mail_conf($k);
                        $secret = in_array($k, ['RESEND_API_KEY','SMTP_PASS'], true);
                        $out[$k] = $secret ? ($value !== '' ? '__SET__' : '') : $value;
                    }
                    jsonResponse(['success' => true, 'settings' => $out,
                                  'provider' => mail_provider(), 'enabled' => mail_enabled()]);
                }
                case 'mail_settings_set': {
                    foreach (['MAIL_PROVIDER','RESEND_API_KEY','RESEND_EMAIL_SENDER',
                              'SMTP_FROM','SMTP_HOST','SMTP_PORT','SMTP_SECURE','SMTP_USER','SMTP_PASS',
                              'NOTIFY_ADMIN_EMAIL'] as $k) {
                        if (!array_key_exists($k, $_POST)) continue;
                        $value = (string)$_POST[$k];
                        // «__SET__» σημαίνει «μην αγγίξεις το αποθηκευμένο μυστικό».
                        if ($value === '__SET__') continue;
                        setting_set('mail.' . $k, $value);
                    }
                    jsonResponse(['success' => true]);
                }
                case 'mail_test': {
                    // Χωρίς δοκιμαστική αποστολή, το «Αποθηκεύτηκε» δεν σημαίνει
                    // τίποτα: το πρώτο πραγματικό email είναι μια πρόσκληση που
                    // δεν φτάνει ποτέ, και κανείς δεν το μαθαίνει.
                    $me = current_user();
                    $to = trim((string)($_POST['to'] ?? '')) ?: (string)($me['email'] ?? '');
                    if ($to === '') jsonError('Δώσε παραλήπτη για τη δοκιμή');
                    if (!mail_enabled()) jsonError('Δεν έχει ρυθμιστεί πάροχος email');
                    $ok = send_mail($to, 'Δοκιμαστικό μήνυμα — e-Τιμολόγιο Pro',
                        mail_template('Ο πάροχος email δουλεύει',
                            '<p>Αν διαβάζεις αυτό το μήνυμα, οι ρυθμίσεις αποστολής είναι σωστές.</p>'));
                    // ΤΟ ΗΜΕΡΟΛΟΓΙΟ ΚΡΑΤΑ ΚΑΙ ΤΙΣ ΑΠΟΤΥΧΙΕΣ. Το «δες το αρχείο
                    // καταγραφής του server» ζητούσε από τον χρήστη κάτι που δεν
                    // έχει: πρόσβαση στον δίσκο του server. Το ίδιο συμβάν
                    // γράφεται πλέον εκεί που το βλέπει — και μένει, ώστε να
                    // φαίνεται αργότερα ότι ο πάροχος έσπασε ΤΟΤΕ.
                    audit_log_add((int)($me['id'] ?? 0), '', $ok ? 'mail_test_sent' : 'mail_test_failed',
                                  ['to' => $to, 'provider' => mail_provider()]);
                    jsonResponse(['success' => $ok, 'provider' => mail_provider(),
                                  'error' => $ok ? '' : 'Η αποστολή απέτυχε. Καταγράφηκε στο ημερολόγιο '
                                                      . 'ενεργειών (Διαχείριση → 📜 Ημερολόγιο ενεργειών) '
                                                      . 'μαζί με τον παραλήπτη και τον πάροχο.']);
                }
                case 'admin_delete_account':
                    jsonResponse(['success' => account_delete((int)($_POST['account_id'] ?? 0))]);
                case 'admin_delete_user': {
                    // Οριστική διαγραφή. Δύο φύλακες, γιατί και τα δύο λάθη
                    // κλειδώνουν έξω από την εφαρμογή χωρίς επιστροφή:
                    // (α) να σβήσεις τον εαυτό σου, (β) να σβήσεις τον
                    // τελευταίο διαχειριστή.
                    $uid = (int)($_POST['user_id'] ?? 0);
                    $me  = current_user();
                    if ($uid <= 0) jsonError('Λείπει ο χρήστης');
                    if ($uid === (int)($me['id'] ?? 0)) jsonError('Δεν μπορείτε να διαγράψετε τον εαυτό σας');
                    $target = user_by_id($uid);
                    if (!$target) jsonError('Ο χρήστης δεν βρέθηκε', 404);
                    if (($target['role'] ?? '') === 'master' && users_count_master() <= 1) {
                        jsonError('Δεν μπορείτε να διαγράψετε τον τελευταίο διαχειριστή');
                    }
                    $accounts = count(accounts_for_user($uid));
                    jsonResponse([
                        'success' => user_delete($uid),
                        'deleted_accounts' => $accounts,
                    ]);
                }
            }
        }
        default:
            jsonError('Άγνωστη ενέργεια auth: ' . $authAction);
    }
}

// ---- SERVICE (SCHEDULER) AUTH — loopback only (TODO 90) --------------------
// The background runner (scheduler.php) replays queued issues over loopback HTTP.
// It presents SCHED_TOKEN + the owning user id; we establish that user's session
// and resolve the requested AADE account, then fall through to the normal issue
// dispatch below. Strictly limited to loopback callers.
$schedTok = (string)($_POST['sched_token'] ?? $_GET['sched_token'] ?? '');
// Κατέβασμα τοπικού αντιγράφου του server. Ο έλεγχος είναι ΔΙΠΛΟΣ: διαχειριστής
// ΚΑΙ όνομα αρχείου που δεν βγαίνει από τον φάκελο — ένα `../../config.php` σε
// παράμετρο διαδρομής είναι η κλασική διαρροή.
$srvBackupFile = trim((string)($_GET['srv_backup_file'] ?? ''));
if ($srvBackupFile !== '') {
    if (!is_master()) { http_response_code(403); exit('forbidden'); }
    $name = basename($srvBackupFile);
    $path = srv_backup_dir() . '/' . $name;
    if (!preg_match('/^server-[\w.\-]+\.zip(\.enc)?$/', $name) || !is_file($path)) {
        http_response_code(404); exit('not found');
    }
    header('Content-Type: application/octet-stream');
    header('Content-Disposition: attachment; filename="' . $name . '"');
    header('Content-Length: ' . filesize($path));
    readfile($path);
    exit;
}

if ($schedTok !== '' && defined('SCHED_TOKEN') && SCHED_TOKEN !== '' && hash_equals((string)SCHED_TOKEN, $schedTok)) {
    // req_is_loopback(): loopback IP ΚΑΙ καμία κεφαλίδα proxy — ο runner τρέχει
    // μέσα στον container και χτυπά το 127.0.0.1:8090 απευθείας, ποτέ μέσω
    // cloudflared/Coolify.
    $isLoopback = req_is_loopback();
    $sUid       = (int)($_POST['sched_uid'] ?? $_GET['sched_uid'] ?? 0);
    if ($isLoopback && $sUid > 0) {
        $su = user_by_id($sUid);
        if ($su && $su['status'] !== 'disabled') {
            $_SESSION['uid'] = $sUid;
            $GLOBALS['__issueSource'] = 'scheduled';
            if (!defined('COMPANY_VAT')) auth_resolve_account();   // resolves ?account=
        }
    }
}

// ---- LOGIN GATE: everything past here needs an authenticated user ----------
// --- Κλειδί που ΥΠΑΡΧΕΙ αλλά δεν ισχύει ------------------------------------
// ⚠️ ΠΡΙΝ τη γενική πύλη σύνδεσης, επίτηδες. Ένα ανακληθέν ή ληγμένο κλειδί δεν
// ανοίγει συνεδρία, οπότε η πύλη απαντούσε «Απαιτείται σύνδεση»: σωστό γράμμα,
// λάθος νόημα — κλειδί υπήρχε, απλώς δεν ισχύει πια. Η άλλη πλευρά έβλεπε τη
// σύνδεση να σταματά χωρίς να μάθει ποτέ γιατί.
//
// Ο λόγος δίνεται ΜΟΝΟ σε όποιον κρατά ήδη το μυστικό — άγνωστο κλειδί
// εξακολουθεί να παίρνει σκέτο 401, ώστε να μη μαθαίνει κανείς ποια υπάρχουν.
if (trim((string)($_GET['api'] ?? $_POST['api'] ?? '')) !== '' && !current_user()) {
    $__hdr = (string)($_SERVER['HTTP_AUTHORIZATION'] ?? $_SERVER['REDIRECT_HTTP_AUTHORIZATION'] ?? '');
    $__pk  = stripos($__hdr, 'bearer ') === 0 ? trim(substr($__hdr, 7)) : '';
    if ($__pk === '') $__pk = trim((string)($_POST['access_key'] ?? $_GET['access_key'] ?? ''));
    $__ks = access_key_state($__pk);
    if (in_array($__ks['state'], ['revoked', 'expired', 'unpaid'], true)) {
        jsonResponse(['success' => false, 'key_state' => $__ks['state'], 'error' => [
            'revoked' => 'Το κλειδί ανακλήθηκε από τον διαχειριστή του server.',
            'expired' => 'Το κλειδί έληξε στις '
                       . date('d/m/Y', strtotime((string)$__ks['row']['expires_at'])) . '.',
            'unpaid'  => 'Η συνδρομή/δωρεά για αυτό το κλειδί κάλυπτε ως τις '
                       . date('d/m/Y', strtotime((string)$__ks['row']['paid_until'])) . '.',
        ][$__ks['state']]], 403);
    }
}

$__user = current_user();
if (!$__user) jsonError('Απαιτείται σύνδεση', 401);

// ===========================================================================
// LOCAL ENDPOINTS THAT NEED ONLY A LOGIN (no AADE session): issuance
// notifications + scheduled-jobs management. These run BEFORE the AADE gate so
// a master admin WITHOUT a linked AADE account can still use them.
// Scope: master admins see every account ('' scope); a business sees its own.
// ===========================================================================
$__isStaff    = user_is_staff($__user);      // master|editor → διαχείριση μελών/εταιρειών
// Το εύρος των τοπικών δεδομένων: '' = τα πάντα (μόνο διαχειριστής), αλλιώς η
// λίστα των ΑΦΜ που δικαιούται ο χρήστης. Ένας λογιστής ΔΕΝ βλέπει πια τις
// ειδοποιήσεις και τον προγραμματισμό εταιρειών που δεν του ανήκουν.
$__acctScope  = auth_data_scope($__user);
if (is_array($__acctScope) && !$__acctScope) $__acctScope = ['__none__'];

// ===========================================================================
// ?api=sync — Η ΠΛΕΥΡΑ ΤΟΥ SERVER ΣΤΟΝ ΑΜΦΙΔΡΟΜΟ ΣΥΓΧΡΟΝΙΣΜΟ
// ---------------------------------------------------------------------------
// Ταυτοποίηση με **κλειδί πρόσβασης** (Authorization: Bearer …) — δεν υπάρχει
// browser από την άλλη μεριά. Δέχεται ό,τι έχει το γραφείο, γράφει ό,τι λείπει,
// και απαντά με ό,τι έχει ο ίδιος: η άλλη πλευρά κάνει το ίδιο με την απάντηση,
// οπότε οι δύο βάσεις καταλήγουν ίδιες χωρίς καμία να είναι «η σωστή».
// ===========================================================================
// --- Λήψη του τελευταίου αντιγράφου ασφαλείας (μόνο τοπικά) -----------------
// Δεν υπάρχει Explorer μέσα στο παράθυρο της εφαρμογής: το «άνοιγμα φακέλου»
// αντικαθίσταται από κατέβασμα του αρχείου, που δουλεύει και σε browser.
if (!empty($_GET['backup_file'] ?? $_POST['backup_file'] ?? '')) {
    if (!link_is_local()) jsonError('Διαθέσιμο μόνο στην εφαρμογή υπολογιστή', 404);
    $files = link_backup_files();
    if (!$files) jsonError('Δεν υπάρχει αντίγραφο ακόμη');
    $path = $files[0];
    header('Content-Type: application/zip');
    header('Content-Length: ' . filesize($path));
    header('Content-Disposition: attachment; filename="' . basename($path) . '"');
    readfile($path);
    exit;
}

$apiAction = trim((string)($_GET['api'] ?? $_POST['api'] ?? ''));
if ($apiAction !== '') {
    if (!auth_by_access_key()) jsonError('Χρειάζεται κλειδί πρόσβασης (Authorization: Bearer …)', 401);
    // Τα ΜΑΡΚ που εξέδωσε η άλλη πλευρά — δες `issued_marks_add()`.
    if ($apiAction === 'issued') {
        $vat = preg_replace('/\D/', '', (string)($_POST['vat'] ?? $_GET['vat'] ?? ''));
        if ($vat === '') jsonError('Λείπει το ΑΦΜ');
        if (!auth_may_access_vat($__user, $vat)) jsonError('Χωρίς πρόσβαση σε αυτή την εταιρεία', 403);
        $marks = array_filter(array_map('trim', explode(',', (string)($_POST['marks'] ?? $_GET['marks'] ?? ''))));
        $added = issued_marks_add($vat, $marks);
        jsonResponse(['success' => true, 'added' => $added,
                      'issued_marks' => issued_marks_all($vat)]);
    }
    if ($apiAction !== 'sync') jsonError('Άγνωστη ενέργεια API: ' . $apiAction, 400);

    $payload = json_decode((string)($_POST['payload'] ?? $_GET['payload'] ?? ''), true);
    if (!is_array($payload)) jsonError('Λείπει ή είναι άκυρο το payload');
    $vat = preg_replace('/\D/', '', (string)($payload['vat'] ?? ''));
    if ($vat === '') jsonError('Λείπει το ΑΦΜ της εταιρείας');

    // Πρώτος συγχρονισμός σε φρέσκο server: η εταιρεία δημιουργείται εδώ, μαζί
    // με τα διαπιστευτήρια ΑΑΔΕ — αλλιώς ο πελάτης θα έμπαινε στο web και δεν
    // θα έβλεπε καμία εταιρεία. Αν υπάρχει, ΔΕΝ αλλάζει ιδιοκτήτη.
    $acc = account_by_vat($vat);
    $accountState = 'kept';
    if (!$acc) {
        $newId = account_add((int)$__user['id'], $vat,
                             (string)($payload['label'] ?? $vat),
                             (string)($payload['username'] ?? ''),
                             (string)($payload['subkey'] ?? ''));
        $acc = account_get($newId);
        $accountState = 'created';
    } elseif (!auth_may_access_vat($__user, $vat)) {
        jsonError('Το κλειδί δεν έχει πρόσβαση σε αυτή την εταιρεία', 403);
    }

    $applied = sync_apply($vat, (array)($payload['payments'] ?? []), (array)($payload['customer_meta'] ?? []));
    // Ποιο κλειδί έφερε ποια εταιρεία. Όσο ο παραλήπτης δεν έχει ακόμη
    // λογαριασμό εδώ, τα βιβλία του ζουν κάτω από αυτόν που εξέδωσε το κλειδί —
    // και χωρίς αυτή τη σημείωση δεν θα ξεχώριζαν ποτέ από τα βιβλία των
    // υπόλοιπων πελατών του, ώστε να του παραδοθούν μόλις κάνει εγγραφή.
    access_key_note_vat(auth_access_key_id(), $vat);
    // Και ποια ΜΑΡΚ έχει εκδώσει η άλλη πλευρά, ώστε ο έλεγχος ΑΑΔΕ ΕΔΩ να μην
    // τα αναγγείλει ως ξένα (και το αντίστροφο, με την απάντηση).
    issued_marks_add($vat, (array)($payload['issued_marks'] ?? []));

    jsonResponse([
        'success'       => true,
        'vat'           => $vat,
        'account'       => $accountState,
        'issued_marks'  => issued_marks_all($vat),
        'applied'       => $applied,
        // Η άλλη κατεύθυνση: ό,τι έχει ο server, για να το γράψει το γραφείο.
        'payments'      => sync_payments($vat),
        'customer_meta' => sync_customer_meta($vat),
        'app_url'       => app_base_url(),
    ]);
}

// --- Φωνή του βοηθού (Piper, εκτός δικτύου) ---------------------------------
// `?tts=1&lang=el&text=…` → audio/wav.
//
// Γιατί εδώ και όχι στον browser: τα Windows δεν έχουν ελληνική φωνή από
// προεπιλογή, οπότε το `speechSynthesis` είτε σωπαίνει είτε ΣΥΛΛΑΒΙΖΕΙ τα
// ελληνικά με αγγλική φωνή. Η μηχανή ταξιδεύει με την εφαρμογή, οπότε ο ήχος
// είναι ο ίδιος σε κάθε μηχάνημα — και δεν φεύγει τίποτα στο internet.
// Σε εγκατάσταση server οι σταθερές απλώς δεν ορίζονται και το UI γυρίζει πίσω
// στη φωνή του browser.
/**
 * Πού βρίσκεται μια μηχανή φωνής σε ΑΥΤΗ την εγκατάσταση.
 *
 * Στην εφαρμογή υπολογιστή τις διαδρομές τις γράφει το `service.py` μέσα στο
 * `config.php`. Στον web server όμως δεν τις γράφει κανείς, οπότε ο βοηθός
 * έμενε βουβός ακόμη κι όταν τα αρχεία ήταν εκεί, δίπλα του. Εδώ κοιτάμε
 * πρώτα τη ρύθμιση και μετά τις συμβατικές θέσεις — ίδιος κώδικας, ίδια
 * συμπεριφορά και στους δύο κόσμους.
 *
 * `$what`: piper | voice_el | voice_en | whisper | model
 */
function voice_engine(string $what): string {
    static $cache = [];
    if (array_key_exists($what, $cache)) return $cache[$what];

    $const = [
        'piper'    => 'PIPER_EXE',
        'voice_el' => 'PIPER_VOICE_EL',
        'voice_en' => 'PIPER_VOICE_EN',
        'whisper'  => 'WHISPER_EXE',
        'model'    => 'WHISPER_MODEL',
    ][$what] ?? '';
    if ($const !== '' && defined($const)) {
        $v = (string)constant($const);
        if ($v !== '' && is_file($v)) return $cache[$what] = $v;
    }

    // Συμβατικές θέσεις: δίπλα στην εφαρμογή (Docker/VPS) ή μέσα στο repo
    // (τοπικός web server για δοκιμές).
    $roots = [__DIR__, __DIR__ . '/desktop/installer', dirname(__DIR__) . '/desktop/installer'];
    $rel = [
        'piper'    => ['piper/piper.exe', 'piper/piper'],
        'voice_el' => ['piper/voices/el_GR-joy-medium.onnx'],
        'voice_en' => ['piper/voices/en_US-lessac-medium.onnx'],
        'whisper'  => ['whisper/whisper-cli.exe', 'whisper/whisper-cli', 'whisper/main.exe'],
        'model'    => ['whisper/ggml-small-q5_1.bin', 'whisper/ggml-base.bin'],
    ][$what] ?? [];
    foreach ($roots as $root) {
        foreach ($rel as $r) {
            $candidate = $root . '/' . $r;
            if (is_file($candidate)) return $cache[$what] = $candidate;
        }
    }
    return $cache[$what] = '';
}

if (!empty($_GET['tts'] ?? $_POST['tts'] ?? '')) {
    $ttsText = trim($_GET['text'] ?? $_POST['text'] ?? '');
    $ttsLang = (($_GET['lang'] ?? $_POST['lang'] ?? 'el') === 'en') ? 'en' : 'el';
    // Προθέρμανση: μία σύνθεση χωρίς ήχο, ώστε η ΠΡΩΤΗ πραγματική εκφώνηση να
    // μη χάνει τις αρχικές λέξεις όσο φορτώνει το μοντέλο (~1 δευτ.). Το UI την
    // καλεί μόλις ανοίξει ο βοηθός.
    $ttsWarmup = !empty($_GET['warmup'] ?? $_POST['warmup'] ?? '');
    if ($ttsWarmup && $ttsText === '') $ttsText = 'ένα';
    if ($ttsText === '') jsonError('Λείπει το κείμενο για εκφώνηση');
    if (mb_strlen($ttsText) > 600) $ttsText = mb_substr($ttsText, 0, 600);
    // Ο Piper διαβάζει ό,τι του δώσεις: το «802576637» σαν έναν τεράστιο
    // αριθμό, το «12.100,00 €» σαν «δώδεκα κόμμα εκατό», το «ΑΦΜ» σαν «αφμ».
    // Ο κανονικοποιητής τα γράφει ολογράφως — και πεζά, γιατί τα ελληνικά
    // κεφαλαία δεν έχουν τόνο και η μηχανή δεν ξέρει πού πέφτει η έμφαση.
    // Ίδια λογική με το `speakable.py` της εφαρμογής υπολογιστή, ελεγμένη ότι
    // βγάζει το ίδιο κείμενο.
    require_once __DIR__ . '/speakable.php';
    $ttsText = to_speech($ttsText);
    if ($ttsText === '') jsonError('Δεν έμεινε κείμενο για εκφώνηση');
    // Ένα κόμμα και μια παύση ΠΡΙΝ την πρόταση. Χωρίς αυτό το Piper ξεκινά την
    // παραγωγή ταυτόχρονα με την έναρξη της αναπαραγωγής και οι πρώτες συλλαβές
    // βγαίνουν κομμένες — ακούγεται σαν λάθος λέξη, όχι σαν καθυστέρηση.
    $ttsText = ', ' . $ttsText;
    $exe   = voice_engine('piper');
    $voice = voice_engine($ttsLang === 'en' ? 'voice_en' : 'voice_el');
    if ($exe === '' || $voice === '' || !is_file($exe) || !is_file($voice)) {
        jsonError('Η φωνή δεν είναι διαθέσιμη σε αυτή την εγκατάσταση', 501);
    }
    $out = tempnam(sys_get_temp_dir(), 'etimtts') . '.wav';
    $descriptors = [0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']];
    $process = proc_open(
        [$exe, '--model', $voice, '--output_file', $out],
        $descriptors, $pipes
    );
    if (!is_resource($process)) jsonError('Η μηχανή φωνής δεν ξεκίνησε', 500);
    fwrite($pipes[0], $ttsText);
    fclose($pipes[0]);
    stream_get_contents($pipes[1]); fclose($pipes[1]);
    $ttsErr = stream_get_contents($pipes[2]); fclose($pipes[2]);
    $code = proc_close($process);
    if ($code !== 0 || !is_file($out) || filesize($out) < 64) {
        @unlink($out);
        jsonError('Η σύνθεση φωνής απέτυχε: ' . substr(trim((string)$ttsErr), 0, 200), 500);
    }
    if ($ttsWarmup) {
        @unlink($out);
        jsonResponse(['success' => true, 'warm' => true]);
    }
    header('Content-Type: audio/wav');
    header('Content-Length: ' . filesize($out));
    header('Cache-Control: no-store');
    readfile($out);
    @unlink($out);
    exit;
}

// --- Χρονομέτρηση + ημερολόγιο ενεργειών ------------------------------------
// Ο παλμός έρχεται από το UI όσο ο χρήστης δουλεύει σε μια εταιρεία. Το UI
// στέλνει ΜΟΝΟ όταν η καρτέλα είναι ορατή, και ο server κόβει ό,τι είναι πάνω
// από λίγα λεπτά — ένα ξεχασμένο παράθυρο δεν χρεώνει τη νύχτα.
if (!empty($_POST['work_ping'] ?? $_GET['work_ping'] ?? '')) {
    $secs = (int)($_POST['seconds'] ?? $_GET['seconds'] ?? 0);
    if (defined('COMPANY_VAT')) work_time_add((int)$__user['id'], COMPANY_VAT, $secs);
    jsonResponse(['success' => true]);
}
if (!empty($_GET['work_report'] ?? $_POST['work_report'] ?? '')) {
    if (!$__isStaff) jsonError('Μόνο για λογιστή/διαχειριστή', 403);
    $rows = work_time_report(
        trim((string)($_GET['from'] ?? $_POST['from'] ?? '')),
        trim((string)($_GET['to'] ?? $_POST['to'] ?? '')),
        $__acctScope
    );
    // Ονόματα αντί για ids: ο πίνακας διαβάζεται από άνθρωπο.
    $users = []; foreach (users_all() as $u) $users[(int)$u['id']] = $u['business_name'] ?: $u['email'];
    $labels = []; foreach (auth_visible_accounts($__user) as $a) $labels[(string)$a['vat']] = $a['label'] ?: $a['vat'];
    foreach ($rows as &$r) {
        $r['user_label'] = $users[$r['user_id']] ?? ('#' . $r['user_id']);
        $r['company'] = $labels[$r['account_vat']] ?? $r['account_vat'];
    }
    unset($r);
    jsonResponse(['success' => true, 'rows' => $rows]);
}
if (!empty($_GET['audit_log'] ?? $_POST['audit_log'] ?? '')) {
    if (!$__isStaff) jsonError('Μόνο για λογιστή/διαχειριστή', 403);
    jsonResponse(['success' => true, 'rows' => audit_log_list($__acctScope, [
        'user_id' => (int)($_GET['f_user'] ?? $_POST['f_user'] ?? 0),
        'action'  => trim((string)($_GET['f_action'] ?? $_POST['f_action'] ?? '')),
        'from'    => trim((string)($_GET['f_from'] ?? $_POST['f_from'] ?? '')),
    ], min(1000, max(20, (int)($_GET['limit'] ?? $_POST['limit'] ?? 300))))]);
}

// --- Τραπεζικοί λογαριασμοί & ρυθμίσεις αποστολής ---------------------------
// Δεν χρειάζονται σύνδεση στην ΑΑΔΕ, γι' αυτό απαντούν ΠΡΙΝ το `login()`: το
// άνοιγμα των Ρυθμίσεων δεν έχει λόγο να ξοδεύει ένα ταξίδι στο myDATA.
if (!empty($_GET['bank_get'] ?? $_POST['bank_get'] ?? '')) {
    if (!defined('COMPANY_VAT')) jsonError('Επίλεξε πρώτα εταιρεία', 409);
    $pdf = bank_pdf_get(COMPANY_VAT);
    jsonResponse([
        'success'  => true,
        'banks'    => bank_list(),
        'accounts' => bank_accounts_get(COMPANY_VAT),
        'prefs'    => mail_prefs_get(COMPANY_VAT),
        'pdf'      => $pdf ? ['name' => $pdf['name'], 'size' => (int)(strlen($pdf['b64']) * 3 / 4)] : null,
        'mail_ready' => mail_enabled(),
        'smtp_ready' => mail_smtp_ready(),
    ]);
}

if (!empty($_POST['bank_save'] ?? $_GET['bank_save'] ?? '')) {
    if (!defined('COMPANY_VAT')) jsonError('Επίλεξε πρώτα εταιρεία', 409);
    $rowsRaw = json_decode((string)($_POST['accounts'] ?? '[]'), true);
    if (!is_array($rowsRaw)) $rowsRaw = [];
    // Ο έλεγχος IBAN γίνεται εδώ και όχι μόνο στο UI: ένα λάθος ψηφίο σε IBAN
    // μέσα σε email σημαίνει χαμένο έμβασμα, και η ίδια διαδρομή είναι ανοιχτή
    // και σε άλλους καλούντες.
    $bad = [];
    foreach ($rowsRaw as $r) {
        $iban = iban_normalize((string)($r['iban'] ?? ''));
        if ($iban === '') continue;
        if (!iban_valid($iban)) $bad[] = iban_pretty($iban);
    }
    if ($bad) jsonError('Άκυρο IBAN: ' . implode(', ', $bad));
    bank_accounts_set(COMPANY_VAT, $rowsRaw);

    $prefsRaw = json_decode((string)($_POST['prefs'] ?? '{}'), true);
    if (is_array($prefsRaw)) mail_prefs_set(COMPANY_VAT, $prefsRaw);
    audit_log_add((int)($__user['id'] ?? 0), COMPANY_VAT, 'bank_settings_saved',
                  ['accounts' => count(bank_accounts_get(COMPANY_VAT))]);
    jsonResponse(['success' => true, 'accounts' => bank_accounts_get(COMPANY_VAT), 'prefs' => mail_prefs_get(COMPANY_VAT)]);
}

if (!empty($_POST['bank_pdf_up'] ?? '')) {
    if (!defined('COMPANY_VAT')) jsonError('Επίλεξε πρώτα εταιρεία', 409);
    $b64  = preg_replace('/^data:[^,]*,/', '', (string)($_POST['file_b64'] ?? ''));
    $name = trim((string)($_POST['filename'] ?? 'ΛΟΓΑΡΙΑΣΜΟΙ.pdf'));
    $raw  = $b64 !== '' ? base64_decode($b64, true) : false;
    if ($raw === false || strlen($raw) < 100) jsonError('Άκυρο αρχείο');
    if (substr($raw, 0, 4) !== '%PDF') jsonError('Το αρχείο πρέπει να είναι PDF');
    if (strlen($raw) > 3 * 1024 * 1024) jsonError('Το PDF είναι πολύ μεγάλο (μέγιστο 3 MB)');
    $name = preg_replace('/[^\w\-. ΑΆ-Ωώα-ώ]+/u', '', $name) ?: 'ΛΟΓΑΡΙΑΣΜΟΙ.pdf';
    if (!preg_match('/\.pdf$/i', $name)) $name .= '.pdf';
    bank_pdf_set(COMPANY_VAT, $name, base64_encode($raw));
    jsonResponse(['success' => true, 'name' => $name, 'size' => strlen($raw)]);
}

if (!empty($_POST['bank_pdf_del'] ?? $_GET['bank_pdf_del'] ?? '')) {
    if (!defined('COMPANY_VAT')) jsonError('Επίλεξε πρώτα εταιρεία', 409);
    bank_pdf_set(COMPANY_VAT, '', '');
    jsonResponse(['success' => true]);
}

if (!empty($_GET['bank_pdf_dl'] ?? $_POST['bank_pdf_dl'] ?? '')) {
    if (!defined('COMPANY_VAT')) jsonError('Επίλεξε πρώτα εταιρεία', 409);
    $pdf = bank_pdf_get(COMPANY_VAT);
    if (!$pdf) jsonError('Δεν έχει ανέβει αρχείο', 404);
    $raw = base64_decode($pdf['b64'], true);
    if ($raw === false) jsonError('Το αποθηκευμένο αρχείο δεν διαβάζεται', 500);
    header('Content-Type: application/pdf');
    header('Content-Disposition: inline; filename="' . rawurlencode($pdf['name']) . '"');
    header('Content-Length: ' . strlen($raw));
    echo $raw;
    exit;
}

// --- Υπάρχει internet; ------------------------------------------------------
// Το `navigator.onLine` του browser λέει μόνο αν υπάρχει *κάποιο* δίκτυο: σε
// router χωρίς γραμμή απαντά «ναι». Η μόνη αξιόπιστη απάντηση είναι να
// δοκιμάσουμε να φτάσουμε ΕΚΕΙ που μας ενδιαφέρει — στην ΑΑΔΕ.
if (!empty($_GET['netcheck'] ?? $_POST['netcheck'] ?? '')) {
    $probe = curl_init();
    curl_setopt_array($probe, [
        CURLOPT_URL            => BASE_URL . '/Account/Login',
        // ΟΧΙ NOBODY και ΟΧΙ ανακατευθύνσεις: η σελίδα σύνδεσης απαντά σε HEAD
        // με αλυσίδα redirect που δεν τελειώνει, και το «Maximum redirects»
        // φαινόταν σαν βλάβη ενώ η γραμμή δούλευε μια χαρά. Μας αρκεί ΜΙΑ
        // απάντηση — οποιαδήποτε — για να ξέρουμε ότι βγήκαμε έξω.
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_FOLLOWLOCATION => false,
        CURLOPT_TIMEOUT        => 8,
        CURLOPT_CONNECTTIMEOUT => 5,
        CURLOPT_USERAGENT      => 'Mozilla/5.0',
    ]);
    curl_exec($probe);
    $errno  = curl_errno($probe);
    $status = (int)curl_getinfo($probe, CURLINFO_RESPONSE_CODE);
    $err    = curl_error($probe);
    curl_close($probe);

    if ($errno === 0 && $status > 0) {
        jsonResponse(['success' => true, 'online' => true, 'status' => $status]);
    }
    $offline = net_is_offline_errno($errno);
    jsonResponse([
        'success' => true,
        'online'  => false,
        'offline' => $offline,
        'reason'  => $offline
            ? 'Ο υπολογιστής δεν έχει σύνδεση στο internet.'
            : ('Η ΑΑΔΕ δεν απαντά: ' . ($err !== '' ? $err : ('HTTP ' . $status))),
    ]);
}

// --- Τι μπορεί η φωνή σε αυτή την εγκατάσταση -------------------------------
// Το UI ρωτά ΜΙΑ φορά, μόλις ανοίξει ο βοηθός. Χωρίς αυτό, ο χρήστης του web
// ηχογραφούσε ολόκληρη πρόταση για να πάρει 501 στο τέλος — και ο βοηθός
// «δεν δούλευε» χωρίς να λέει γιατί.
if (!empty($_GET['voice_caps'] ?? $_POST['voice_caps'] ?? '')) {
    $ttsOk = voice_engine('piper') !== '' && voice_engine('voice_el') !== '';
    $sttOk = voice_engine('whisper') !== '' && voice_engine('model') !== '';
    jsonResponse(['success' => true, 'tts' => $ttsOk, 'stt' => $sttOk]);
}

// --- Αναγνώριση φωνής (whisper.cpp, εκτός δικτύου) --------------------------
// POST `stt=1` + πεδίο αρχείου `audio` (16 kHz mono WAV, το φτιάχνει το UI) →
// `{success, text}`.
//
// Γιατί εδώ: το Web Speech API στηρίζεται σε υπηρεσία της Google. Μέσα στο
// QtWebEngine δεν υπάρχει, και η κλήση **παγώνει την εφαρμογή** αντί να
// αποτύχει. Η μηχανή ταξιδεύει μαζί μας, όπως και η φωνή, οπότε η εντολή δεν
// φεύγει ποτέ από το μηχάνημα. Χωρίς μηχανή απαντάμε 501 και το UI το λέει.
if (!empty($_POST['stt'] ?? $_GET['stt'] ?? '')) {
    $exe   = voice_engine('whisper');
    $model = voice_engine('model');
    if ($exe === '' || $model === '' || !is_file($exe) || !is_file($model)) {
        jsonError('Η αναγνώριση φωνής δεν είναι διαθέσιμη σε αυτή την εγκατάσταση', 501);
    }
    $up = $_FILES['audio'] ?? null;
    if (!$up || ($up['error'] ?? 1) !== UPLOAD_ERR_OK || ($up['size'] ?? 0) < 1024) {
        jsonError('Δεν ελήφθη ηχητικό απόσπασμα');
    }
    if ($up['size'] > 8 * 1024 * 1024) jsonError('Το απόσπασμα είναι πολύ μεγάλο');
    $wav = tempnam(sys_get_temp_dir(), 'etimstt') . '.wav';
    if (!@move_uploaded_file($up['tmp_name'], $wav) && !@rename($up['tmp_name'], $wav)) {
        jsonError('Το απόσπασμα δεν αποθηκεύτηκε', 500);
    }
    $lang = (($_POST['lang'] ?? $_GET['lang'] ?? 'el') === 'en') ? 'en' : 'el';
    // `-nt` βγάζει τις χρονοσημάνσεις· `-otxt` γράφει «<wav>.txt» δίπλα στο αρχείο.
    $cmd = [$exe, '-m', $model, '-l', $lang, '-nt', '-otxt', '-f', $wav];
    $descriptors = [0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']];
    $process = proc_open($cmd, $descriptors, $pipes);
    if (!is_resource($process)) { @unlink($wav); jsonError('Η μηχανή αναγνώρισης δεν ξεκίνησε', 500); }
    fclose($pipes[0]);
    $stdout = stream_get_contents($pipes[1]); fclose($pipes[1]);
    $sttErr = stream_get_contents($pipes[2]); fclose($pipes[2]);
    $code = proc_close($process);
    $txtFile = $wav . '.txt';
    $text = is_file($txtFile) ? (string)file_get_contents($txtFile) : (string)$stdout;
    @unlink($wav); @unlink($txtFile);
    // Το whisper βάζει «[BLANK_AUDIO]» ή «(σιωπή)» στη σιωπή — δεν είναι εντολή.
    $text = trim(preg_replace('/\[[^\]]*\]|\([^)]*\)/u', ' ', $text));
    $text = trim(preg_replace('/\s+/u', ' ', $text));
    if ($code !== 0 && $text === '') {
        jsonError('Η αναγνώριση απέτυχε: ' . substr(trim((string)$sttErr), 0, 200), 500);
    }
    jsonResponse(['success' => true, 'text' => $text, 'lang' => $lang]);
}

// --- Notifications (TODO 91) ---
if (!empty($_GET['notif_count'] ?? $_POST['notif_count'] ?? '')) {
    jsonResponse(['success' => true, 'unread' => notifications_unread_count($__acctScope)]);
}
if (!empty($_GET['notifications'] ?? $_POST['notifications'] ?? '')) {
    $unreadOnly = !empty($_GET['unread'] ?? $_POST['unread'] ?? '');
    $limit = min(500, max(1, (int)($_GET['limit'] ?? $_POST['limit'] ?? 200)));
    jsonResponse([
        'success' => true,
        'scope'   => $__isStaff ? 'all' : $__acctScope,
        'unread'  => notifications_unread_count($__acctScope),
        'items'   => notifications_list($__acctScope, $unreadOnly, $limit),
    ]);
}
if (!empty($_GET['notif_read'] ?? $_POST['notif_read'] ?? '')) {
    notification_mark_read((int)($_GET['id'] ?? $_POST['id'] ?? 0), $__acctScope);
    jsonResponse(['success' => true, 'unread' => notifications_unread_count($__acctScope)]);
}
if (!empty($_GET['notif_read_all'] ?? $_POST['notif_read_all'] ?? '')) {
    notifications_mark_all_read($__acctScope);
    jsonResponse(['success' => true, 'unread' => 0]);
}
// Οριστική διαγραφή μίας ειδοποίησης. «Διαβασμένη» και «δεν τη θέλω» είναι
// διαφορετικά πράγματα: η καμπάνα κρατούσε για πάντα κάθε ΜΑΡΚ που πέρασε ποτέ.
if (!empty($_GET['notif_delete'] ?? $_POST['notif_delete'] ?? '')) {
    $id = (int)($_GET['id'] ?? $_POST['id'] ?? 0);
    if ($id <= 0) jsonError('Λείπει η ειδοποίηση');
    // Το scope είναι ο φύλακας: χωρίς αυτό ένας χρήστης θα έσβηνε ειδοποιήσεις
    // εταιρείας που δεν βλέπει καν.
    $gone = notification_delete($id, $__acctScope);
    jsonResponse(['success' => true, 'deleted' => $gone,
                  'unread' => notifications_unread_count($__acctScope)]);
}

// --- Scheduled jobs (TODO 90) ---
if (!empty($_GET['sched_list'] ?? $_POST['sched_list'] ?? '')) {
    jsonResponse(['success' => true, 'jobs' => sched_list($__acctScope)]);
}
if (!empty($_GET['sched_delete'] ?? $_POST['sched_delete'] ?? '')) {
    $n = sched_delete((int)($_GET['id'] ?? $_POST['id'] ?? 0), $__acctScope);
    jsonResponse(['success' => $n > 0, 'deleted' => $n]);
}

if (!empty($_GET['sched_cancel'] ?? $_POST['sched_cancel'] ?? '')) {
    $ok = sched_cancel((int)($_GET['id'] ?? $_POST['id'] ?? 0), $__acctScope);
    jsonResponse(['success' => $ok]);
}
if (!empty($_GET['sched_add'] ?? $_POST['sched_add'] ?? '')) {
    if (!defined('SCHED_TOKEN') || SCHED_TOKEN === '') {
        jsonError('Ο χρονοπρογραμματισμός δεν είναι ενεργοποιημένος (ορίστε SCHED_TOKEN στο config.php).', 409);
    }
    if (!defined('COMPANY_VAT')) {
        jsonError('Επιλέξτε λογαριασμό επιχείρησης πριν τον προγραμματισμό.', 409);
    }
    $payloadRaw = (string)($_POST['sched_payload'] ?? $_GET['sched_payload'] ?? '');
    $payload = json_decode($payloadRaw, true);
    if (!is_array($payload) || empty($payload)) jsonError('Άκυρο ή κενό περιεχόμενο (sched_payload)');
    $runAt = trim((string)($_POST['run_at'] ?? $_GET['run_at'] ?? ''));
    // Accept 'YYYY-MM-DD HH:MM' or ISO 'YYYY-MM-DDTHH:MM'; normalise to 'Y-m-d H:i:s'.
    $runAt = str_replace('T', ' ', $runAt);
    $ts = strtotime($runAt);
    if ($ts === false) jsonError('Άκυρη ημερομηνία/ώρα (run_at)');
    $runAtNorm = date('Y-m-d H:i:s', $ts);
    $rec = trim((string)($_POST['recurrence'] ?? $_GET['recurrence'] ?? 'none'));
    // The runner must issue for real — force live=1 into the replayed params.
    $payload['live'] = 1;
    $id = sched_add(COMPANY_VAT, (int)$__user['id'], [
        'title'      => (string)($_POST['title'] ?? $_GET['title'] ?? ''),
        'kind'       => (string)($_POST['kind'] ?? $_GET['kind'] ?? 'invoice'),
        'payload'    => $payload,
        'run_at'     => $runAtNorm,
        'recurrence' => $rec,
    ]);
    jsonResponse(['success' => true, 'id' => $id, 'run_at' => $runAtNorm, 'recurrence' => $rec]);
}

// A logged-in business user with no linked AADE account yet can't hit AADE.
if (!defined('COMPANY_VAT')) {
    jsonError('Δεν έχει συνδεθεί λογαριασμός AADE στον χρήστη σας (εκκρεμεί ρύθμιση από τον διαχειριστή).', 409);
}

$mark                = trim($_GET['mark']                  ?? $_POST['mark']                  ?? '');
$afm                 = trim($_GET['afm']                   ?? $_POST['afm']                   ?? '');
$amount              = (float)($_GET['amount']             ?? $_POST['amount']                ?? 0);
$type                = trim($_GET['type']                  ?? $_POST['type']                  ?? '58');
$payment             = (int)($_GET['payment']              ?? $_POST['payment']               ?? 3);
$descr               = trim($_GET['description']           ?? $_POST['description']           ?? 'ΥΠ001');
$name                = trim($_GET['name']                  ?? $_POST['name']                  ?? '');
$address             = trim($_GET['address']               ?? $_POST['address']               ?? '');
$city                = trim($_GET['city']                  ?? $_POST['city']                  ?? '');
$zip                 = trim($_GET['zip']                   ?? $_POST['zip']                   ?? '');
$country             = trim($_GET['country']               ?? $_POST['country']               ?? 'GR');
$branch              = trim($_GET['branch']                ?? $_POST['branch']                ?? '0');
$withholdingCategory = (int)($_GET['withholding_category'] ?? $_POST['withholding_category']  ?? 0);
$withholdingAmount   = (float)($_GET['withholding_amount'] ?? $_POST['withholding_amount']    ?? 0);
$live                = !empty(($_GET['live']               ?? $_POST['live']                  ?? ''));

$listCustomers       = !empty(($_GET['list_customers']     ?? $_POST['list_customers']        ?? ''));
$allCustomers        = !empty(($_GET['all_customers']      ?? $_POST['all_customers']         ?? ''));
$customerCodeFilter  = trim($_GET['customer_code']         ?? $_POST['customer_code']         ?? '');
$customerNameFilter  = trim($_GET['customer_name']         ?? $_POST['customer_name']         ?? '');
$customersPageSize   = (int)($_GET['customers_page_size']  ?? $_POST['customers_page_size']   ?? 1000);
$customersMaxPages   = (int)($_GET['customers_max_pages']  ?? $_POST['customers_max_pages']   ?? 20);

$createPersonalCust  = !empty(($_GET['create_personal_customer'] ?? $_POST['create_personal_customer'] ?? ''));
$custName            = trim($_GET['cust_name']             ?? $_POST['cust_name']             ?? '');
$custAddress         = trim($_GET['cust_address']          ?? $_POST['cust_address']          ?? '');
$custCity            = trim($_GET['cust_city']             ?? $_POST['cust_city']             ?? '');
$custZip             = trim($_GET['cust_zip']              ?? $_POST['cust_zip']              ?? '');
$custDoy             = trim($_GET['cust_doy']              ?? $_POST['cust_doy']              ?? 'ΚΕΦΟΔΕ ΑΤΤΙΚΗΣ');
$custCountry         = trim($_GET['cust_country']          ?? $_POST['cust_country']          ?? 'GR');
$custJobDescription  = trim($_GET['cust_job_description']  ?? $_POST['cust_job_description']  ?? 'ΙΔΙΩΤΗΣ');
$custEmail           = trim($_GET['cust_email']            ?? $_POST['cust_email']            ?? '');
$custPhone1          = trim($_GET['cust_phone1']           ?? $_POST['cust_phone1']           ?? '');
$custPhone2          = trim($_GET['cust_phone2']           ?? $_POST['cust_phone2']           ?? '');
$custLanguage        = trim($_GET['cust_language']         ?? $_POST['cust_language']         ?? 'el-GR');
$custIsB2G           = !empty(($_GET['cust_is_b2g']        ?? $_POST['cust_is_b2g']           ?? ''));
$custCode            = trim($_GET['cust_code']             ?? $_POST['cust_code']             ?? '');
$custVat             = trim($_GET['cust_vat']              ?? $_POST['cust_vat']              ?? '');
$custOldVat          = trim($_GET['cust_old_vat']          ?? $_POST['cust_old_vat']          ?? '');

$previewFlag         = !empty(($_GET['preview']            ?? $_POST['preview']               ?? ''));
$reuseTempId         = trim($_GET['temp_id']               ?? $_POST['temp_id']               ?? '');
$searchInvoicesFlag  = !empty(($_GET['search_invoices']    ?? $_POST['search_invoices']       ?? ''));
$issueDateFrom       = trim($_GET['issue_date_from']       ?? $_POST['issue_date_from']       ?? '');
$issueDateTo         = trim($_GET['issue_date_to']         ?? $_POST['issue_date_to']         ?? '');
$searchInvoiceType   = trim($_GET['search_invoice_type']   ?? $_POST['search_invoice_type']   ?? $_GET['invoice_type'] ?? $_POST['invoice_type'] ?? $_GET['type'] ?? $_POST['type'] ?? '');
$seriesFilter        = trim($_GET['series']                ?? $_POST['series']                ?? '');
$buyerVatFilter      = trim($_GET['buyer_vat']             ?? $_POST['buyer_vat']             ?? '');
$includeCancelled    = !empty(($_GET['include_cancelled']  ?? $_POST['include_cancelled']     ?? ''));
$invoiceStatusFilter = trim($_GET['invoice_status']        ?? $_POST['invoice_status']        ?? '');
$searchCounterpart   = !empty(($_GET['search_counterpart'] ?? $_POST['search_counterpart']    ?? ''));
$searchB2G           = !empty(($_GET['search_b2g']         ?? $_POST['search_b2g']            ?? ''));

if ($invoiceStatusFilter === '') {
    $invoiceStatusFilter = $includeCancelled ? '1' : '0';
}

$searchTempFlag      = !empty(($_GET['search_temp']        ?? $_POST['search_temp']           ?? ''));
$saveDateFrom        = trim($_GET['save_date_from']        ?? $_POST['save_date_from']        ?? '');
$saveDateTo          = trim($_GET['save_date_to']          ?? $_POST['save_date_to']          ?? '');
$tempInvoiceIdFilter = trim($_GET['temp_id']               ?? $_POST['temp_id']               ?? '');

$deleteTempId        = trim($_GET['delete_temp_id']        ?? $_POST['delete_temp_id']        ?? '');
$sellerVat           = trim($_GET['seller_vat']            ?? $_POST['seller_vat']            ?? '');
$issueSeries         = trim($_GET['issue_series']          ?? $_POST['issue_series']          ?? 'A');
$issueLang           = (($_GET['issue_lang'] ?? $_POST['issue_lang'] ?? 'el') === 'en') ? 'en' : 'el';
$deleteCustomerCode  = trim($_GET['delete_customer_code']  ?? $_POST['delete_customer_code']  ?? '');
$deleteCustomerVat   = trim($_GET['delete_customer_vat']   ?? $_POST['delete_customer_vat']   ?? '');

$updateCustomerFlag  = !empty(($_GET['update_customer']    ?? $_POST['update_customer']       ?? ''));
$updateCustomerVat   = trim($_GET['update_customer_vat']   ?? $_POST['update_customer_vat']   ?? '');
$updateCustomerCode  = trim($_GET['update_customer_code']  ?? $_POST['update_customer_code']  ?? '');
$updateName          = trim($_GET['update_name']           ?? $_POST['update_name']           ?? '');
$updateAddress       = trim($_GET['update_address']        ?? $_POST['update_address']        ?? '');
$updateCity          = trim($_GET['update_city']           ?? $_POST['update_city']           ?? '');
$updateZip           = trim($_GET['update_zip']            ?? $_POST['update_zip']            ?? '');
$updateDoy           = trim($_GET['update_doy']            ?? $_POST['update_doy']            ?? '');
$updateEmail         = trim($_GET['update_email']          ?? $_POST['update_email']          ?? '');
$updatePhone1        = trim($_GET['update_phone1']         ?? $_POST['update_phone1']         ?? '');
$updatePhone2        = trim($_GET['update_phone2']         ?? $_POST['update_phone2']         ?? '');
$updateJobDesc       = trim($_GET['update_job_description'] ?? $_POST['update_job_description'] ?? '');

$listSeriesFlag      = !empty(($_GET['list_series']               ?? $_POST['list_series']               ?? ''));
$deleteSeriesId      = trim($_GET['delete_series_id']             ?? $_POST['delete_series_id']          ?? '');
$newSeriesFlag       = !empty(($_GET['new_series']                ?? $_POST['new_series']                ?? ''));
$updateSeriesId      = trim($_GET['update_series_id']             ?? $_POST['update_series_id']          ?? '');
$seriesInvoiceType   = trim($_GET['series_invoice_type']          ?? $_POST['series_invoice_type']       ?? '');
$seriesCode          = trim($_GET['series_code']                  ?? $_POST['series_code']               ?? '');
$seriesStartAa       = trim($_GET['series_start_aa']              ?? $_POST['series_start_aa']           ?? '1');
$seriesDescription   = trim($_GET['series_description']           ?? $_POST['series_description']        ?? '');
$seriesIsTransFail   = !empty(($_GET['series_trans_failure']      ?? $_POST['series_trans_failure']      ?? ''));

$newDeductionFlag    = !empty(($_GET['new_deduction']             ?? $_POST['new_deduction']             ?? ''));
$updateDeductionCode = trim($_GET['update_deduction_code']        ?? $_POST['update_deduction_code']     ?? '');
$deductionDesc       = trim($_GET['deduction_description']        ?? $_POST['deduction_description']     ?? '');
$deductionAmtType    = trim($_GET['deduction_amount_type']        ?? $_POST['deduction_amount_type']     ?? '');
$deductionAmt        = trim($_GET['deduction_amount']             ?? $_POST['deduction_amount']          ?? '');
$deductionDecPaid    = trim($_GET['deduction_decrease_total_paid'] ?? $_POST['deduction_decrease_total_paid'] ?? '');

$listDeductionsFlag  = !empty(($_GET['list_deductions']           ?? $_POST['list_deductions']           ?? ''));
$deleteDeductionCode = trim($_GET['delete_deduction_code']        ?? $_POST['delete_deduction_code']     ?? '');

$listProductsFlag    = !empty(($_GET['list_products']             ?? $_POST['list_products']             ?? ''));
$deleteProductCode   = trim($_GET['delete_product_code']          ?? $_POST['delete_product_code']       ?? '');

$listCategoriesFlag  = !empty(($_GET['list_product_categories']   ?? $_POST['list_product_categories']   ?? ''));
$deleteCategoryId    = trim($_GET['delete_product_category_id']   ?? $_POST['delete_product_category_id'] ?? '');

$newProductFlag      = !empty(($_GET['new_product']               ?? $_POST['new_product']               ?? ''));
$updateProductCode   = trim($_GET['update_product_code']         ?? $_POST['update_product_code']       ?? '');
$productType         = trim($_GET['product_type']                ?? $_POST['product_type']              ?? '');
$productCode         = trim($_GET['product_code']               ?? $_POST['product_code']              ?? '');
$productDescription  = trim($_GET['product_description']         ?? $_POST['product_description']       ?? '');
$productCategory     = trim($_GET['product_category']            ?? $_POST['product_category']          ?? '');
$taricCode          = trim($_GET['taric_code']                  ?? $_POST['taric_code']                ?? '');
$unitPrice          = trim($_GET['unit_price']                  ?? $_POST['unit_price']                ?? '0');
$vatCategory        = trim($_GET['vat_category']                ?? $_POST['vat_category']              ?? '1');
$unit               = trim($_GET['unit']                        ?? $_POST['unit']                      ?? '');
$specialType        = trim($_GET['special_type']                ?? $_POST['special_type']              ?? '');
$feesWithVAT        = trim($_GET['fees_with_vat']               ?? $_POST['fees_with_vat']             ?? '');
$otherTaxesWithVAT  = trim($_GET['other_taxes_with_vat']        ?? $_POST['other_taxes_with_vat']      ?? '');

$newCategoryFlag     = !empty(($_GET['new_product_category']     ?? $_POST['new_product_category']     ?? ''));
$updateCategoryId    = trim($_GET['update_category_id']         ?? $_POST['update_category_id']       ?? '');
$categoryName        = trim($_GET['category_name']              ?? $_POST['category_name']            ?? '');

$companyProfileFlag  = !empty(($_GET['company_profile']           ?? $_POST['company_profile']           ?? ''));
$companyFromTaxis    = !empty(($_GET['company_from_taxis']        ?? $_POST['company_from_taxis']        ?? ''));

// New params: statistics, ledger, local payments, accounts
$statisticsFlag      = !empty(($_GET['statistics']               ?? $_POST['statistics']               ?? ''));
$statsPeriod         = trim($_GET['period']                      ?? $_POST['period']                   ?? 'month');
$ledgerFlag          = !empty(($_GET['ledger']                   ?? $_POST['ledger']                   ?? ''));
$listAccountsFlag    = !empty(($_GET['accounts']                 ?? $_POST['accounts']                 ?? ''));
$listPaymentsFlag    = !empty(($_GET['list_payments']            ?? $_POST['list_payments']            ?? ''));
$addPaymentFlag      = !empty(($_GET['add_payment']              ?? $_POST['add_payment']              ?? ''));
$deletePaymentId     = trim($_GET['delete_payment_id']           ?? $_POST['delete_payment_id']        ?? '');
$customerMetaGet     = !empty(($_GET['customer_meta']            ?? $_POST['customer_meta']            ?? ''));
$customerMetaSet     = !empty(($_GET['set_customer_meta']        ?? $_POST['set_customer_meta']        ?? ''));
$custDelivGet        = !empty(($_GET['cust_deliv']               ?? $_POST['cust_deliv']               ?? ''));
$custDelivSet        = !empty(($_GET['save_cust_deliv']          ?? $_POST['save_cust_deliv']          ?? ''));

// ----------------------------------------------------------------------------
// LOCAL-ONLY actions (no e-timologio login needed → fast)
// ----------------------------------------------------------------------------
if ($listAccountsFlag) {
    // Ο διαχειριστής εναλλάσσει κάθε εταιρεία· ο λογιστής μόνο όσες του έχουν
    // ανατεθεί· η επιχείρηση μόνο τις δικές της.
    $src = auth_visible_accounts($__user);
    $out = [];
    foreach ($src as $a) {
        $out[] = ['label' => $a['label'] ?: $a['vat'], 'vat' => (string)$a['vat']];
    }
    jsonResponse(['success' => true, 'active' => COMPANY_VAT, 'active_staff' => user_is_staff($__user), 'accounts' => $out]);
}

// Instant STATISTICS cache read (no AADE login). Statistics are cached exactly
// like every other dataset; served here — before the AADE login — so a cached
// read really is instant. Same code path offline (SQLite), thin-client and VPS
// (Postgres), because the cache lives in the bridge DB.
if ($statisticsFlag && !empty($_GET['stats_cached'] ?? $_POST['stats_cached'] ?? '')) {
    $c = cache_get(COMPANY_VAT, 'statistics:' . $statsPeriod);
    if ($c && is_array($c['rows'] ?? null) && !empty($c['rows'])) {
        $out = $c['rows'];
        $out['cached']    = true;
        $out['synced_at'] = $c['synced_at'];
        jsonResponse($out);
    }
    jsonResponse(['success' => true, 'cached' => false, 'period' => $statsPeriod,
        'breakdown' => [], 'total_count' => 0, 'total_value' => 0, 'synced_at' => '']);
}

// --- Ποιες εταιρείες οφείλουν ωριαίο έλεγχο ---------------------------------
// ΠΡΙΝ από κάθε σύνδεση στην ΑΑΔΕ, επίτηδες: η απάντηση είναι μια λίστα ΑΦΜ και
// κοστίζει μηδέν. Ο έλεγχος έτρεχε μόνο για την ΕΝΕΡΓΗ εταιρεία, δηλαδή για
// όποια έτυχε να είναι επιλεγμένη στην οθόνη — οι υπόλοιπες δεν ελέγχονταν
// ποτέ, όσο κι αν χτυπούσε το χρονόμετρο.
if (!empty($_GET['notify_due'] ?? $_POST['notify_due'] ?? '')) {
    $u = current_user();
    if (!$u) jsonError('Απαιτείται σύνδεση', 401);
    $mins = max(5, (int)($_GET['minutes'] ?? $_POST['minutes'] ?? 60));
    $due  = [];
    foreach (auth_visible_accounts($u) as $a) {
        $vat  = (string)$a['vat'];
        $last = (int)setting_get('notify.tick.' . $vat, '0');
        if (time() - $last >= $mins * 60) $due[] = $vat;
    }
    jsonResponse(['success' => true, 'due' => $due, 'minutes' => $mins]);
}

// Instant cache read (no AADE login) — UI renders from this immediately
$cachedKind = trim($_GET['cached'] ?? $_POST['cached'] ?? '');
if ($cachedKind !== '') {
    $c = cache_get(COMPANY_VAT, $cachedKind);
    if ($c) {
        // Η ηλικία υπολογίζεται ΕΔΩ και όχι στον browser: το `synced_at` είναι
        // UTC και στις δύο διαλέκτους, και μια λάθος ερμηνεία ζώνης ώρας θα
        // έκανε την κρυφή μνήμη να φαίνεται ώρες παλιά (ή ώρες από το μέλλον).
        $ts  = strtotime((string)$c['synced_at'] . ' UTC');
        $age = $ts ? max(0, time() - $ts) : null;
        jsonResponse(['success' => true, 'cached' => true, 'kind' => $cachedKind,
            'synced_at' => $c['synced_at'], 'age_seconds' => $age,
            'trusted' => cacheTrusted(COMPANY_VAT, $cachedKind, $c),
            'count' => count($c['rows']), 'rows' => $c['rows']]);
    }
    jsonResponse(['success' => true, 'cached' => false, 'kind' => $cachedKind, 'count' => 0, 'rows' => []]);
}

if ($addPaymentFlag) {
    $id = payment_add(COMPANY_VAT, [
        'customer_vat'  => trim($_GET['buyer_vat'] ?? $_POST['buyer_vat'] ?? $afm),
        'customer_code' => trim($_GET['customer_code'] ?? $_POST['customer_code'] ?? ''),
        'customer_name' => trim($_GET['customer_name'] ?? $_POST['customer_name'] ?? $name),
        'amount'        => (float)($_GET['pay_amount'] ?? $_POST['pay_amount'] ?? $amount),
        'method'        => (int)($_GET['pay_method'] ?? $_POST['pay_method'] ?? $payment),
        // Η μορφή της ημερομηνίας κανονικοποιείται μέσα στο payment_add — ένα
        // σημείο για κάθε καλούντα (χειροκίνητη καταχώρηση, extrait τράπεζας).
        'pay_date'      => trim($_GET['pay_date'] ?? $_POST['pay_date'] ?? ''),
        'bank'          => trim($_GET['pay_bank'] ?? $_POST['pay_bank'] ?? ''),
        'bank_account'  => trim($_GET['pay_bank_account'] ?? $_POST['pay_bank_account'] ?? ''),
        'mark'          => $mark,
        'notes'         => trim($_GET['pay_notes'] ?? $_POST['pay_notes'] ?? ''),
    ]);
    jsonResponse(['success' => true, 'payment_id' => $id]);
}

// Διόρθωση υπάρχουσας πληρωμής (λάθος ποσό ή ημερομηνία). Δεν το έχει το web:
// εκεί η μόνη διέξοδος είναι διαγραφή και νέα καταχώρηση, που αλλάζει το id.
if (!empty($_GET['update_payment'] ?? $_POST['update_payment'] ?? '')) {
    $pid = (int)($_GET['payment_id'] ?? $_POST['payment_id'] ?? 0);
    if ($pid <= 0) jsonError('Λείπει το payment_id');
    $ok = payment_update(COMPANY_VAT, $pid, [
        'customer_vat'  => trim($_GET['buyer_vat'] ?? $_POST['buyer_vat'] ?? $afm),
        'customer_name' => trim($_GET['customer_name'] ?? $_POST['customer_name'] ?? $name),
        'amount'        => (float)($_GET['pay_amount'] ?? $_POST['pay_amount'] ?? $amount),
        'method'        => (int)($_GET['pay_method'] ?? $_POST['pay_method'] ?? $payment),
        'pay_date'      => trim($_GET['pay_date'] ?? $_POST['pay_date'] ?? ''),
        'notes'         => trim($_GET['pay_notes'] ?? $_POST['pay_notes'] ?? ''),
    ]);
    if (!$ok) jsonError('Η πληρωμή δεν βρέθηκε σε αυτόν τον λογαριασμό');
    audit_log_add((int)$__user['id'], COMPANY_VAT, 'payment_update', ['payment_id' => $pid]);
    jsonResponse(['success' => true, 'payment_id' => $pid]);
}

if ($deletePaymentId !== '') {
    $ok = payment_delete(COMPANY_VAT, (int)$deletePaymentId);
    if ($ok) audit_log_add((int)$__user['id'], COMPANY_VAT, 'payment_delete', ['payment_id' => (int)$deletePaymentId]);
    jsonResponse(['success' => $ok, 'deleted' => $ok ? (int)$deletePaymentId : null]);
}

// --- Bank statement (extrait) import → local payments -----------------------
// STEP 1: parse an uploaded file into normalised transactions for the UI to
// review. The bank deposit amount is NOT tied to any balance — each row is a
// standalone candidate payment (partial / over-payment allowed).
if (!empty($_GET['bank_preview'] ?? $_POST['bank_preview'] ?? '')) {
    $b64  = (string)($_POST['file_b64'] ?? $_GET['file_b64'] ?? '');
    $raw  = $b64 !== '' ? (base64_decode($b64, true) ?: '') : '';
    if ($raw === '') jsonError('Λείπει το αρχείο (file_b64)');
    $fn   = trim($_POST['filename'] ?? $_GET['filename'] ?? '');
    $bank = trim($_POST['bank'] ?? $_GET['bank'] ?? '');
    // Ένα κατεστραμμένο ή μη υποστηριζόμενο αρχείο δεν πρέπει να γίνεται λευκή
    // οθόνη 500: ο χρήστης ανεβάζει ό,τι του δίνει η τράπεζα.
    try {
        $res = bank_parse($raw, $fn, $bank);
    } catch (\Throwable $e) {
        jsonError($e->getMessage());
    }
    // Attach the account's known customers so the UI can auto-suggest matches.
    $custCache = cache_get(COMPANY_VAT, 'customers');
    $customers = [];
    foreach (($custCache['rows'] ?? []) as $c) {
        $customers[] = [
            'vat'  => (string)($c['vat'] ?? $c['afm'] ?? $c['vatNumber'] ?? ''),
            'name' => (string)($c['name'] ?? $c['fullName'] ?? $c['customer_name'] ?? ''),
            'code' => (string)($c['code'] ?? $c['customer_code'] ?? ''),
        ];
    }
    // Ταίριασμα με τους ΔΙΚΟΥΣ ΣΟΥ λογαριασμούς (Ρυθμίσεις → 🏦): όταν το IBAN
    // του extrait είναι ένα από αυτούς, ξέρουμε την τράπεζα με βεβαιότητα και
    // με το όνομα που της έδωσες εσύ — όχι με ό,τι έτυχε να γράφει το αρχείο.
    $mine = bank_accounts_get(COMPANY_VAT);
    $res['my_accounts'] = $mine;
    $ibanIn = iban_normalize((string)($res['iban'] ?? ''));
    foreach ($mine as $a) {
        if ($ibanIn !== '' && $a['iban'] === $ibanIn) {
            $res['bank_label']  = $a['bank'] !== '' ? $a['bank'] : ($res['bank_label'] ?? '');
            $res['bank_source'] = 'settings';
            $res['matched']     = true;
            break;
        }
    }
    $res['success']   = true;
    $res['customers'] = $customers;
    jsonResponse($res);
}

// STEP 2: register the reviewed rows as local payments. `items` is a JSON array
// of {customer_vat, customer_name, customer_code, amount, pay_date, method,
// mark, notes}. We do NOT reconcile against invoices — amounts are stored as-is.
if (!empty($_GET['bank_import'] ?? $_POST['bank_import'] ?? '')) {
    $itemsRaw = $_POST['items'] ?? $_GET['items'] ?? '';
    $items = is_array($itemsRaw) ? $itemsRaw : json_decode((string)$itemsRaw, true);
    if (!is_array($items) || !$items) jsonError('Λείπουν εγγραφές (items)');
    if (count($items) > 500) jsonError('Πάρα πολλές εγγραφές (μέγιστο 500)');
    $results = []; $ok = 0; $failed = 0;
    foreach ($items as $it) {
        try {
            $id = payment_add(COMPANY_VAT, [
                'customer_vat'  => trim((string)($it['customer_vat']  ?? '')),
                'customer_code' => trim((string)($it['customer_code'] ?? '')),
                'customer_name' => trim((string)($it['customer_name'] ?? '')),
                'amount'        => (float)($it['amount'] ?? 0),
                'method'        => (int)($it['method'] ?? 1), // 1 = Επαγγ. Λογ. Πληρωμών (τράπεζα)
                'pay_date'      => trim((string)($it['pay_date'] ?? date('Y-m-d'))),
                // Πού μπήκαν τα χρήματα: με έναν λογαριασμό είναι περιττό, με
                // τρεις είναι η μόνη απάντηση στο «σε ποια τράπεζα ήρθε αυτό;».
                'bank'          => trim((string)($it['bank'] ?? '')),
                'bank_account'  => trim((string)($it['bank_account'] ?? '')),
                'mark'          => trim((string)($it['mark'] ?? '')),
                'notes'         => trim((string)($it['notes'] ?? '')),
            ]);
            $results[] = ['ok' => true, 'payment_id' => $id];
            $ok++;
        } catch (\Throwable $e) {
            $results[] = ['ok' => false, 'error' => $e->getMessage()];
            $failed++;
        }
    }
    jsonResponse(['success' => true, 'total' => count($items), 'ok' => $ok, 'failed' => $failed, 'results' => $results]);
}

if ($listPaymentsFlag) {
    $rows = payments_list(
        COMPANY_VAT,
        trim($_GET['buyer_vat'] ?? $_POST['buyer_vat'] ?? $afm),
        toDbDate(trim($_GET['issue_date_from'] ?? $_POST['issue_date_from'] ?? '')),
        toDbDate(trim($_GET['issue_date_to'] ?? $_POST['issue_date_to'] ?? ''))
    );
    jsonResponse(['success' => true, 'count' => count($rows), 'payments' => $rows]);
}

if ($customerMetaSet) {
    $cv = trim($_GET['buyer_vat'] ?? $_POST['buyer_vat'] ?? $afm);
    customer_meta_set(COMPANY_VAT, $cv, [
        'customer_name'   => trim($_GET['customer_name'] ?? $_POST['customer_name'] ?? ''),
        'opening_balance' => (float)($_GET['opening_balance'] ?? $_POST['opening_balance'] ?? 0),
        'notes'           => trim($_GET['cust_notes'] ?? $_POST['cust_notes'] ?? ''),
    ]);
    jsonResponse(['success' => true, 'meta' => customer_meta_get(COMPANY_VAT, $cv)]);
}

if ($customerMetaGet) {
    $cv = trim($_GET['buyer_vat'] ?? $_POST['buyer_vat'] ?? $afm);
    jsonResponse(['success' => true, 'meta' => customer_meta_get(COMPANY_VAT, $cv)]);
}

if ($custDelivGet) {
    $cv = trim($_GET['buyer_vat'] ?? $_POST['buyer_vat'] ?? $afm);
    jsonResponse(['success' => true, 'deliv' => customer_deliv_get(COMPANY_VAT, $cv)]);
}

if ($custDelivSet) {
    $cv = trim($_GET['buyer_vat'] ?? $_POST['buyer_vat'] ?? $afm);
    if ($cv === '') jsonError('Λείπει ο ΑΦΜ πελάτη');
    customer_deliv_set(COMPANY_VAT, $cv, [
        'branch'  => trim($_GET['deliv_branch'] ?? $_POST['deliv_branch'] ?? '0'),
        'street'  => trim($_GET['deliv_street'] ?? $_POST['deliv_street'] ?? ''),
        'number'  => trim($_GET['deliv_number'] ?? $_POST['deliv_number'] ?? ''),
        'city'    => trim($_GET['deliv_city']   ?? $_POST['deliv_city']   ?? ''),
        'zip'     => trim($_GET['deliv_zip']    ?? $_POST['deliv_zip']    ?? ''),
    ]);
    jsonResponse(['success' => true, 'deliv' => customer_deliv_get(COMPANY_VAT, $cv)]);
}

// cls_options is static per (invoice type, self) — serve from cache WITHOUT an
// AADE login when available. This makes the «Νέα κατηγορία με προτεινόμενο
// χαρακτηρισμό» flow (which asks for every invoice type) near-instant.
if (!empty($_GET['cls_options'] ?? $_POST['cls_options'] ?? '')) {
    $selfEarly = !empty($_GET['self'] ?? $_POST['self'] ?? '');
    $clsKey = 'clsopt:' . $type . ':' . ($selfEarly ? '1' : '0');
    $cHit = cache_get(COMPANY_VAT, $clsKey);
    if ($cHit && !empty($cHit['rows'])) jsonResponse($cHit['rows']);
}

// --- Λίστες που αλλάζουμε ΕΜΕΙΣ: η επόμενη ανανέωση πάει οπωσδήποτε στην ΑΑΔΕ ---
if (defined('COMPANY_VAT') && COMPANY_VAT !== '') {
    $__mut = [
        'customers'  => ['create_personal_customer', 'update_customer', 'delete_customer_code', 'delete_customer_vat', 'new_customer'],
        'products'   => ['new_product', 'update_product_code', 'delete_product_code'],
        'series'     => ['new_series', 'update_series_id', 'delete_series_id'],
        'deductions' => ['new_deduction', 'update_deduction_code', 'delete_deduction_code'],
        'prodcats'   => ['new_product_category', 'update_category_id', 'delete_product_category_id', 'save_category_cls'],
        'categories' => ['new_product_category', 'update_category_id', 'delete_product_category_id', 'save_category_cls'],
        'drafts'     => ['delete_temp_id'],
        'docs'       => ['credit_note', 'cancel_mark', 'delivery_note'],
    ];
    $__dirty = [];
    foreach ($__mut as $__kind => $__params) {
        foreach ($__params as $__p) {
            if (trim((string)($_GET[$__p] ?? $_POST[$__p] ?? '')) !== '') { $__dirty[] = $__kind; break; }
        }
    }
    if ($__dirty) {
        cacheMarkDirty(COMPANY_VAT, $__dirty);
        // Και ΜΕΤΑ την αλλαγή: μια ανανέωση που έτρεξε στο μεταξύ θα είχε
        // καθαρίσει το σημάδι πριν η αλλαγή φτάσει στην ΑΑΔΕ.
        $__dv = COMPANY_VAT;
        register_shutdown_function(static function () use ($__dv, $__dirty) { cacheMarkDirty($__dv, $__dirty); });
        // Ο πελάτης που αλλάζει ξαναδιαβάζεται ολόκληρος.
        if (in_array('customers', $__dirty, true)) {
            $__all = custDetailsAll(COMPANY_VAT);
            $__cv = trim((string)($_POST['update_customer_vat'] ?? $_GET['update_customer_vat'] ?? ''));
            $__cc = trim((string)($_POST['update_customer_code'] ?? $_GET['update_customer_code'] ?? ''));
            foreach (array_keys($__all) as $__k) {
                if (($__cv !== '' && substr((string)$__k, -10) === '|' . $__cv) || ($__cc !== '' && strpos((string)$__k, $__cc . '|') === 0)) {
                    unset($__all[$__k]);
                }
            }
            try { cache_set(COMPANY_VAT, 'custdetails', $__all); } catch (\Throwable $e) {}
        }
    }
}

// Ανανέωση λίστας που επιβεβαιώθηκε πρόσφατα: απάντηση από τη βάση, χωρίς σύνδεση.
$__syncFast = trim((string)($_GET['sync'] ?? $_POST['sync'] ?? ''));
if ($__syncFast !== '' && defined('COMPANY_VAT') && COMPANY_VAT !== ''
        && in_array($__syncFast, ['customers', 'products', 'series', 'deductions', 'categories', 'prodcats', 'invtypes', 'drafts'], true)
        && ($__syncFast !== 'drafts' || (trim((string)($_GET['save_date_from'] ?? $_POST['save_date_from'] ?? '')) === ''
                                         && trim((string)($_GET['save_date_to'] ?? $_POST['save_date_to'] ?? '')) === ''))
        && empty($_GET['force'] ?? $_POST['force'] ?? '') && empty($_GET['details'] ?? $_POST['details'] ?? '')
        && setting_get(cacheDirtyKey(COMPANY_VAT, $__syncFast)) === ''
        && !($__syncFast === 'customers' && setting_get('cache.pending.' . COMPANY_VAT . '.customers') !== '0')) {
    $__c = cache_get(COMPANY_VAT, $__syncFast);
    $__age = cacheAgeSeconds($__c);
    if ($__c && $__age !== null && $__age < SYNC_TRUST_SECONDS) {
        jsonResponse(['success' => true, 'kind' => $__syncFast, 'changed' => false, 'from_cache' => true,
            'count' => count($__c['rows']), 'prev_count' => count($__c['rows']), 'discovered' => 0,
            'age_seconds' => $__age, 'synced_at' => $__c['synced_at'], 'rows' => $__c['rows']]);
    }
}

// Λίστα παραστατικών διαστήματος από τη μνήμη, όταν αυτή είναι έμπιστη: η ίδια
// αναζήτηση στην ΑΑΔΕ κοστίζει σύνδεση + δευτερόλεπτα σε ΚΑΘΕ άνοιγμα της οθόνης.
if (!empty($_GET['search_invoices'] ?? $_POST['search_invoices'] ?? '') && defined('COMPANY_VAT') && COMPANY_VAT !== ''
        && empty($_GET['force'] ?? $_POST['force'] ?? '') && empty($_GET['names_only'] ?? $_POST['names_only'] ?? '')
        && trim((string)($_GET['mark'] ?? $_POST['mark'] ?? '')) === ''
        && trim((string)($_GET['series'] ?? $_POST['series'] ?? '')) === ''
        && trim((string)($_GET['buyer_vat'] ?? $_POST['buyer_vat'] ?? '')) === ''
        && trim((string)($_GET['search_invoice_type'] ?? $_POST['search_invoice_type'] ?? $_GET['invoice_type'] ?? $_POST['invoice_type'] ?? $_GET['type'] ?? $_POST['type'] ?? '')) === ''
        && in_array(trim((string)($_GET['invoice_status'] ?? $_POST['invoice_status'] ?? '')), ['', '0'], true)
        && empty($_GET['include_cancelled'] ?? $_POST['include_cancelled'] ?? '')) {
    $__c = cache_get(COMPANY_VAT, 'docs');
    $__r = $__c['rows'] ?? null;
    $__from = toSearchDate(trim((string)($_GET['issue_date_from'] ?? $_POST['issue_date_from'] ?? '')), date('01/m/Y'));
    $__to   = toSearchDate(trim((string)($_GET['issue_date_to'] ?? $_POST['issue_date_to'] ?? '')), date('d/m/Y'));
    if (is_array($__r) && ($__r['from'] ?? '') === $__from && ($__r['to'] ?? '') === $__to
            && is_array($__r['invoices'] ?? null) && cacheTrusted(COMPANY_VAT, 'docs', $__c)) {
        jsonResponse(['success' => true, 'from_cache' => true, 'count' => count($__r['invoices']),
            'issue_date_from' => $__from, 'issue_date_to' => $__to, 'invoices' => $__r['invoices'],
            'age_seconds' => cacheAgeSeconds($__c),
            // Επωνυμίες που δεν είχαν βρεθεί όταν γράφτηκε η μνήμη: το UI τις
            // ζητά στο παρασκήνιο (names_only), όπως και μετά από ζωντανή αναζήτηση.
            'names_pending' => count(array_filter($__r['invoices'], static fn($iv) =>
                empty($iv['counterpart_name']) && !in_array((string)($iv['buyer_vat'] ?? ''), ['', '000000000'], true)))]);
    }
}

// Κατηγορίες φόρων: σταθερός κατάλογος της ΑΑΔΕ — μία φορά τη μέρα αρκεί.
if (!empty($_GET['tax_categories'] ?? $_POST['tax_categories'] ?? '') && defined('COMPANY_VAT') && COMPANY_VAT !== '') {
    $__c = cache_get(COMPANY_VAT, 'taxcats');
    $__age = cacheAgeSeconds($__c);
    if ($__c && !empty($__c['rows']) && $__age !== null && $__age < 86400) jsonResponse($__c['rows']);
}

// Κατηγορίες ειδών (dropdown της φόρμας είδους).
if (!empty($_GET['list_product_categories'] ?? $_POST['list_product_categories'] ?? '') && defined('COMPANY_VAT') && COMPANY_VAT !== ''
        && empty($_GET['force'] ?? $_POST['force'] ?? '') && setting_get(cacheDirtyKey(COMPANY_VAT, 'prodcats')) === '') {
    $__c = cache_get(COMPANY_VAT, 'prodcats');
    $__age = cacheAgeSeconds($__c);
    if ($__c && $__age !== null && $__age < SYNC_TRUST_SECONDS) {
        jsonResponse(['success' => true, 'from_cache' => true, 'count' => count($__c['rows']),
                      'product_categories' => $__c['rows']]);
    }
}

// Στοιχεία ενός πελάτη από τη βάση (η φόρμα «Επεξεργασία πελάτη» ανοίγει γεμάτη).
if (!empty($_GET['customer_details'] ?? $_POST['customer_details'] ?? '') && defined('COMPANY_VAT') && COMPANY_VAT !== ''
        && empty($_GET['verify'] ?? $_POST['verify'] ?? '')) {
    $__det = custDetailsFind(COMPANY_VAT, trim((string)($_GET['buyer_vat'] ?? $_POST['buyer_vat'] ?? '')),
                             trim((string)($_GET['customer_code'] ?? $_POST['customer_code'] ?? '')));
    jsonResponse(['success' => true, 'cached' => (bool)$__det, 'details' => $__det ?: new \stdClass(),
        'stale' => !$__det || (time() - (int)($__det['fetched_at'] ?? 0)) > CUST_DETAILS_TTL]);
}

// Email πελάτη που ΗΔΗ ξέρουμε: καμία σύνδεση.
if (!empty($_GET['customer_email'] ?? $_POST['customer_email'] ?? '') && defined('COMPANY_VAT') && COMPANY_VAT !== '') {
    $__cv = trim((string)($_GET['buyer_vat'] ?? $_POST['buyer_vat'] ?? ''));
    if ($__cv !== '') {
        $__known = customer_contact_get(COMPANY_VAT, $__cv)['email'];
        if ($__known === '') { $__d = custDetailsFind(COMPANY_VAT, $__cv); $__known = (string)($__d['email'] ?? ''); }
        if ($__known !== '') jsonResponse(['success' => true, 'email' => $__known, 'from_cache' => true]);
    }
}

$ch = login();

// Serve e-timologio's own client-side PDF scripts through the bridge so the UI can
// render the exact AADE "Προεπισκόπηση" PDF. Whitelisted static assets only.
$jsAsset = trim($_GET['etimologio_js'] ?? '');
if ($jsAsset !== '') {
    $whitelist = [
        'font'         => '/js/print2pdf/font.js',
        'invoice2pdf'  => '/js/print2pdf/invoice2pdf.js',
        'dispatch2pdf' => '/js/print2pdf/dispatchNote2pdf.js',
    ];
    if (isset($whitelist[$jsAsset])) {
        $js = curlGet($ch, BASE_URL . $whitelist[$jsAsset]);
        curl_close($ch);
        header('Content-Type: application/javascript; charset=utf-8');
        header('Cache-Control: public, max-age=86400');
        echo $js;
        exit;
    }
    curl_close($ch);
    jsonError('Unknown asset');
}

if ($statisticsFlag) {
    // Statistics are cached like every other dataset. The cache is DB-backed
    // (app_cache), so the SAME code path caches locally offline (SQLite), for the
    // thin client and on the VPS (Postgres). A `stats_cached=1` read returns the
    // last snapshot instantly (no AADE round-trip); a live call refreshes it
    // (write-through) so the next cached read is current.
    $statsCacheKind = 'statistics:' . $statsPeriod;
    $result = getStatistics($ch, $statsPeriod);
    curl_close($ch);
    if (!empty($result['success'])) {
        cache_set(COMPANY_VAT, $statsCacheKind, $result);
        $m = cache_get(COMPANY_VAT, $statsCacheKind);
        $result['synced_at'] = $m['synced_at'] ?? '';
        $result['cached']    = false;
    }
    jsonResponse($result);
}

// Preview PDF of an EXISTING draft by its tempInvoiceId — used by the Πρόχειρα list so
// the user can pull up the real AADE preview of a saved draft WITHOUT creating a new one.
// PrintPreviewInvoice2PdfNew renders straight from the persisted draft when given only
// its tempInvoiceId (the server already holds the full model).
// `preview_temp` = the ENCRYPTED tempInvoiceId token (from the draft row's edit link). For
// convenience a raw 36-char GUID is also accepted and resolved to its enc token. UNIVERSAL:
// works for ANY draft, including ones created directly in e-timologio.
$previewTempId = trim($_GET['preview_temp'] ?? $_POST['preview_temp'] ?? '');
if ($previewTempId !== '') {
    $encId = $previewTempId;
    if (preg_match('/^[0-9a-f]{8}-[0-9a-f]{4}-/i', $previewTempId)) {   // a raw GUID → find its enc token
        $lst = searchTempInvoices($ch);
        foreach (($lst['temp_invoices'] ?? []) as $ti) {
            if (($ti['temp_id'] ?? '') === $previewTempId) { $encId = $ti['enc_id'] ?? ''; break; }
        }
    }
    $result = previewTempInvoice($ch, $encId);
    $result['temp_id'] = $previewTempId;
    curl_close($ch);
    jsonResponse($result);
}

// Background sync — fetch fresh, compare snapshot hash, update cache, report change.
// Ζει σε συνάρτηση ώστε το `sync_all` (scheduler στον server) να ανανεώνει ΟΛΑ
// τα είδη με ΜΙΑ σύνδεση στην ΑΑΔΕ αντί για μία ανά είδος.
function runSyncKind(\CurlHandle $ch, string $syncKind, array $ctx): array {
    $issueDateFrom = (string)($ctx['issue_date_from'] ?? '');
    $issueDateTo   = (string)($ctx['issue_date_to'] ?? '');
    $saveDateFrom  = (string)($ctx['save_date_from'] ?? '');
    $saveDateTo    = (string)($ctx['save_date_to'] ?? '');
    $r = null;
    $prev = cache_get(COMPANY_VAT, $syncKind);
    $rows = [];
    $detailsPending = null;
    if ($syncKind === 'customers') {
        $r = listCustomers($ch, '', '', '', true, 1000, 20); $rows = $r['customers'] ?? [];
        if (!empty($r['success'])) {
            // Ο πρώτος γύρος σύντομος (ο πίνακας περιμένει)· οι επόμενοι, που
            // ζητά η σελίδα στο παρασκήνιο, με περισσότερο χρόνο.
            $detailsPending = enrichCustomerDetails($ch, $rows,
                !empty($ctx['details']) ? 20.0 : 6.0);
            setting_set('cache.pending.' . COMPANY_VAT . '.customers', (string)$detailsPending);
        } else {
            foreach ($rows as &$__r) unset($__r['view_url']);
            unset($__r);
        }
    } elseif ($syncKind === 'prodcats') {
        $r = listProductCategories($ch); $rows = $r['product_categories'] ?? [];
    } elseif ($syncKind === 'products') {
        $r = listProducts($ch); $rows = $r['products'] ?? [];
    } elseif ($syncKind === 'invoices') {
        $r = searchInvoices($ch, $issueDateFrom, $issueDateTo, '', '', '', '', '0'); $rows = $r['invoices'] ?? [];
    } elseif ($syncKind === 'series') {
        $r = listSeries($ch); $rows = $r['series'] ?? [];
    } elseif ($syncKind === 'deductions') {
        $r = listDeductions($ch); $rows = $r['deductions'] ?? [];
    } elseif ($syncKind === 'categories') {
        $r = listCategoryClassifications($ch); $rows = $r['categories'] ?? [];
    } elseif ($syncKind === 'drafts') {
        $r = searchTempInvoices($ch, $saveDateFrom, $saveDateTo, '', '', ''); $rows = $r['temp_invoices'] ?? [];
    } elseif ($syncKind === 'statistics') {
        // Refresh all three period snapshots in one pass so the cached reads
        // (statistics:month|preMonth|year) are all current.
        $rows = [];
        foreach (['month', 'preMonth', 'year'] as $sp) {
            $s = getStatistics($ch, $sp);
            if (!empty($s['success'])) {
                cache_set(COMPANY_VAT, 'statistics:' . $sp, $s);
                $rows[] = ['period' => $sp, 'total_count' => $s['total_count'], 'total_value' => $s['total_value']];
            }
        }
    } elseif ($syncKind === 'newdocs') {
        // «Τι νέο έχει η ΑΑΔΕ»: ο τρέχων μήνας. Ξεχωριστό είδος (και ξεχωριστή
        // cache) από το `invoices`, γιατί εκείνο κρατά ΟΛΟ το έτος για την οθόνη
        // Παραστατικά — αν μοιράζονταν κλειδί, κάθε έλεγχος θα «κούρευε» τη
        // λίστα σε έναν μήνα και ο επόμενος θα έβλεπε ολόκληρο το έτος ως νέο.
        $r = searchInvoices($ch, $issueDateFrom, $issueDateTo, '', '', '', '', '0');
        $found = $r['invoices'] ?? [];
        // Στην cache μένουν μόνο τα αναγνωριστικά: αυτό συγκρίνεται.
        $rows = array_map(static fn($i) => [
            'mark'   => (string)($i['mark'] ?? ''),
            'series' => (string)($i['series'] ?? ''),
            'aa'     => (string)($i['aa'] ?? ''),
        ], $found);
    } elseif ($syncKind === 'invtypes') {
        // invoice types with code/name split out (same shape the UI expects)
        $rows = getClassificationInvoiceTypes($ch);
        foreach ($rows as &$t) {
            if (preg_match('/^\s*([\d.]+)\s*-\s*(.+)$/u', $t['label'], $m)) { $t['code'] = $m[1]; $t['name'] = trim($m[2]); }
            else { $t['code'] = ''; $t['name'] = $t['label']; }
        }
        unset($t);
    } else {
        return ['success' => false, 'error' => 'Unknown sync kind: ' . $syncKind];
    }
    // Αποτυχία της ΑΑΔΕ ΔΕΝ γράφεται στη μνήμη. Πριν, ένα `success:false` (π.χ.
    // λήξη συνεδρίας στη μέση) αποθηκευόταν ως «άδεια λίστα» με φρέσκια σφραγίδα
    // — και για τα επόμενα λεπτά κάθε οθόνη έβλεπε μηδέν πελάτες/είδη.
    if (is_array($r) && array_key_exists('success', $r) && $r['success'] === false) {
        return ['success' => false, 'kind' => $syncKind, 'error' => (string)($r['error'] ?? 'Η ΑΑΔΕ δεν απάντησε σωστά')];
    }
    // --- Ο ΕΛΕΓΧΟΣ: τι εμφανίστηκε στην ΑΑΔΕ που δεν το ξέραμε ---------------
    // Οι ειδοποιήσεις δεν έρχονται μόνο από εκδόσεις που έγιναν ΕΔΩ: κάθε φορά
    // που η εφαρμογή συγχρονίζεται (δηλαδή κάθε φορά που βρίσκει internet),
    // συγκρίνει την αποθηκευμένη cache με ό,τι δείχνει η πλατφόρμα και γράφει
    // ειδοποίηση για κάθε ΝΕΟ παραστατικό — π.χ. εκδόθηκε από άλλον υπολογιστή,
    // από τον λογιστή, ή απευθείας στο e-Τιμολόγιο της ΑΑΔΕ.
    //
    // ΜΟΝΟ όταν υπάρχει προηγούμενη cache: στον πρώτο συγχρονισμό τα «νέα» είναι
    // ολόκληρο το έτος, και η καμπάνα θα γέμιζε με εκατοντάδες παλιές εγγραφές.
    $discovered = 0;
    $found_new  = [];
    if ($syncKind === 'newdocs' && $prev) {
        $known = [];
        foreach (($prev['rows'] ?? []) as $pr) {
            $pm = (string)($pr['mark'] ?? '');
            if ($pm !== '') $known[$pm] = true;
        }
        // Επωνυμίες από την cache πελατών: η γραμμή της αναζήτησης δίνει μόνο ΑΦΜ.
        $custNames = [];
        $cc = cache_get(COMPANY_VAT, 'customers');
        foreach (($cc['rows'] ?? []) as $c) {
            $cv = (string)($c['vat'] ?? $c['customer_vat'] ?? '');
            if ($cv !== '') $custNames[$cv] = (string)($c['name'] ?? $c['customer_name'] ?? '');
        }
        // ΠΟΙΑ ΕΒΓΑΛΕ Η ΙΔΙΑ Η ΕΦΑΡΜΟΓΗ. Το ημερολόγιο ενεργειών δεν σβήνεται
        // από κανένα κουμπί, σε αντίθεση με τις ειδοποιήσεις: μια σβησμένη
        // ειδοποίηση έκανε το παραστατικό να ξαναφαίνεται «άγνωστο» και έστελνε
        // δεύτερο email για την ίδια έκδοση.
        $mine = issuedMarksFor(COMPANY_VAT);
        foreach ($found as $inv) {
            $mk = (string)($inv['mark'] ?? '');
            if ($mk === '' || isset($known[$mk]) || isset($mine[$mk])) continue;
            // Ό,τι εκδόθηκε από την εφαρμογή έχει ήδη ειδοποίηση με το ίδιο ΜΑΡΚ.
            if (notification_exists(COMPANY_VAT, $mk)) {
                // Περνώντας από δίπλα, διορθώνουμε ό,τι γράφτηκε με το παλιό,
                // χαλασμένο parse — αλλιώς το λάθος ποσό μένει για πάντα.
                notification_fix_amount(COMPANY_VAT, $mk, parseMoney((string)($inv['total'] ?? '0')));
                continue;
            }
            $bv = trim((string)($inv['buyer_vat'] ?? ''));
            notification_add(COMPANY_VAT, [
                'actor_user_id' => 0,
                'actor_email'   => '',
                'actor_name'    => 'Έλεγχος ΑΑΔΕ',
                'doc_type'      => (string)($inv['type'] ?? ''),
                'doc_label'     => 'Νέο παραστατικό στην ΑΑΔΕ',
                'series'        => (string)($inv['series'] ?? ''),
                'aa'            => (string)($inv['aa'] ?? ''),
                'mark'          => $mk,
                'buyer_vat'     => $bv,
                'buyer_name'    => $custNames[$bv] ?? '',
                // ΟΧΙ χειροκίνητο str_replace: το «12.100,00» γινόταν
                // «12.100.00» και η PHP το διάβαζε 12.1. Ένας parser για όλους.
                'amount_total'  => parseMoney((string)($inv['total'] ?? '0')),
                'source'        => 'aade',
            ]);
            // Όριο ανά σάρωση: μια εβδομάδα εκτός σύνδεσης δεν πρέπει να ρίξει
            // 300 ειδοποιήσεις μαζί (και 300 INSERT σε ένα request).
            $found_new[] = $inv;
            if (++$discovered >= 25) break;
        }
        // ΤΟ EMAIL ΦΕΥΓΕΙ ΜΙΑ ΦΟΡΑ ΑΝΑ ΣΑΡΩΣΗ, όχι ανά παραστατικό: πέντε νέα
        // τιμολόγια είναι ένα μήνυμα με πέντε γραμμές, όχι πέντε μηνύματα.
        if ($found_new) {
            try { notifyAadeDiscoveryEmail(COMPANY_VAT, $found_new); } catch (\Throwable $e) {}
        }
        // ΚΙΝΗΣΗ ΕΞΩ ΑΠΟ ΕΜΑΣ: κάποιος εξέδωσε απευθείας στην ΑΑΔΕ. Η λίστα
        // παραστατικών δεν ισχύει, και αν ο αγοραστής είναι άγνωστος στη μνήμη
        // πελατών, κάποιος καταχώρησε και πελάτη — ξαναρωτάμε και αυτούς.
        if ($found_new) {
            $__dirty = ['docs'];
            foreach ($found_new as $__fi) {
                $__bv = trim((string)($__fi['buyer_vat'] ?? ''));
                if ($__bv !== '' && !isset($custNames[$__bv])) { $__dirty[] = 'customers'; break; }
            }
            cacheMarkDirty(COMPANY_VAT, $__dirty);
        }
    }
    // Η σφραγίδα του ωριαίου ελέγχου. Μπαίνει και όταν δεν βρέθηκε τίποτα:
    // «έλεγξα και δεν υπήρχε τίποτα» είναι εξίσου ολοκληρωμένος έλεγχος.
    if ($syncKind === 'newdocs') setting_set('notify.tick.' . COMPANY_VAT, (string)time());

    $newHash  = md5(json_encode($rows, JSON_UNESCAPED_UNICODE));
    $changed  = !$prev || $prev['hash'] !== $newHash;
    // ΠΑΝΤΑ εγγραφή: ακόμη κι όταν δεν άλλαξε τίποτα, ανανεώνεται η σφραγίδα
    // «επιβεβαιώθηκε», πάνω στην οποία απαντούν οι επόμενες ανανεώσεις χωρίς σύνδεση.
    cache_set(COMPANY_VAT, $syncKind, $rows);
    try { setting_set(cacheDirtyKey(COMPANY_VAT, $syncKind), ''); } catch (\Throwable $e) {}
    $meta = cache_get(COMPANY_VAT, $syncKind);
    return (['success' => true, 'kind' => $syncKind, 'changed' => $changed,
        'count' => count($rows), 'prev_count' => $prev ? count($prev['rows']) : 0,
        'discovered' => $discovered, 'details_pending' => $detailsPending,
        'synced_at' => $meta['synced_at'] ?? '', 'rows' => $rows]);
}

$__syncCtx = ['issue_date_from' => $issueDateFrom, 'issue_date_to' => $issueDateTo,
              'save_date_from' => $saveDateFrom, 'save_date_to' => $saveDateTo,
              'details' => !empty($_GET['details'] ?? $_POST['details'] ?? '')];

// Όλα τα είδη μαζί, όσα δεν είναι πια έμπιστα (ή `force`). Το καλεί ο
// scheduler του server στο παρασκήνιο — δες scheduler.php.
if (!empty($_GET['sync_all'] ?? $_POST['sync_all'] ?? '')) {
    $__force = !empty($_GET['force'] ?? $_POST['force'] ?? '');
    $__out = [];
    foreach (BG_SYNC_KINDS as $__k) {
        if (!$__force && $__k !== 'newdocs' && cacheTrusted(COMPANY_VAT, $__k)
                && cacheAgeSeconds(cache_get(COMPANY_VAT, $__k)) < SYNC_TRUST_SECONDS / 2) { $__out[$__k] = 'fresh'; continue; }
        try {
            $__r = runSyncKind($ch, $__k, ['details' => $__k === 'customers'] + $__syncCtx);
            $__out[$__k] = !empty($__r['success']) ? ($__r['changed'] ? 'changed' : 'same') : ('error: ' . ($__r['error'] ?? ''));
        } catch (\Throwable $e) { $__out[$__k] = 'error: ' . $e->getMessage(); }
    }
    curl_close($ch);
    jsonResponse(['success' => true, 'kinds' => $__out]);
}

$syncKind = trim($_GET['sync'] ?? $_POST['sync'] ?? '');
if ($syncKind !== '') {
    $__r = runSyncKind($ch, $syncKind, $__syncCtx);
    curl_close($ch);
    if (empty($__r['success'])) jsonError((string)($__r['error'] ?? 'sync failed'));
    jsonResponse($__r);
}

if ($ledgerFlag) {
    $cv = trim($_GET['buyer_vat'] ?? $_POST['buyer_vat'] ?? $afm);
    // Ο ιδιώτης δεν έχει ΑΦΜ. Ταυτοποιείται από τον κωδικό πελάτη, με πρόθεμα
    // «#» ώστε το ίδιο κλειδί να κρατά και τις τοπικές πληρωμές του.
    $cc = trim((string)($_GET['customer_code'] ?? $_POST['customer_code'] ?? ''));
    if ($cv === '' && $cc !== '') $cv = '#' . $cc;
    if ($cv === '') { curl_close($ch); jsonError('Missing buyer_vat for ledger'); }
    $result = buildLedger($ch, $cv, $issueDateFrom, $issueDateTo);
    curl_close($ch);
    jsonResponse($result);
}

// Credit note / cancellation by original MARK
$creditNoteFlag = !empty(($_GET['credit_note'] ?? $_POST['credit_note'] ?? ''));
$cancelMark     = trim($_GET['cancel_mark'] ?? $_POST['cancel_mark'] ?? $_GET['credit_for_mark'] ?? $_POST['credit_for_mark'] ?? '');
$creditReason   = trim($_GET['reason'] ?? $_POST['reason'] ?? '');
if ($creditNoteFlag || $cancelMark !== '') {
    if ($cancelMark === '') { curl_close($ch); jsonError('Λείπει το cancel_mark (ΜΑΡΚ αρχικού παραστατικού)'); }
    $result = createCreditNote($ch, $cancelMark, $live, $creditReason, $descr, $amount, $previewFlag, $issueLang, $reuseTempId);
    curl_close($ch);
    if ($live && !$previewFlag) notifyIssue($result, ['doc_type' => (string)($result['type'] ?? '50'), 'doc_label' => 'Πιστωτικό / Ακύρωση', 'buyer_vat' => $afm, 'buyer_name' => $name]);
    jsonResponse($result);
}

// Classifications (χαρακτηρισμοί) for a product within an invoice type
if (!empty($_GET['classifications'] ?? $_POST['classifications'] ?? '')) {
    $prod = trim($_GET['product'] ?? $_POST['product'] ?? $descr);
    $result = getInvoiceClassifications($ch, $prod, $type);
    curl_close($ch);
    jsonResponse($result);
}

// Pure Taxisnet name lookup by VAT (no customer creation) — used by admin onboarding
// and anywhere we just need the registered company/customer name for an ΑΦΜ.
if (!empty($_GET['taxis_name'] ?? $_POST['taxis_name'] ?? '')) {
    $vat = preg_replace('/\D/', '', $_GET['vat'] ?? $_POST['vat'] ?? '');
    if (!preg_match('/^\d{9}$/', $vat)) { curl_close($ch); jsonError('Μη έγκυρο ΑΦΜ (9 ψηφία)'); }
    $info = getFromTaxisnet($ch, $vat);
    curl_close($ch);
    if (!$info || $info['name'] === '') jsonError('Δεν βρέθηκε επωνυμία για το ΑΦΜ ' . $vat, 404);
    jsonResponse(['success' => true, 'vat' => $vat] + $info);
}

// Invoice taxes / withholdings / fees category lists (Νέος Φόρος)
if (!empty($_GET['tax_categories'] ?? $_POST['tax_categories'] ?? '')) {
    $result = getTaxCategories($ch);
    if (is_array($result) && !empty($result) && ($result['success'] ?? true) !== false && defined('COMPANY_VAT')) {
        try { cache_set(COMPANY_VAT, 'taxcats', $result); } catch (\Throwable $e) {}
    }
    curl_close($ch);
    jsonResponse($result);
}

// Στοιχεία ενός πελάτη, ΖΩΝΤΑΝΑ από την ΑΑΔΕ (επιβεβαίωση της μνήμης).
if (!empty($_GET['customer_details'] ?? $_POST['customer_details'] ?? '')) {
    $cv = trim((string)($_GET['buyer_vat'] ?? $_POST['buyer_vat'] ?? ''));
    $cc = trim((string)($_GET['customer_code'] ?? $_POST['customer_code'] ?? ''));
    $loc = findCustomerViewUrl($ch, $cv, $cc);
    $det = !empty($loc['view_url']) ? customerDetailsFromView($ch, (string)$loc['view_url']) : null;
    curl_close($ch);
    if ($det === null) jsonError('Δεν βρέθηκε ο πελάτης στην ΑΑΔΕ', 404);
    $all = custDetailsAll(COMPANY_VAT);
    $code = $cc !== '' ? $cc : (string)($loc['customer_code'] ?? '');
    $key = custDetailsKey($code, $cv);
    // Αν ο κωδικός δεν ήρθε, κρατάμε το κλειδί που ήδη υπάρχει για αυτό το ΑΦΜ.
    if ($code === '' && $cv !== '') {
        foreach (array_keys($all) as $k) { if (substr((string)$k, -10) === '|' . $cv) { $key = (string)$k; break; } }
    }
    $all[$key] = $det;
    try { cache_set(COMPANY_VAT, 'custdetails', $all); } catch (\Throwable $e) {}
    jsonResponse(['success' => true, 'cached' => false, 'details' => $det, 'stale' => false]);
}

// Invoice-type catalogue (numeric value + dotted code + full label) for the UI.
if (!empty($_GET['invoice_types'] ?? $_POST['invoice_types'] ?? '')) {
    $types = getClassificationInvoiceTypes($ch);
    foreach ($types as &$t) {
        // labels look like "2.1 - Τιμολόγιο Παροχής Υπηρεσιών"
        if (preg_match('/^\s*([\d.]+)\s*-\s*(.+)$/u', $t['label'], $m)) {
            $t['code'] = $m[1];
            $t['name'] = trim($m[2]);
        } else { $t['code'] = ''; $t['name'] = $t['label']; }
    }
    unset($t);
    curl_close($ch);
    jsonResponse(['success' => true, 'invoice_types' => $types]);
}

// Allowed classification categories + codes for an invoice type (dropdown source)
if (!empty($_GET['cls_options'] ?? $_POST['cls_options'] ?? '')) {
    $selfP  = !empty($_GET['self'] ?? $_POST['self'] ?? '');
    $result = getClassificationOptions($ch, $type, $selfP);
    curl_close($ch);
    // Cache the static result so future requests skip the AADE round-trip.
    if (!empty($result['success'])) cache_set(COMPANY_VAT, 'clsopt:' . $type . ':' . ($selfP ? '1' : '0'), $result);
    jsonResponse($result);
}

// Category-level classifications — list categories + their χαρακτηρισμοί + type list
if (!empty($_GET['category_cls'] ?? $_POST['category_cls'] ?? '')) {
    $result = listCategoryClassifications($ch);
    $result['invoice_types'] = getClassificationInvoiceTypes($ch);
    curl_close($ch);
    jsonResponse($result);
}

// Save category-level classifications (create or update a product category)
if (!empty($_GET['save_category_cls'] ?? $_POST['save_category_cls'] ?? '')) {
    $catId   = trim($_GET['category_id'] ?? $_POST['category_id'] ?? '');
    $catName = trim($_GET['category_name'] ?? $_POST['category_name'] ?? '');
    $clsJson = trim($_GET['cls'] ?? $_POST['cls'] ?? '');
    $clsArr  = json_decode($clsJson, true);
    if (!is_array($clsArr)) $clsArr = [];
    $result = saveCategoryClassifications($ch, $catId, $catName, $clsArr);
    curl_close($ch);
    jsonResponse($result);
}

// ---- MASS / BULK ISSUANCE (μαζική έκδοση) ---------------------------------
// `?bulk_issue=1` with `items=<JSON array>`; each item is one document:
//   {afm,name,address,city,zip,country,branch, type, series, payment, issue_lang,
//    notes, lines:[{code,qty,price[,disc,discType,rate,cat]}], taxes:[...]}
// Modes: default = DRAFT (savetempinvoice, nothing submitted); `live=1` = real issue
// (each gets a MARK). Returns a per-item result array so a partial batch is transparent.
if (!empty($_GET['bulk_issue'] ?? $_POST['bulk_issue'] ?? '')) {
    $itemsJson = trim($_POST['items'] ?? $_GET['items'] ?? '');
    $items = json_decode($itemsJson, true);
    if (!is_array($items) || empty($items)) { curl_close($ch); jsonError('Άκυρη ή κενή λίστα (items)'); }
    if (count($items) > 200) { curl_close($ch); jsonError('Πολλά παραστατικά σε μία παρτίδα (μέγιστο 200)'); }
    $bulkLive = !empty($_GET['live'] ?? $_POST['live'] ?? '');
    $results = [];
    $okCount = 0;
    foreach (array_values($items) as $idx => $it) {
        if (!is_array($it)) { $results[] = ['index' => $idx, 'success' => false, 'error' => 'Άκυρη γραμμή']; continue; }
        $bAfm    = trim((string)($it['afm'] ?? ''));
        $bType   = trim((string)($it['type'] ?? '58'));
        $bSeries = trim((string)($it['series'] ?? ''));
        $bPay    = (int)($it['payment'] ?? 3);
        $bName   = trim((string)($it['name'] ?? ''));
        $bLines  = is_array($it['lines'] ?? null) ? $it['lines'] : [];
        $bTaxes  = is_array($it['taxes'] ?? null) ? $it['taxes'] : [];
        $bLang   = (($it['issue_lang'] ?? 'el') === 'en') ? 'en' : 'el';
        $bNotes  = trim((string)($it['notes'] ?? ''));
        if (empty($bLines)) { $results[] = ['index' => $idx, 'afm' => $bAfm, 'success' => false, 'error' => 'Καμία γραμμή είδους']; continue; }
        if ($bSeries === '') { $results[] = ['index' => $idx, 'afm' => $bAfm, 'success' => false, 'error' => 'Λείπει η σειρά']; continue; }
        // Οι σημαίες είναι ανά παραστατικό: χωρίς μηδενισμό, μια διόρθωση
        // επωνυμίας του πρώτου «κολλούσε» σε όλα τα επόμενα της παρτίδας.
        unset($GLOBALS['__nameCorrected'], $GLOBALS['__addressDropped']);
        // Auto find/create the customer (GR ΑΦΜ) so the counterpart resolves.
        if ($bAfm !== '' && preg_match('/^\d{9}$/', $bAfm)) {
            $cust = findOrCreateCustomer($ch, $bAfm);
            if (!$cust['success']) { $results[] = ['index' => $idx, 'afm' => $bAfm, 'success' => false, 'error' => $cust['error'] ?? 'Αποτυχία πελάτη']; continue; }
        }
        $r = createInvoice(
            $ch, 0, $bType, $bPay, ($bNotes !== '' ? $bNotes : 'ΥΠ001'), '',
            $bAfm, $bName, trim((string)($it['address'] ?? '')), trim((string)($it['city'] ?? '')),
            trim((string)($it['zip'] ?? '')), trim((string)($it['country'] ?? 'GR')), trim((string)($it['branch'] ?? '0')),
            0, 0.0, $bulkLive, '', $bNotes, -1.0, 0, [], $bLines, $bSeries, $bTaxes, false, $bLang
        );
        $bName = annotateNameCorrection($r, $bName);
        $row = [
            'index'        => $idx,
            'afm'          => $bAfm,
            'name'         => $bName,
            'warning'      => $r['warning'] ?? '',
            'type'         => $bType,
            'success'      => (bool)($r['success'] ?? false),
            'amount_total' => $r['amount_total'] ?? null,
        ];
        if ($r['success'] ?? false) {
            $okCount++;
            if ($bulkLive) {
                $row['mark'] = $r['mark'] ?? ''; $row['aa'] = $r['aa'] ?? '';
                notifyIssue($r, ['doc_type' => $bType, 'series' => $bSeries, 'buyer_vat' => $bAfm, 'buyer_name' => $bName, 'source' => 'bulk']);
            }
            else { $row['temp_id'] = $r['temp_id'] ?? ''; }
        } else {
            $row['error'] = $r['error'] ?? 'Άγνωστο σφάλμα';
        }
        $results[] = $row;
    }
    curl_close($ch);
    if ($okCount > 0) cacheMarkDirty(COMPANY_VAT, $bulkLive ? ['docs', 'newdocs'] : ['drafts']);
    jsonResponse([
        'success' => true,
        'live'    => $bulkLive,
        'total'   => count($results),
        'ok'      => $okCount,
        'failed'  => count($results) - $okCount,
        'results' => $results,
    ]);
}

// Delivery / return note (δελτίο αποστολής / επιστροφής)
if (!empty($_GET['delivery_note'] ?? $_POST['delivery_note'] ?? '')) {
    $delivery = [
        'movePurpose'    => trim($_GET['move_purpose'] ?? $_POST['move_purpose'] ?? '1'),
        'vehicleNumber'  => trim($_GET['vehicle'] ?? $_POST['vehicle'] ?? ''),
        'dispatchDate'   => trim($_GET['dispatch_date'] ?? $_POST['dispatch_date'] ?? ''),
        'dispatchTime'   => trim($_GET['dispatch_time'] ?? $_POST['dispatch_time'] ?? ''),
        'reverse'        => !empty($_GET['reverse'] ?? $_POST['reverse'] ?? ''),
        'load_street'    => trim($_GET['load_street'] ?? $_POST['load_street'] ?? ''),
        'load_number'    => trim($_GET['load_number'] ?? $_POST['load_number'] ?? ''),
        'load_zip'       => trim($_GET['load_zip'] ?? $_POST['load_zip'] ?? ''),
        'load_city'      => trim($_GET['load_city'] ?? $_POST['load_city'] ?? ''),
        'deliv_street'   => trim($_GET['deliv_street'] ?? $_POST['deliv_street'] ?? ''),
        'deliv_number'   => trim($_GET['deliv_number'] ?? $_POST['deliv_number'] ?? ''),
        'deliv_zip'      => trim($_GET['deliv_zip'] ?? $_POST['deliv_zip'] ?? ''),
        'deliv_city'     => trim($_GET['deliv_city'] ?? $_POST['deliv_city'] ?? ''),
        'load_branch'    => trim($_GET['load_branch'] ?? $_POST['load_branch'] ?? '0'),
        'deliv_branch'   => trim($_GET['deliv_branch'] ?? $_POST['deliv_branch'] ?? '0'),
    ];
    // Delivery-note type: 503=9.3 (default), 504=9.1 correlated, 505=9.2
    $dnType = trim($_GET['dn_type'] ?? $_POST['dn_type'] ?? '503');
    $dnSeries = trim($_GET['dn_series'] ?? $_POST['dn_series'] ?? '');

    // The δελτίο UI collects the customer only by ΑΦΜ/name and the loading/delivery
    // places — it does NOT carry the customer's registered seat address. AADE, though,
    // requires a full counterpart address (street/city/Τ.Κ.) on delivery notes. When
    // it's missing, fall back to the delivery place (the goods' destination), which the
    // user already supplies and which we validate below.
    if ($address === '' && ($delivery['deliv_street'] ?? '') !== '') $address = $delivery['deliv_street'];
    if ($city === ''    && ($delivery['deliv_city']   ?? '') !== '') $city    = $delivery['deliv_city'];
    if ($zip === ''     && ($delivery['deliv_zip']    ?? '') !== '') $zip     = $delivery['deliv_zip'];

    // Mandatory fields for δελτίο διακίνησης, per AADE's own newinvoice validation
    // (captured live from the e-timologio form). Missing any of these makes
    // PrintPreview/issue fail with a generic «Αδυναμία προεπισκόπησης» — so we
    // check them up front and return the specific, actionable message instead.
    $dnMissing = [];
    if ($dnSeries === '') {
        // 'A' is NOT a valid fallback: every delivery type needs its OWN registered
        // series (e.g. a 503 series). An unregistered series → generic reject.
        $dnMissing[] = 'Σειρά παραστατικού (δημιουργήστε μία σειρά για δελτίο αποστολής στις Ρυθμίσεις → Σειρές)';
    }
    if ($afm === '' || !preg_match('/^\d{9}$/', $afm)) $dnMissing[] = 'ΑΦΜ πελάτη (υποχρεωτικό στα δελτία διακίνησης)';
    if ($address === '') $dnMissing[] = 'Διεύθυνση πελάτη';
    if ($city === '')    $dnMissing[] = 'Πόλη πελάτη';
    if ($zip === '')     $dnMissing[] = 'Τ.Κ. πελάτη';
    if (($delivery['load_zip'] ?? '') === '')    $dnMissing[] = 'Τ.Κ. τόπου φόρτωσης';
    if (($delivery['deliv_number'] ?? '') === '') $dnMissing[] = 'Αριθμός τόπου παράδοσης';
    if (($delivery['deliv_zip'] ?? '') === '')    $dnMissing[] = 'Τ.Κ. τόπου παράδοσης';
    if (!empty($dnMissing)) {
        curl_close($ch);
        jsonResponse([
            'success' => false,
            'error'   => 'Απαιτούνται τα ακόλουθα για το δελτίο διακίνησης: ' . implode(' · ', $dnMissing),
            'missing' => $dnMissing,
        ]);
    }
    if ($afm !== '' && preg_match('/^\d{9}$/', $afm)) {
        $cust = findOrCreateCustomer($ch, $afm);
        if (!$cust['success']) { curl_close($ch); jsonResponse($cust); }
        // Remember the delivery branch/address for this customer for next time.
        customer_deliv_set(COMPANY_VAT, $afm, [
            'branch' => $delivery['deliv_branch'],
            'street' => $delivery['deliv_street'], 'number' => $delivery['deliv_number'],
            'city'   => $delivery['deliv_city'],   'zip'    => $delivery['deliv_zip'],
        ]);
    }
    // Optional multi-line delivery note — same `lines` JSON as invoices.
    $dnLines = [];
    $dnLinesJson = trim($_GET['lines'] ?? $_POST['lines'] ?? '');
    if ($dnLinesJson !== '') {
        $dnLines = json_decode($dnLinesJson, true);
        if (!is_array($dnLines)) $dnLines = [];
    }
    $result = createInvoice(
        $ch, $amount, $dnType, $payment, $descr, '',
        $afm, $name, $address, $city, $zip, $country, $branch,
        0, 0.0, $live, '', trim($_GET['notes'] ?? $_POST['notes'] ?? ''), -1.0, 0, $delivery, $dnLines, $dnSeries, [], $previewFlag, $issueLang, [], $reuseTempId
    );
    curl_close($ch);
    // Τα δελτία αποστολής επίτηδες ΔΕΝ γράφουν ειδοποίηση — γι' αυτό ακριβώς ο
    // έλεγχος ΑΑΔΕ τα έβρισκε αργότερα και τα ανήγγειλε ως ξένα.
    if ($live && !$previewFlag) markIssuedHere($result);
    jsonResponse($result);
}

// Multi-line invoice — `lines` is a JSON array of {code, qty, price[, rate, cat]}
$linesJson = trim($_GET['lines'] ?? $_POST['lines'] ?? '');
if ($linesJson !== '') {
    $linesArr = json_decode($linesJson, true);
    if (!is_array($linesArr) || empty($linesArr)) { curl_close($ch); jsonError('Άκυρες γραμμές (lines)'); }
    if ($afm !== '' && preg_match('/^\d{9}$/', $afm)) {
        $cust = findOrCreateCustomer($ch, $afm);
        if (!$cust['success']) { curl_close($ch); jsonResponse($cust); }
    }
    $taxesArr = json_decode(trim($_GET['taxes'] ?? $_POST['taxes'] ?? ''), true);
    if (!is_array($taxesArr)) $taxesArr = [];
    $result = createInvoice(
        $ch, 0, $type, $payment, $descr, '',
        $afm, $name, $address, $city, $zip, $country, $branch,
        $withholdingCategory, $withholdingAmount, $live, '',
        trim($_GET['notes'] ?? $_POST['notes'] ?? ''), -1.0, 0, [], $linesArr, $issueSeries, $taxesArr, $previewFlag, $issueLang, [], $reuseTempId
    );
    curl_close($ch);
    if (!empty($GLOBALS['__addressDropped']) && is_array($result)) {
        $result['warning'] = 'Η διεύθυνση του πελάτη δεν μπήκε στο παραστατικό: λείπει ο Τ.Κ. ή η πόλη. Συμπλήρωσέ τα στον πελάτη.';
    }
    $name = annotateNameCorrection($result, $name);
    if (!empty($result['success'])) cacheMarkDirty(COMPANY_VAT, $live && !$previewFlag ? ['docs', 'newdocs'] : ['drafts']);
    if ($live && !$previewFlag) notifyIssue($result, ['doc_type' => $type, 'series' => $issueSeries, 'buyer_vat' => $afm, 'buyer_name' => $name]);
    jsonResponse($result);
}

// --- Bulk PDF: ZIP download, or a merged stream for print preview -----------
// Serves the web UI and the thin client (and anything else on the API): the
// heavy lifting stays server-side, so a browser client gets the same «μαζική
// εκτύπωση / εξαγωγή ZIP» the desktop has, for exactly the documents it is
// allowed to see (the account scope is already resolved above).
// --- Αποστολή παραστατικού / καρτέλας με email ------------------------------
// Το PDF το κατεβάζει ο server (μία εξουσιοδοτημένη κλήση μέσα στο scope του
// λογαριασμού) και το επισυνάπτει. Ο χρήστης μπορεί να έχει αλλάξει θέμα και
// κείμενο πριν πατήσει αποστολή — γι' αυτό έρχονται ως παράμετροι.
if (!empty($_POST['email_document'] ?? $_GET['email_document'] ?? '')) {
    if (!mail_enabled()) jsonError('Δεν έχει ρυθμιστεί πάροχος email', 409);
    $kind = trim((string)($_POST['kind'] ?? '')) === 'card' ? 'card' : 'doc';
    // Η καρτέλα είναι προσωποποιημένο μήνυμα προς τον πελάτη και φεύγει ΜΟΝΟ
    // από τον SMTP της εταιρείας — όχι από τον κοινό αποστελλόμενο ενός API.
    if ($kind === 'card' && !mail_smtp_ready()) {
        jsonError('Η αποστολή καρτέλας γίνεται μόνο με SMTP — συμπλήρωσε τα στοιχεία SMTP στις Ρυθμίσεις', 409);
    }
    $to = trim((string)($_POST['to'] ?? ''));
    if ($to === '' || !filter_var($to, FILTER_VALIDATE_EMAIL)) jsonError('Άκυρη διεύθυνση παραλήπτη');
    $subject = trim((string)($_POST['subject'] ?? '')) ?: 'Παραστατικό';
    // Το κείμενο μπορεί να γράφτηκε πριν από ώρες: «Καλημέρα» που φεύγει στις
    // έξι το απόγευμα διορθώνεται εδώ, με την ώρα που πραγματικά στέλνεται.
    $bodyRaw = mailFixGreeting((string)($_POST['body'] ?? ''));
    $acctVat = defined('COMPANY_VAT') ? COMPANY_VAT : '';
    $files = [];

    $mk = trim((string)($_POST['mark'] ?? ''));
    if ($mk !== '') {
        $pdf = fetchInvoicePdfBytes($ch, $mk);
        if ($pdf === null) jsonError('Το PDF του παραστατικού δεν κατέβηκε', 502);
        $files[] = ['name' => 'ΠΑΡΑΣΤΑΤΙΚΟ-' . $mk . '.pdf', 'mime' => 'application/pdf', 'data' => $pdf];
    }
    // Η καρτέλα φτιάχνεται στον browser (jsPDF) και ανεβαίνει έτοιμη: ο server
    // δεν έχει δική του γεννήτρια PDF για καρτέλες.
    $inline = (string)($_POST['pdf_base64'] ?? '');
    if ($inline !== '') {
        $raw = base64_decode($inline, true);
        if ($raw === false || strlen($raw) < 100) jsonError('Άκυρο συνημμένο');
        if (strlen($raw) > 8 * 1024 * 1024) jsonError('Το συνημμένο είναι πολύ μεγάλο');
        $files[] = [
            // Οι παρενθέσεις επιτρέπονται: το όνομα της καρτέλας είναι
            // «ΚΑΡΤΕΛΑ (ΕΠΩΝΥΜΙΑ)» και χωρίς αυτές διαβαζόταν σαν χυλός.
            'name' => preg_replace('/[^\w\-.() ΑΆ-Ωώα-ώ]+/u', '', (string)($_POST['pdf_name'] ?? 'ΚΑΡΤΕΛΑ.pdf')),
            'mime' => 'application/pdf', 'data' => $raw,
        ];
    }
    // Το PDF με τους λογαριασμούς, όταν υπάρχει: μπαίνει μόνο σε καρτέλα με
    // χρεωστικό υπόλοιπο — σε πιστωτικό δεν έχει τι να εξυπηρετήσει.
    if ($kind === 'card' && $acctVat !== '' && !empty($_POST['attach_bank'])) {
        $bankPdf = bank_pdf_get($acctVat);
        if ($bankPdf) {
            $rawBank = base64_decode($bankPdf['b64'], true);
            if ($rawBank !== false && strlen($rawBank) > 100) {
                $files[] = ['name' => $bankPdf['name'], 'mime' => 'application/pdf', 'data' => $rawBank];
            }
        }
    }
    if (!$files) jsonError('Δεν υπάρχει συνημμένο για αποστολή');

    $html = mail_template($subject, nl2br(htmlspecialchars($bodyRaw, ENT_QUOTES)));
    $ok = send_mail($to, $subject, $html, $bodyRaw, $files, $kind === 'card' ? 'smtp' : '');
    if ($ok) {
        // Ό,τι μάθαμε για τον παραλήπτη μένει: την επόμενη φορά η διεύθυνση
        // συμπληρώνεται μόνη της, χωρίς ταξίδι στην ΑΑΔΕ.
        $cvat = trim((string)($_POST['customer_vat'] ?? ''));
        if ($acctVat !== '' && $cvat !== '') {
            try { customer_contact_set($acctVat, $cvat, ['email' => $to]); } catch (\Throwable $e) {}
        }
        audit_log_add((int)($__user['id'] ?? 0), $acctVat,
                      'email_sent', ['to' => $to, 'mark' => $mk, 'kind' => $kind, 'subject' => $subject]);
    }
    jsonResponse(['success' => $ok, 'error' => $ok ? '' : 'Η αποστολή απέτυχε — δες τις ρυθμίσεις email.']);
}

// --- Ποιοι πελάτες είναι υποψήφιοι για αποστολή καρτέλας --------------------
// Μία κλήση στην ΑΑΔΕ για όλη την περίοδο, ομαδοποίηση ανά πελάτη, και το
// email του καθενός από το τοπικό αντίγραφο. Το φίλτρο «μόνο χρεωστικά» είναι
// ο κανονικός λόγος που στέλνει κανείς καρτέλες.
if (!empty($_GET['ledger_targets'] ?? $_POST['ledger_targets'] ?? '')) {
    $rows = ledgerBalancesAll($ch, $issueDateFrom, $issueDateTo);
    $onlyDebit = !empty($_GET['only_debit'] ?? $_POST['only_debit'] ?? '');
    $min = (float)($_GET['min'] ?? $_POST['min'] ?? 0);
    $out = [];
    foreach ($rows as $r) {
        if ($onlyDebit && $r['balance'] <= 0.005) continue;
        if ($min > 0 && abs($r['balance']) < $min) continue;
        $out[] = $r;
    }
    curl_close($ch);
    jsonResponse(['success' => true, 'rows' => $out, 'from' => $issueDateFrom, 'to' => $issueDateTo]);
}

// Το email ενός πελάτη, ζωντανά από την ΑΑΔΕ όταν δεν το ξέρουμε ήδη.
if (!empty($_GET['customer_email'] ?? $_POST['customer_email'] ?? '')) {
    $cv = trim((string)($_GET['buyer_vat'] ?? $_POST['buyer_vat'] ?? ''));
    if ($cv === '') { curl_close($ch); jsonError('Λείπει το ΑΦΜ πελάτη'); }
    $email = customerEmailFor($ch, defined('COMPANY_VAT') ? COMPANY_VAT : '', $cv);
    curl_close($ch);
    jsonResponse(['success' => true, 'email' => $email]);
}

// --- Προγραμματισμένη αποστολή καρτελών: «τρέξε τώρα» -----------------------
if (!empty($_POST['ledger_dispatch'] ?? $_GET['ledger_dispatch'] ?? '')) {
    if (!defined('COMPANY_VAT')) { curl_close($ch); jsonError('Επίλεξε πρώτα εταιρεία', 409); }
    $res = runLedgerDispatch($ch, COMPANY_VAT, $issueDateFrom, $issueDateTo, !empty($_POST['force'] ?? $_GET['force'] ?? ''));
    curl_close($ch);
    jsonResponse($res);
}

if (!empty($_GET['bulk_pdf'] ?? $_POST['bulk_pdf'] ?? '')) {
    $marksRaw = (string)($_POST['marks'] ?? $_GET['marks'] ?? '');
    $marks = array_values(array_filter(array_map('trim', preg_split('/[,\s]+/', $marksRaw) ?: [])));
    if (!$marks) { curl_close($ch); jsonError('Δεν επιλέχθηκαν παραστατικά (marks)'); }
    if (count($marks) > 200) { curl_close($ch); jsonError('Πολλά παραστατικά σε μία παρτίδα (μέγιστο 200)'); }

    // Optional per-MARK metadata so ZIP entries get the readable names.
    $metaRaw = (string)($_POST['meta'] ?? $_GET['meta'] ?? '');
    $meta = $metaRaw !== '' ? json_decode($metaRaw, true) : [];
    if (!is_array($meta)) $meta = [];

    $mode = strtolower(trim((string)($_POST['mode'] ?? $_GET['mode'] ?? 'zip')));
    if ($mode === 'zip') {
        $name = trim((string)($_POST['filename'] ?? $_GET['filename'] ?? '')) ?: ('ΠΑΡΑΣΤΑΤΙΚΑ ' . date('Y-m-d') . '.zip');
        streamInvoicesZip($ch, $marks, $name, $meta);   // exits
    }
    // mode=json → base64 PDFs so the browser can merge them for a print preview
    $out = []; $fail = [];
    foreach ($marks as $m) {
        $pdf = fetchInvoicePdfBytes($ch, $m);
        if ($pdf === null) { $fail[] = $m; continue; }
        $out[] = ['mark' => $m, 'name' => zip_invoice_name($meta[$m] ?? [], $m), 'pdf_base64' => base64_encode($pdf)];
    }
    curl_close($ch);
    jsonResponse(['success' => !empty($out), 'count' => count($out), 'failed' => $fail, 'files' => $out]);
}

// PDF retrieval by MARK — takes priority over all other parameters
if ($mark !== '') {
    getInvoicePdf($ch, $mark);
}

// Bulk / per-customer PDF download as ZIP
if (!empty($_GET['invoices_zip'] ?? $_POST['invoices_zip'] ?? '')) {
    $marksParam = trim($_GET['marks'] ?? $_POST['marks'] ?? '');
    $marks = [];
    $meta  = [];   // ΜΑΡΚ → row, so entries get readable names
    if ($marksParam !== '') {
        $marks = array_filter(array_map('trim', explode(',', $marksParam)));
        $zipName = 'ΠΑΡΑΣΤΑΤΙΚΑ ' . date('Y-m-d') . '.zip';
    } else {
        $bv = $buyerVatFilter !== '' ? $buyerVatFilter : $afm;
        // Το ZIP της καρτέλας ξεκινά από το ίδιο κλειδί με την καρτέλα: αν αυτή
        // δείχνει ιδιώτη, το ZIP δεν επιτρέπεται να γυρίσει άδειο.
        $r  = strncmp($bv, '#', 1) === 0
            ? ['invoices' => ledgerInvoices($ch, $bv, $issueDateFrom, $issueDateTo)]
            : searchInvoices($ch, $issueDateFrom, $issueDateTo, $searchInvoiceType, '', $seriesFilter, $bv, '0');
        foreach (($r['invoices'] ?? []) as $iv) {
            if (empty($iv['mark'])) continue;
            $marks[] = $iv['mark'];
            $meta[(string)$iv['mark']] = $iv;
        }
        $zipTag  = strncmp($bv, '#', 1) === 0 ? ('ΠΕΛΑΤΗΣ ' . substr($bv, 1)) : preg_replace('/\D/', '', $bv);
        $zipName = $bv !== '' ? ($zipTag . ' ΠΑΡΑΣΤΑΤΙΚΑ.zip') : ('ΠΑΡΑΣΤΑΤΙΚΑ ' . date('Y-m-d') . '.zip');
    }
    if (empty($marks)) { curl_close($ch); jsonError('Δεν βρέθηκαν παραστατικά για ZIP'); }
    streamInvoicesZip($ch, $marks, $zipName, $meta);
}

if ($deleteCustomerCode !== '' || $deleteCustomerVat !== '') {
    $result = deleteCustomerBySelector($ch, $deleteCustomerVat, $deleteCustomerCode);
    curl_close($ch);
    jsonResponse($result);
}

if ($deleteTempId !== '') {
    $result = deleteTempInvoiceById($ch, $deleteTempId, $sellerVat);
    curl_close($ch);
    jsonResponse($result);
}

if ($deleteSeriesId !== '') {
    $result = deleteSeriesById($ch, $deleteSeriesId);
    curl_close($ch);
    jsonResponse($result);
}

if ($deleteDeductionCode !== '') {
    $result = deleteDeductionByCode($ch, $deleteDeductionCode);
    curl_close($ch);
    jsonResponse($result);
}

if ($deleteProductCode !== '') {
    $result = deleteProductByCode($ch, $deleteProductCode);
    curl_close($ch);
    jsonResponse($result);
}

if ($deleteCategoryId !== '') {
    $result = deleteProductCategoryById($ch, $deleteCategoryId);
    curl_close($ch);
    jsonResponse($result);
}

if ($newSeriesFlag) {
    $result = createSeries(
        $ch,
        $seriesInvoiceType,
        $seriesCode,
        $seriesStartAa,
        $seriesDescription,
        $seriesIsTransFail
    );
    curl_close($ch);
    jsonResponse($result);
}

if ($updateSeriesId !== '') {
    $result = updateSeries(
        $ch,
        $updateSeriesId,
        $seriesInvoiceType,
        $seriesCode,
        $seriesStartAa,
        $seriesDescription
    );
    curl_close($ch);
    jsonResponse($result);
}

if ($newDeductionFlag) {
    $result = createDeduction(
        $ch,
        $deductionDesc,
        $deductionAmtType,
        $deductionAmt,
        $deductionDecPaid
    );
    curl_close($ch);
    jsonResponse($result);
}

if ($updateDeductionCode !== '') {
    $result = updateDeduction(
        $ch,
        $updateDeductionCode,
        $deductionDesc,
        $deductionAmtType,
        $deductionAmt,
        $deductionDecPaid
    );
    curl_close($ch);
    jsonResponse($result);
}

if ($createPersonalCust) {
    $result = createPersonalCustomer(
        $ch,
        $custName,
        $custAddress,
        $custCity,
        $custZip,
        $custDoy,
        $custCountry,
        $custJobDescription,
        $custEmail,
        $custPhone1,
        $custPhone2,
        $custLanguage,
        $custIsB2G,
        $custCode,
        $custVat,
        $custOldVat
    );
    curl_close($ch);
    jsonResponse($result);
}

if ($updateCustomerFlag) {
    $result = updateCustomer(
        $ch,
        $updateCustomerVat,
        $updateCustomerCode,
        $updatePhone1,
        $updatePhone2,
        $updateEmail,
        $updateJobDesc,
        $updateAddress,
        $updateCity,
        $updateZip,
        $updateDoy,
        $updateName
    );
    curl_close($ch);
    jsonResponse($result);
}

if ($listCustomers || $allCustomers) {
    $result = listCustomers(
        $ch,
        $afm,
        $customerCodeFilter,
        $customerNameFilter,
        $allCustomers,
        $customersPageSize,
        $customersMaxPages
    );
    curl_close($ch);
    jsonResponse($result);
}

if ($searchInvoicesFlag) {
    // ΠΡΟΣΟΧΗ: το φίλτρο BuyerVatNumber της ΑΑΔΕ **αγνοείται σιωπηλά για τα
    // λιανικά (11.x)** — η αναζήτηση γυρίζει ΑΔΕΙΑ ενώ τα παραστατικά υπάρχουν
    // με ακριβώς αυτό το ΑΦΜ (επαληθεύτηκε ζωντανά: ΑΠΥ 11.2 του 046307992 →
    // 0 αποτελέσματα με το φίλτρο, 19 χωρίς). Στην οθόνη «Ακύρωση» αυτό
    // σήμαινε ότι η απόδειξη ΔΕΝ εμφανιζόταν ποτέ για να ακυρωθεί. Ζητάμε το
    // διάστημα και φιλτράρουμε εδώ: ίδιο κόστος, σωστό για κάθε τύπο.
    $result = searchInvoices(
        $ch,
        $issueDateFrom,
        $issueDateTo,
        $searchInvoiceType,
        $mark,
        $seriesFilter,
        '',
        $invoiceStatusFilter,
        $searchCounterpart,
        $searchB2G
    );
    if ($buyerVatFilter !== '' && !empty($result['success'])) {
        $result['invoices'] = array_values(array_filter(
            (array)($result['invoices'] ?? []),
            static fn($iv) => (string)($iv['buyer_vat'] ?? '') === $buyerVatFilter
        ));
        $result['count'] = count($result['invoices']);
    }
    $namesOnly = !empty($_GET['names_only'] ?? $_POST['names_only'] ?? '');
    if (!empty($result['success'])) {
        // Η δεύτερη κλήση (παρασκήνιο) έχει περισσότερο χρόνο: ο πίνακας έχει
        // ήδη εμφανιστεί και απλώς γεμίζει ονόματα.
        enrichInvoiceNames($ch, $result, $namesOnly ? 20.0 : 6.0);
    }
    stripViewKeys($result);
    curl_close($ch);
    if (!empty($result['success']) && $namesOnly) {
        $names = [];
        foreach ($result['invoices'] as $iv) {
            if (!empty($iv['counterpart_name'])) $names[(string)$iv['mark']] = (string)$iv['counterpart_name'];
        }
        jsonResponse(['success' => true, 'names' => $names, 'names_pending' => (int)($result['names_pending'] ?? 0)]);
    }
    // Μνήμη της τελευταίας λίστας: η οθόνη ανοίγει ΑΜΕΣΩΣ με αυτή και
    // ανανεώνεται μόλις απαντήσει η ΑΑΔΕ. Μόνο η «σκέτη» αναζήτηση διαστήματος
    // — ένα φίλτρο ΜΑΡΚ/σειράς θα έσβηνε τη μνήμη της οθόνης Παραστατικά.
    if (!empty($result['success']) && $mark === '' && $seriesFilter === '' && $buyerVatFilter === ''
            && $searchInvoiceType === '' && $invoiceStatusFilter === '0' && defined('COMPANY_VAT')) {
        try {
            cache_set(COMPANY_VAT, 'docs', ['from' => $result['issue_date_from'], 'to' => $result['issue_date_to'],
                                            'invoices' => $result['invoices']]);
            setting_set(cacheDirtyKey(COMPANY_VAT, 'docs'), '');
        } catch (\Throwable $e) {}
    }
    jsonResponse($result);
}

if ($searchTempFlag) {
    // NB: use a dedicated temp_type filter (NOT $type, which defaults to '58' for
    // invoice creation and would wrongly filter out every draft).
    $result = searchTempInvoices(
        $ch,
        $saveDateFrom,
        $saveDateTo,
        trim($_GET['temp_type'] ?? $_POST['temp_type'] ?? ''),
        $buyerVatFilter,
        $tempInvoiceIdFilter
    );
    curl_close($ch);
    jsonResponse($result);
}

if ($listSeriesFlag) {
    $result = listSeries($ch);
    curl_close($ch);
    jsonResponse($result);
}

if ($listDeductionsFlag) {
    $result = listDeductions($ch);
    curl_close($ch);
    jsonResponse($result);
}

if ($listProductsFlag) {
    $result = listProducts($ch);
    curl_close($ch);
    jsonResponse($result);
}

if ($listCategoriesFlag) {
    $result = listProductCategories($ch);
    if (!empty($result['success']) && defined('COMPANY_VAT')) {
        try { cache_set(COMPANY_VAT, 'prodcats', $result['product_categories']); } catch (\Throwable $e) {}
        try { setting_set(cacheDirtyKey(COMPANY_VAT, 'prodcats'), ''); } catch (\Throwable $e) {}
    }
    curl_close($ch);
    jsonResponse($result);
}

if ($newProductFlag) {
    $result = createProduct(
        $ch, $productType, $productCode, $productDescription,
        $productCategory, $taricCode, $unitPrice, $vatCategory,
        $unit, $specialType, $feesWithVAT, $otherTaxesWithVAT
    );
    curl_close($ch);
    jsonResponse($result);
}

if ($updateProductCode !== '') {
    $result = updateProduct(
        $ch, $updateProductCode, $productType, $productDescription,
        $productCategory, $taricCode, $unitPrice, $vatCategory,
        $unit, $specialType, $feesWithVAT, $otherTaxesWithVAT
    );
    curl_close($ch);
    jsonResponse($result);
}

if ($newCategoryFlag) {
    $result = createProductCategory($ch, $categoryName);
    curl_close($ch);
    jsonResponse($result);
}

if ($updateCategoryId !== '') {
    $result = updateProductCategory($ch, $updateCategoryId, $categoryName);
    curl_close($ch);
    jsonResponse($result);
}

if ($companyProfileFlag) {
    $result = getCompanyProfile($ch);
    curl_close($ch);
    jsonResponse($result);
}

if ($companyFromTaxis) {
    $result = getCompanyFromTaxis($ch);
    curl_close($ch);
    jsonResponse($result);
}

// Validate AFM — 9 digits required for GR clients only
if ($afm !== '' && $country === 'GR' && !preg_match('/^\d{9}$/', $afm)) {
    jsonError('Invalid AFM - must be 9 digits for Greek clients');
}

if ($amount > 0) {
    // Invoice flow — find/create customer for GR clients only
    if ($afm !== '' && preg_match('/^\d{9}$/', $afm)) {
        $customer = findOrCreateCustomer($ch, $afm);
        if (!$customer['success']) {
            curl_close($ch);
            jsonResponse($customer);
        }
    }
    $result = createInvoice(
        $ch, $amount, $type, $payment, $descr, '',
        $afm, $name, $address, $city, $zip, $country, $branch,
        $withholdingCategory, $withholdingAmount, $live, '', '', -1.0, 0, [], [], $issueSeries
    );
    curl_close($ch);
    if (!empty($GLOBALS['__addressDropped']) && is_array($result)) {
        $result['warning'] = 'Η διεύθυνση του πελάτη δεν μπήκε στο παραστατικό: λείπει ο Τ.Κ. ή η πόλη. Συμπλήρωσέ τα στον πελάτη.';
    }
    $name = annotateNameCorrection($result, $name);
    if (!empty($result['success'])) cacheMarkDirty(COMPANY_VAT, $live ? ['docs', 'newdocs'] : ['drafts']);
    if ($live) notifyIssue($result, ['doc_type' => $type, 'series' => $issueSeries, 'buyer_vat' => $afm, 'buyer_name' => $name]);
    jsonResponse($result);
} else {
    // Customer lookup flow
    if ($afm === '') jsonError('Missing AFM parameter');
    $result = findOrCreateCustomer($ch, $afm);
}

curl_close($ch);
jsonResponse($result);
