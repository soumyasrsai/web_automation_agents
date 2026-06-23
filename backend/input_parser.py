"""
Input Parser & Validator
Accepts natural language passage OR structured JSON OR labeled format and
converts it to the normalized AutomationConfig used by all agents.

Parsing priority:
  1. JSON object  → parse directly
  2. Labeled format  (URL: / Test Steps: / Test Data JSON:) → _parse_labeled_format()
  3. LLM extraction  (free-form prose, api/parse/llm endpoint)
  4. Regex fallback  (parse_natural_language)
"""
import re
import json
import uuid
from dataclasses import dataclass, field, asdict
from typing import Optional


REQUIRED_FIELDS = ["start_url", "pages"]

STEP_KEYWORDS = [
    "enter", "type", "fill", "click", "select", "choose", "check", "uncheck",
    "upload", "drag", "scroll", "verify", "assert", "wait", "open", "navigate",
    "go to", "login", "search", "submit", "set", "pick", "clear", "expand",
    "switch", "accept", "dismiss", "hover", "press", "focus"
]

# ── Labeled-format regex anchors ───────────────────────────────────────────────
_RE_URL   = re.compile(r'^\s*url\s*:\s*(.*)', re.I)
_RE_STEPS = re.compile(r'^\s*(?:test\s+)?steps?\s*[\(:]', re.I)
_RE_DATA  = re.compile(r'^\s*(?:test\s+)?data(?:\s+json)?\s*:', re.I)
_RE_USER  = re.compile(r'^\s*username\s*:\s*(.+)', re.I)
_RE_PASS  = re.compile(r'^\s*password\s*:\s*(.+)', re.I)
_RE_PAGE  = re.compile(r'^\s*page\s+name\s*:\s*(.+)', re.I)
_RE_CRED  = re.compile(r'^\s*credentials?\s*:', re.I)


@dataclass
class PageConfig:
    name: str
    steps: list
    url_pattern: str = ""
    expected_after: str = ""
    next_page: str = ""
    test_data: dict = field(default_factory=dict)


@dataclass
class AutomationConfig:
    session_id: str
    start_url: str
    pages: list
    credentials: dict = field(default_factory=dict)
    headless: bool = True
    global_timeout: int = 30000
    mock_geolocation: Optional[dict] = None
    raw_input: str = ""

    def to_dict(self):
        d = asdict(self)
        d["pages"] = [asdict(p) if isinstance(p, PageConfig) else p for p in self.pages]
        return d


# ── Labeled-Format Parser ──────────────────────────────────────────────────────

def _flush_page(pages: list, page_num: int, cur_url: str,
                cur_name: str, cur_steps: list, cur_data: dict, data_buf: list) -> None:
    """Finalize and append the current page block to pages list."""
    # Parse accumulated JSON test data
    test_data = cur_data
    if data_buf:
        raw_json = '\n'.join(data_buf).strip()
        m = re.search(r'\{[\s\S]*\}', raw_json)
        if m:
            try:
                test_data = json.loads(m.group())
            except (json.JSONDecodeError, ValueError):
                pass

    steps = [s for s in cur_steps if s]
    if not steps:
        return   # skip empty page blocks

    # Derive url_pattern: path portion only (strip scheme+host for same-origin paths)
    url_pattern = ""
    if cur_url:
        m2 = re.match(r'https?://[^/]+(/.+)', cur_url)
        url_pattern = m2.group(1) if m2 else ""

    pages.append({
        "name":           cur_name or f"Page{page_num}",
        "url_pattern":    url_pattern,
        "steps":          steps,
        "test_data":      test_data,
        "expected_after": "",
    })


def _parse_labeled_format(text: str) -> dict:
    """
    Parse semi-structured labeled input. Supports multiple URL+Steps+Data blocks
    — each URL section becomes a separate page in the config.

    Example (single page):
      URL: https://demoqa.com/register
      Test Steps (one per line):
      enter first name
      click Register button
      Test Data JSON:
      {"first_name": "John"}

    Example (multi-page — each URL block → separate page):
      URL:
      https://demoqa.com/register
      Test Steps (one per line):
      enter first name
      ...
      Test Data JSON: {"first_name": "John"}

      URL:
      https://demoqa.com/text-box
      Test Steps (one per line):
      enter full name
      ...
      Test Data JSON: {"full_name": "John Doe"}

    Returns a config dict, or {} if the format is not detected.
    """
    lines = text.strip().split('\n')

    # Detection: must contain a "URL:" label AND either a "Steps:" or "Data:" label
    has_url   = any(_RE_URL.match(l) for l in lines)
    has_steps = any(_RE_STEPS.match(l) for l in lines)
    if not (has_url and has_steps):
        return {}

    pages       = []
    credentials = {}

    # Current-page accumulator
    cur_url      = None
    cur_name     = "Page1"
    cur_steps    = []
    cur_data     = {}
    cur_data_buf = []
    page_counter = 1

    mode = None   # 'url' | 'steps' | 'data' | None

    for raw in lines:
        line = raw.strip()

        # ── Section: URL — new URL means a new page block ─────────────────────
        m = _RE_URL.match(line)
        if m:
            # Save any accumulated page first (a second URL: starts a new page)
            if cur_url and (cur_steps or cur_data_buf):
                _flush_page(pages, page_counter, cur_url, cur_name,
                            cur_steps, cur_data, cur_data_buf)
                page_counter += 1
                # Reset for new page
                cur_url      = None
                cur_name     = f"Page{page_counter}"
                cur_steps    = []
                cur_data     = {}
                cur_data_buf = []

            inline = m.group(1).strip()
            if inline:                       # "URL: https://..." on same line
                cur_url = inline
                mode = None
            else:                            # "URL:" alone — value on next line
                mode = 'url'
            continue

        # ── Section: Steps ────────────────────────────────────────────────────
        if _RE_STEPS.match(line):
            mode = 'steps'
            continue

        # ── Section: Test Data JSON ───────────────────────────────────────────
        if _RE_DATA.match(line):
            mode = 'data'
            rest = _RE_DATA.sub('', line).strip()
            if rest:
                cur_data_buf.append(rest)
            continue

        # ── Credentials section header (skip the label line itself) ───────────
        if _RE_CRED.match(line):
            continue

        # ── Page Name ─────────────────────────────────────────────────────────
        m = _RE_PAGE.match(line)
        if m:
            cur_name = m.group(1).strip() or f"Page{page_counter}"
            mode = None
            continue

        # ── Inline credential fields ──────────────────────────────────────────
        m = _RE_USER.match(line)
        if m:
            credentials['username'] = m.group(1).strip()
            mode = None
            continue

        m = _RE_PASS.match(line)
        if m:
            credentials['password'] = m.group(1).strip()
            mode = None
            continue

        # ── Empty line: preserve for data buffers; skip otherwise ─────────────
        if not line:
            if mode == 'data':
                cur_data_buf.append(raw)
            continue

        # ── Content: dispatch to current mode ─────────────────────────────────
        if mode == 'url':
            if re.match(r'https?://', line) or '.' in line:
                cur_url = line
                mode = None

        elif mode == 'steps':
            # Stop collecting steps when another section label appears
            if _RE_DATA.match(line) or _RE_USER.match(line) or _RE_PASS.match(line):
                if _RE_DATA.match(line):
                    mode = 'data'
                    rest = _RE_DATA.sub('', line).strip()
                    if rest:
                        cur_data_buf.append(rest)
                else:
                    mode = None
                continue
            cur_steps.append(line)

        elif mode == 'data':
            cur_data_buf.append(raw)   # keep original indentation for JSON

    # ── Flush the last page ───────────────────────────────────────────────────
    if cur_url and (cur_steps or cur_data_buf):
        _flush_page(pages, page_counter, cur_url, cur_name,
                    cur_steps, cur_data, cur_data_buf)

    if not pages:
        return {}

    # ── start_url = first page's URL ─────────────────────────────────────────
    first_url = None
    for line in lines:
        m = _RE_URL.match(line.strip())
        if m:
            inline = m.group(1).strip()
            if inline and re.match(r'https?://', inline):
                first_url = inline
                break
    if not first_url:
        # Scan for first raw URL line after a URL: header
        found_url_header = False
        for line in lines:
            ls = line.strip()
            if _RE_URL.match(ls):
                found_url_header = True
                continue
            if found_url_header and (re.match(r'https?://', ls) or '.' in ls):
                first_url = ls
                break

    if not first_url:
        return {}

    first_url = first_url.strip().rstrip('.,;)')
    if not first_url.startswith('http'):
        first_url = 'https://' + first_url

    return {
        "start_url":   first_url,
        "credentials": credentials,
        "pages":       pages,
    }


# ── Prose / Natural-Language Parser ───────────────────────────────────────────

def _looks_like_step(line: str) -> bool:
    low = line.lower().strip()
    return any(low.startswith(kw) for kw in STEP_KEYWORDS)


def parse_natural_language(text: str) -> dict:
    """Extract structured config from a free-form prose passage."""
    result = {"start_url": None, "credentials": {}, "pages": []}

    url_match = re.search(r'https?://[^\s,;]+', text)
    if url_match:
        result["start_url"] = url_match.group(0).rstrip("/.,;)")

    cred_patterns = [
        r'(?:login|sign in|authenticate)(?:\s+with)?\s+(?:username\s+)?["\']?(\S+)["\']?\s+(?:and\s+)?(?:password\s+)?["\']?(\S+)["\']?',
        r'(?:username|user|email)\s*[=:]\s*["\']?(\S+)["\']?\s*(?:,|and)?\s*(?:password|pass)\s*[=:]\s*["\']?(\S+)["\']?',
        r'credentials?\s*[:\-]?\s*(\S+)\s*/\s*(\S+)',
    ]
    for pat in cred_patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            result["credentials"] = {"username": m.group(1), "password": m.group(2)}
            break

    segments = re.split(
        r'\b(?:then|after\s+that|next|on\s+the\s+(?:\w+\s+)?page|step\s+\d+[:.)])\b',
        text, flags=re.IGNORECASE
    )

    if len(segments) <= 1:
        steps = _extract_steps_from_text(text)
        result["pages"].append({
            "name": "Page1", "steps": steps,
            "url_pattern": "", "expected_after": "",
        })
    else:
        for i, seg in enumerate(segments):
            steps = _extract_steps_from_text(seg)
            if steps:
                nm = re.search(
                    r'\b(login|dashboard|home|create|settings?|profile|register|signup|users?|admin|form)\b',
                    seg, re.I
                )
                page_name = f"{nm.group(1).title()}Page" if nm else f"Page{i+1}"
                result["pages"].append({
                    "name": page_name, "steps": steps,
                    "url_pattern": "", "expected_after": "",
                })

    return result


def _extract_steps_from_text(text: str) -> list:
    steps = []
    sentences = re.split(r'(?<![:/])[,;.](?!\d)', text)
    for s in sentences:
        s = s.strip()
        if s and len(s) > 3:
            steps.append(s)
    return [s for s in steps if len(s) > 3]


# ── LLM Parser helpers ────────────────────────────────────────────────────────

def _preprocess_input(text: str) -> dict:
    """
    Python-side extraction before LLM to prevent hallucination.

    Extracts from the raw text:
      - URL  (Website: / URL: / Site: prefix, or first bare https://)
      - Credentials  (JSON blocks that contain ONLY username/password keys)
      - Test data    (other JSON blocks, annotated with preceding page context)
      - Nav hints    ("Navigate to X page" sentences → page boundary list)

    Returns cleaned text with JSON blocks and preambles stripped, so the LLM
    only needs to split clean prose into steps — it never sees raw JSON and
    cannot accidentally extract "page." as a username.
    """
    cleaned = text.strip()
    credentials: dict = {}
    test_data_blocks: list = []

    # 1. Extract URL from "Website:", "URL:", "Site:" prefix or first bare https://
    url = None
    m = re.search(r'(?:Website|URL|Site)\s*:\s*(https?://[^\s\n]+)', cleaned, re.I)
    if m:
        url = m.group(1).rstrip('.,;)')
        cleaned = cleaned.replace(m.group(0), '', 1)
    else:
        m = re.search(r'\b(https?://[^\s\n,;]+)', cleaned)
        if m:
            url = m.group(1).rstrip('.,;)')

    # 2. Classify all flat JSON blocks { ... } (no nested braces)
    json_spans = []
    for jm in re.finditer(r'\{[^{}]+\}', cleaned, re.DOTALL):
        try:
            obj = json.loads(jm.group())
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(obj, dict) or not obj:
            continue

        _cred_keys = {'username', 'password', 'user', 'pass', 'email', 'login'}
        all_cred = all(k.lower() in _cred_keys for k in obj)
        has_cred = any(k.lower() in _cred_keys for k in obj)

        if has_cred and all_cred:
            # Pure credentials block — goes to top-level, stripped from text
            credentials.update({k: str(v) for k, v in obj.items()})
            json_spans.append((jm.start(), jm.end(), None))
        else:
            # Test data for a form page — find preceding "Navigate to X page"
            preceding = cleaned[max(0, jm.start() - 300):jm.start()]
            last_nav = None
            for nm in re.finditer(
                r'Navigate\s+(?:back\s+)?(?:to\s+)?(?:the\s+)?"?([^"\n.]+?)"?\s*(?:page|screen)',
                preceding, re.I
            ):
                last_nav = nm.group(1).strip().strip('"')
            test_data_blocks.append({
                'context': last_nav or '',
                'data': {k: str(v) for k, v in obj.items()},
            })
            json_spans.append((jm.start(), jm.end(), None))

    # Remove JSON blocks from cleaned text (reverse order to keep positions valid)
    for start, end, _ in sorted(json_spans, reverse=True):
        cleaned = cleaned[:start] + cleaned[end:]

    # 3. Strip leftover preamble phrases
    for phrase in [
        r'Use the following (?:test data|information|credentials?)\s*:\s*',
        r'Enter the following (?:information|details?)\s*:\s*',
        r'with the following (?:test data|information|details?)\s*:\s*',
    ]:
        cleaned = re.sub(phrase, '', cleaned, flags=re.I)

    # Strip any remaining "Website: URL" lines
    cleaned = re.sub(r'(?:Website|URL|Site)\s*:\s*[^\n]*\n?', '', cleaned, flags=re.I)
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned).strip()

    # 4. Detect page navigation hints from ORIGINAL text (before stripping)
    # Capture everything between "Navigate to [back to] [the]" and "page/screen"
    # e.g. "Navigate to the "Swag Labs" login page." → "Swag Labs login"
    #      "Navigate to the "Products" page."        → "Products"
    nav_hints = []
    seen_lower: set = set()
    for nm in re.finditer(
        r'Navigate\s+(?:back\s+)?(?:to\s+)?(?:the\s+)?(.+?)\s+(?:page|screen)\s*[.\n]',
        text, re.I
    ):
        raw_hint = nm.group(1).strip()
        # If the hint starts with a quoted name, prefer just the quoted portion
        inner = re.match(r'^"([^"]+)"', raw_hint)
        if inner:
            hint = inner.group(1).strip()
        else:
            hint = raw_hint.strip('"').strip("'").strip()
        if hint and hint.lower() not in seen_lower:
            seen_lower.add(hint.lower())
            nav_hints.append(hint)

    return {
        'url': url,
        'credentials': credentials,
        'test_data_blocks': test_data_blocks,
        'nav_hints': nav_hints,
        'cleaned_text': cleaned,
    }


def _split_pages_python(text: str) -> list:
    """
    Python-only page splitter — no LLM needed.

    Scans the cleaned prose for:
      • "Navigate to X page" / "Navigate back to X page"  → hard page boundary
      • "On the X page:"  → soft context switch (reuse existing section if seen before)

    Between boundaries the non-navigation lines become steps after stripping
    bullet markers, section headers, and URL lines.

    Duplicate page targets (e.g. multiple "Navigate back to Products") are
    merged: their steps are combined and de-duplicated so the POM class gets
    every action it needs.

    Returns a list of dicts:
        [{"raw_target": "Swag Labs", "steps": [...]}, ...]
    in the ORDER the pages first appear.
    """
    NAV = re.compile(
        r'^Navigate\s+(?:back\s+)?(?:to\s+)?(?:the\s+)?(.+?)'
        r'\s+(?:page|screen)\s*[.\n]?$',
        re.I,
    )
    # "On the Products page:" → context switch to an already-started section
    ON_PAGE = re.compile(r'^On the (.+?):\s*$', re.I)
    BULLET  = re.compile(r'^[*•\-–]\s+')
    SKIP_START = ('website:', 'url:', 'http://', 'https://')

    sections_map: dict = {}   # raw_target_lower → {raw_target, steps}
    order_list: list  = []    # insertion-order keys
    current_key: str | None = None

    def _extract_target(raw: str) -> str:
        inner = re.match(r'^"([^"]+)"', raw.strip())
        return (inner.group(1) if inner else raw.strip('"').strip("'")).strip()

    for raw_line in text.split('\n'):
        line = raw_line.strip()
        if not line:
            continue

        # ── Hard navigation boundary ───────────────────────────────────────────
        nav_m = NAV.match(line)
        if nav_m:
            target = _extract_target(nav_m.group(1))
            key = target.lower()
            if key not in sections_map:
                sections_map[key] = {'raw_target': target, 'steps': []}
                order_list.append(key)
            current_key = key
            continue

        # ── Soft context switch "On the X page:" ──────────────────────────────
        on_m = ON_PAGE.match(line)
        if on_m:
            target = _extract_target(on_m.group(1))
            # Strip trailing "page" / "screen" from "Products page" → "Products"
            target = re.sub(r'\s+(?:page|screen)\s*$', '', target, flags=re.I).strip()
            key = target.lower()
            if key in sections_map:
                current_key = key   # switch to existing section
            # If not seen before: ignore — steps go to current page
            continue

        # ── Skip URL lines ─────────────────────────────────────────────────────
        if any(line.lower().startswith(s) for s in SKIP_START):
            continue

        # ── Collect as step ────────────────────────────────────────────────────
        step = BULLET.sub('', line).strip()
        if len(step) < 4:
            continue

        if current_key is not None:
            existing = sections_map[current_key]['steps']
            if step not in existing:
                existing.append(step)

    return [sections_map[k] for k in order_list if sections_map[k]['steps']]


def _target_to_page_name(raw_target: str, steps: list) -> tuple[str, str]:
    """
    Map a raw navigation target to (PageClassName, url_pattern).
    Uses target name ONLY — never step text — to avoid false positives
    (e.g. a "verify we're back on login page" assertion in ProductsPage steps).
    LLM pass 2 can refine these names further.
    """
    tl = raw_target.lower().strip()

    # Check completion/confirmation BEFORE generic checkout
    if any(k in tl for k in ('complete!', 'complete', 'order-complete', 'confirmation', 'success', 'thank')):
        return 'CheckoutCompletePage', '/checkout-complete.html'
    if any(k in tl for k in ('your information', 'step-one', 'checkout-step-one')):
        return 'CheckoutInfoPage', '/checkout-step-one.html'
    if any(k in tl for k in ('overview', 'step-two', 'checkout-step-two', 'checkout-overview')):
        return 'CheckoutOverviewPage', '/checkout-step-two.html'
    if 'checkout' in tl:
        return 'CheckoutPage', '/checkout-step-one.html'
    # Cart before product listing ("your cart" contains "cart")
    if any(k in tl for k in ('your cart', 'cart', 'shopping cart')):
        return 'CartPage', '/cart.html'
    # Product listing — exact targets "products" or "inventory"
    if tl.strip() in ('products', 'inventory', 'products page', 'inventory page'):
        return 'ProductsPage', '/inventory.html'
    # Login / landing — match target NAME only
    if any(k in tl for k in ('login', 'sign in', 'log in', 'swag labs')):
        return 'LoginPage', '/'
    # Named product detail pages
    for brand_kw in ('onesie', 'backpack', 'fleece', 'bike light', 'bolt t-shirt', 'jacket',
                     'onsie', 'sauce labs'):
        if brand_kw in tl:
            words = re.sub(r'[^a-zA-Z0-9 ]', ' ', raw_target).title().replace(' ', '').strip()
            return f'{words}Page', '/inventory-item.html'
    # Generic: title-case the raw target
    words = re.sub(r'[^a-zA-Z0-9 ]', ' ', raw_target).title().replace(' ', '').strip()
    if not words:
        words = 'Page'
    name = words if words.lower().endswith('page') else f'{words}Page'
    return name, ''


def _credentials_valid(creds: dict) -> bool:
    """Return False if credentials look like prose fragments ('page.', 'navigate', etc.)."""
    if not creds:
        return False
    u = str(creds.get('username', '') or creds.get('user', '') or creds.get('login', ''))
    p = str(creds.get('password', '') or creds.get('pass', ''))
    if not u or not p:
        return False
    for bad in ('page.', 'navigate', 'login page', 'sign in page', 'screen', 'swag labs'):
        if bad.lower() in u.lower():
            return False
    return len(u.strip()) >= 2 and len(p.strip()) >= 2


def _assign_test_data_to_pages(pages: list, test_data_blocks: list) -> None:
    """Assign each test data block to the best-matching page (modifies in-place)."""
    for block in test_data_blocks:
        data = block.get('data', {})
        ctx = block.get('context', '').lower().strip()
        if not data:
            continue

        best_page = None
        best_score = 0

        for page in pages:
            name_l = page.get('name', '').lower()
            score = 0
            if ctx:
                ctx_words = [w for w in re.split(r'\W+', ctx) if len(w) > 2]
                score = sum(1 for w in ctx_words if w in name_l)
            if score > best_score:
                best_score = score
                best_page = page

        if best_page is None or best_score == 0:
            # Fallback: match field names against step text
            fields = set(data.keys())
            for page in pages:
                steps_text = ' '.join(str(s).lower() for s in page.get('steps', []))
                hits = sum(
                    1 for f in fields
                    if f.replace('_', ' ') in steps_text or f in steps_text
                )
                if hits > best_score:
                    best_score = hits
                    best_page = page

        if best_page is not None:
            td = dict(best_page.get('test_data') or {})
            td.update(data)
            best_page['test_data'] = td


# ── LLM Parser ────────────────────────────────────────────────────────────────

def _build_config_from_python_split(pre: dict, sections: list) -> dict:
    """
    Build a complete config dict from Python-split sections WITHOUT calling LLM.
    Used as a fast path when the text has clear 'Navigate to X page' structure.
    """
    pages = []
    for sec in sections:
        name, url_pat = _target_to_page_name(sec['raw_target'], sec['steps'])
        pages.append({
            'name': name,
            'url_pattern': url_pat,
            'steps': [s for s in sec['steps'] if s],
            'test_data': {},
        })

    if pre['test_data_blocks']:
        _assign_test_data_to_pages(pages, pre['test_data_blocks'])

    return {
        'start_url': pre['url'] or '',
        'credentials': pre['credentials'],
        'pages': pages,
    }


def parse_with_llm(text: str) -> dict:
    """
    Parse free-form text into structured config using a two-pass strategy:

    Pass 1 (Python): Pre-process and page-split
      • Extract URL, credentials, and test data JSON blocks
      • Split the cleaned text at 'Navigate to X page' boundaries
      • Map each target name to a POM class name
      → Produces a clean page structure without navigation sentences in steps

    Pass 2 (LLM — optional, refines Pass 1):
      • Receives the already-split pages as JSON input
      • Cleans step text (normalize, shorten, remove artefacts)
      • Verifies page names and url_patterns
      • Assigns test_data blocks to the right pages
      → Only responsible for TEXT QUALITY, not structure discovery

    Priority: labeled format → two-pass LLM → Python-only → regex fallback.
    """
    # 1. Labeled format: "URL: / Test Steps: / Test Data JSON:" — no LLM needed
    labeled = _parse_labeled_format(text)
    if labeled:
        return labeled

    # ── PASS 1: Python extraction ──────────────────────────────────────────────
    pre = _preprocess_input(text)
    sections = _split_pages_python(pre['cleaned_text'])

    # If Python split produced a meaningful structure, build a base config
    python_config = None
    if sections:
        python_config = _build_config_from_python_split(pre, sections)

    # ── PASS 2: LLM refines the Python-split result ────────────────────────────
    try:
        from llm import call_llm, strip_fences, HAS_LLM
        if not HAS_LLM:
            if python_config and python_config.get('pages'):
                return python_config
            return parse_natural_language(text)
    except ImportError:
        if python_config and python_config.get('pages'):
            return python_config
        return parse_natural_language(text)

    cred_block = json.dumps(pre['credentials']) if pre['credentials'] else '{}'

    # Format the Python-split sections as readable JSON for the LLM
    pages_json_block = json.dumps(
        [{'raw_target': s['raw_target'], 'steps': s['steps']} for s in sections],
        indent=2
    )

    td_block = ""
    if pre['test_data_blocks']:
        td_block = "\nEXTRACTED TEST DATA BLOCKS:\n"
        for i, td in enumerate(pre['test_data_blocks'], 1):
            ctx = f" (near \"{td['context']}\" navigation)" if td.get('context') else ""
            td_block += f"  {i}{ctx}: {json.dumps(td['data'])}\n"

    prompt = f"""You are a QA automation engineer. The text has already been
pre-split into pages by Python. Your job is ONLY to:
  1. Clean each step (short imperative: "click Login button", "enter username")
  2. Assign a proper POM class name to each page
  3. Add the url_pattern (path only: "/", "/inventory.html", "/cart.html", etc.)
  4. Assign the test_data blocks to the right pages
  5. De-duplicate or merge sections that visit the same page

ALREADY PRE-EXTRACTED (use exactly — do NOT change):
  start_url  : {pre['url'] or '(unknown)'}
  credentials: {cred_block}
{td_block}
PRE-SPLIT PAGE SECTIONS (Python detected these from "Navigate to X page" boundaries):
{pages_json_block}

URL PATTERN REFERENCE:
  LoginPage              → "/"
  ProductsPage           → "/inventory.html"
  SauceLabsOnesiePage    → "/inventory-item.html"
  SauceLabsBackpackPage  → "/inventory-item.html"
  CartPage               → "/cart.html"
  CheckoutInfoPage       → "/checkout-step-one.html"
  CheckoutOverviewPage   → "/checkout-step-two.html"
  CheckoutCompletePage   → "/checkout-complete.html"

STEP CLEANING RULES:
  ✓ Short imperatives: "enter username", "click Add to cart button", "verify order total"
  ✗ Remove any sentence that starts with "Navigate to"
  ✗ Remove "Verify that the application navigates back to..."
  ✗ Remove sentences that are just URLs or website names
  ✗ Remove "On the X page:" section headers
  Strip leading bullet markers (*, •, –).
  Maximum 10 clean steps per page.

DEDUPLICATION: If two sections have the same page (e.g., two "Products" sections),
  merge their steps into one page entry, deduplicate identical steps.

Return ONLY valid JSON (no markdown fences):
{{
  "start_url": "{pre['url'] or 'https://...'}",
  "credentials": {cred_block},
  "pages": [
    {{
      "name": "LoginPage",
      "url_pattern": "/",
      "steps": ["enter username", "enter password", "click Login button"],
      "test_data": {{}}
    }}
  ]
}}"""

    try:
        raw = call_llm(
            prompt,
            system=(
                "Output ONLY valid JSON. No markdown. No comments. "
                "Do not modify the credentials. Clean step text only."
            ),
            session_id=None, agent="InputParser",
            max_tokens=3000,
        )
        raw = strip_fences(raw).strip()
        m = re.search(r'\{[\s\S]*\}', raw)
        if m:
            parsed = json.loads(m.group())
            if parsed.get("start_url") and parsed.get("pages"):
                # Always enforce pre-extracted credentials
                if not _credentials_valid(parsed.get("credentials", {})) and pre['credentials']:
                    parsed["credentials"] = pre['credentials']

                # Assign pre-extracted test data to pages
                if pre['test_data_blocks']:
                    _assign_test_data_to_pages(parsed["pages"], pre['test_data_blocks'])

                # Build python url_pattern lookup for guard step below
                _py_url_map: dict = {}
                if python_config and python_config.get("pages"):
                    for _pp in python_config["pages"]:
                        if _pp.get("url_pattern"):
                            _py_url_map[_pp["name"].lower()] = _pp["url_pattern"]

                for page in parsed.get("pages", []):
                    up = page.get("url_pattern", "")
                    if up and up.startswith("http"):
                        try:
                            from urllib.parse import urlparse
                            up = urlparse(up).path or "/"
                        except Exception:
                            up = ""
                    if up and ("\n" in up or len(up) > 80):
                        up = ""
                    page["url_pattern"] = up
                    if not isinstance(page.get("test_data"), dict):
                        page["test_data"] = {}
                    if isinstance(page.get("steps"), list):
                        # Final filter: strip any "Navigate to" lines LLM may have left
                        page["steps"] = [
                            s for s in page["steps"][:12]
                            if not re.match(r'^Navigate\s', s, re.I)
                            and not re.match(r'^https?://', s)
                            and len(s.strip()) > 3
                        ]

                    # URL guard: if LLM url_pattern looks wrong, restore Python-computed value.
                    # The LLM frequently guesses paths like /products, /home, /login that
                    # don't actually exist — Python _target_to_page_name is more reliable.
                    _pname_lower = page.get("name", "").lower()
                    _py_url = _py_url_map.get(_pname_lower, "")
                    if not _py_url:
                        # Fuzzy match: ProductsPage ↔ productspage, or partial containment
                        for _k, _v in _py_url_map.items():
                            if _k in _pname_lower or _pname_lower in _k:
                                _py_url = _v
                                break
                    if _py_url and page.get("url_pattern") != _py_url:
                        _KNOWN_PATHS = {
                            "/", "/inventory.html", "/inventory-item.html",
                            "/cart.html", "/checkout-step-one.html",
                            "/checkout-step-two.html", "/checkout-complete.html",
                        }
                        # Restore python url if: llm picked unknown path AND python has known path
                        if page.get("url_pattern") not in _KNOWN_PATHS and _py_url in _KNOWN_PATHS:
                            page["url_pattern"] = _py_url

                return parsed
    except Exception:
        pass

    # LLM failed — fall back to Python-only result
    if python_config and python_config.get('pages'):
        return python_config

    return parse_natural_language(text)


# ── Validation & Build ────────────────────────────────────────────────────────

def validate_config(data: dict) -> tuple:
    """Returns (cleaned_data, list_of_missing_fields)."""
    missing = []

    if not data.get("start_url"):
        missing.append("start_url — the URL to open in the browser (e.g. https://app.example.com)")
    elif not str(data["start_url"]).startswith("http"):
        data["start_url"] = "https://" + data["start_url"]

    if not data.get("pages"):
        missing.append("pages — at least one page with steps (e.g. 'enter username, click Login')")

    pages = data.get("pages", [])
    for i, page in enumerate(pages):
        if not page.get("name"):
            page["name"] = f"Page{i+1}"
        if not page.get("steps") or len(page["steps"]) == 0:
            missing.append(
                f"steps for {page.get('name', f'page {i+1}')} — what actions to perform"
            )

    return data, missing


def build_config(data: dict, raw_input: str = "") -> AutomationConfig:
    """Convert validated dict to AutomationConfig dataclass."""
    pages = []
    page_list = data.get("pages", [])
    for i, p in enumerate(page_list):
        next_page = page_list[i + 1]["name"] if i + 1 < len(page_list) else ""
        pages.append(PageConfig(
            name=p.get("name", f"Page{i+1}"),
            steps=p.get("steps", []),
            url_pattern=p.get("url_pattern", ""),
            expected_after=p.get("expected_after", ""),
            next_page=next_page,
            test_data=p.get("test_data", {}),
        ))

    return AutomationConfig(
        session_id=data.get("session_id") or str(uuid.uuid4())[:8],
        start_url=data["start_url"],
        pages=pages,
        credentials=data.get("credentials", {}),
        headless=data.get("headless", True),
        global_timeout=data.get("global_timeout", 30000),
        mock_geolocation=data.get("mock_geolocation"),
        raw_input=raw_input,
    )


def process_user_input(user_input: str) -> tuple:
    """
    Master entry point. Accepts raw string (JSON or labeled format or prose).
    Returns (config_or_None, missing_fields, parsed_data_dict).
    """
    # 1. Try JSON
    data = None
    try:
        data = json.loads(user_input)
    except (json.JSONDecodeError, TypeError):
        pass

    # 2. Try labeled format ("URL: / Test Steps: / Test Data JSON:")
    if data is None:
        labeled = _parse_labeled_format(user_input)
        if labeled:
            data = labeled

    # 3. Fall back to regex prose parser
    if data is None:
        data = parse_natural_language(user_input)

    data, missing = validate_config(data)

    if missing:
        return None, missing, data

    config = build_config(data, raw_input=user_input)
    return config, [], data
