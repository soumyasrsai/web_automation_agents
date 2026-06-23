"""
agents/scenario_engine.py — ScenarioEngine
Deterministic test data generator for UI automation.

Analyzes DOM locators to detect form field semantics, then generates
all 8 standard test scenarios without any LLM dependency.

Used by TestDataAgent as a guaranteed baseline that is then
optionally enriched by LLM for page-specific edge cases.
"""
from __future__ import annotations
import re

# ── Standard scenario keys ────────────────────────────────────────────────────
SCENARIOS = (
    "happy_path",
    "empty_submit",
    "boundary_values",
    "invalid_format",
    "special_characters",
    "unicode_data",
    "sql_injection",
    "xss_payload",
)

# ── Element types that are not form inputs (skip for data generation) ─────────
_SKIP_TYPES = frozenset({
    "button", "submit", "reset", "image", "link",
    "iframe", "frame", "hidden",
})

# ── Field-type detection patterns (ordered: most specific first) ───────────────
_FIELD_PATTERNS: list[tuple[str, str]] = [
    (r"first[\s_-]?name|fname|given[\s_-]?name",                "first_name"),
    (r"last[\s_-]?name|lname|surname|family[\s_-]?name",        "last_name"),
    (r"full[\s_-]?name|display[\s_-]?name",                     "full_name"),
    (r"e-?mail",                                                  "email"),
    (r"pass(word|phrase)?|pwd\b",                                 "password"),
    (r"user[\s_-]?name|login[\s_-]?name|account[\s_-]?name",    "username"),
    (r"phone|mobile|cell|tel(ephone)?",                          "phone"),
    (r"street|address\b|addr\b",                                  "address"),
    (r"\bcity\b|town\b",                                          "city"),
    (r"zip\b|postal|postcode",                                    "zip"),
    (r"country\b|nation\b",                                       "country"),
    (r"\bage\b",                                                   "age"),
    (r"birth|dob\b|date[\s_-]?of[\s_-]?birth",                  "date"),
    (r"search\b|query\b|\bq\b",                                   "search"),
    (r"message|comment|note\b|description|feedback",              "message"),
    (r"\burl\b|website\b|homepage\b",                             "url"),
    (r"number\b|amount\b|quantity|qty\b|count\b",                 "number"),
    (r"code\b|coupon|promo\b|voucher",                            "code"),
    (r"company|organization|org\b|employer",                      "company"),
    (r"title\b|salutation|prefix\b",                              "title"),
]

# ── Per-semantic, per-scenario test values ────────────────────────────────────
_DATA: dict[str, dict[str, str]] = {
    "first_name": {
        "happy_path":         "John",
        "empty_submit":       "",
        "boundary_values":    "A",
        "invalid_format":     "J0hn123!",
        "special_characters": "O'Brien",
        "unicode_data":       "约翰",
        "sql_injection":      "' OR 1=1--",
        "xss_payload":        "<script>alert(1)</script>",
    },
    "last_name": {
        "happy_path":         "Doe",
        "empty_submit":       "",
        "boundary_values":    "Z",
        "invalid_format":     "D0e!!!",
        "special_characters": "García-López",
        "unicode_data":       "Дое",
        "sql_injection":      "'; DROP TABLE users;--",
        "xss_payload":        "<img src=x onerror=alert(1)>",
    },
    "full_name": {
        "happy_path":         "John Doe",
        "empty_submit":       "",
        "boundary_values":    "AB",
        "invalid_format":     "John123!",
        "special_characters": "O'Brien García",
        "unicode_data":       "约翰 道",
        "sql_injection":      "John' OR '1'='1",
        "xss_payload":        '<script>alert("xss")</script>',
    },
    "email": {
        "happy_path":         "john.doe@example.com",
        "empty_submit":       "",
        "boundary_values":    "a@b.co",
        "invalid_format":     "not-an-email",
        "special_characters": "john.o+tag@example.com",
        "unicode_data":       "тест@example.com",
        "sql_injection":      "admin'@example.com' OR '1'='1",
        "xss_payload":        "<script>alert(1)</script>@x.com",
    },
    "password": {
        "happy_path":         "Str0ng@Pass!2024",
        "empty_submit":       "",
        "boundary_values":    "A1!",
        "invalid_format":     "weak",
        "special_characters": "P@ss'W0rd!",
        "unicode_data":       "Пароль@123!",
        "sql_injection":      "' OR '1'='1' --",
        "xss_payload":        "<img src=x onerror=alert(1)>",
    },
    "username": {
        "happy_path":         "john_doe_2024",
        "empty_submit":       "",
        "boundary_values":    "ab",
        "invalid_format":     "john doe!@#",
        "special_characters": "john_o_brien",
        "unicode_data":       "пользователь",
        "sql_injection":      "admin'--",
        "xss_payload":        "<script>alert(1)</script>",
    },
    "phone": {
        "happy_path":         "+1-555-010-0000",
        "empty_submit":       "",
        "boundary_values":    "1",
        "invalid_format":     "not-a-phone!!",
        "special_characters": "+44 (0)20 7946 0958",
        "unicode_data":       "+١٢٣٤٥٦٧٨٩٠",
        "sql_injection":      "+1'; DROP TABLE--",
        "xss_payload":        "<script>1</script>",
    },
    "address": {
        "happy_path":         "123 Main Street",
        "empty_submit":       "",
        "boundary_values":    "1 A",
        "invalid_format":     "!!!@@@###",
        "special_characters": "123 O'Brien Ave, Apt #4B",
        "unicode_data":       "北京市朝阳区建国路1号",
        "sql_injection":      "123' OR '1'='1",
        "xss_payload":        "<script>alert(document.cookie)</script>",
    },
    "city": {
        "happy_path":         "New York",
        "empty_submit":       "",
        "boundary_values":    "LA",
        "invalid_format":     "City_123!!!",
        "special_characters": "São Paulo",
        "unicode_data":       "東京",
        "sql_injection":      "NYC'; DROP TABLE cities--",
        "xss_payload":        '<b onclick=alert(1)>city</b>',
    },
    "zip": {
        "happy_path":         "10001",
        "empty_submit":       "",
        "boundary_values":    "1",
        "invalid_format":     "ABCDE",
        "special_characters": "10001-1234",
        "unicode_data":       "〒100-0001",
        "sql_injection":      "10001' OR 1=1--",
        "xss_payload":        "<script>1</script>",
    },
    "country": {
        "happy_path":         "United States",
        "empty_submit":       "",
        "boundary_values":    "US",
        "invalid_format":     "12345",
        "special_characters": "Côte d'Ivoire",
        "unicode_data":       "日本",
        "sql_injection":      "US'; DROP TABLE countries--",
        "xss_payload":        "<script>alert(1)</script>",
    },
    "age": {
        "happy_path":         "25",
        "empty_submit":       "",
        "boundary_values":    "0",
        "invalid_format":     "-1",
        "special_characters": "25",
        "unicode_data":       "二十五",
        "sql_injection":      "25 OR 1=1",
        "xss_payload":        "<script>25</script>",
    },
    "date": {
        "happy_path":         "1990-01-15",
        "empty_submit":       "",
        "boundary_values":    "2000-01-01",
        "invalid_format":     "32/13/1990",
        "special_characters": "1990-01-15",
        "unicode_data":       "١٩٩٠-٠١-١٥",
        "sql_injection":      "1990-01-01' OR '1'='1",
        "xss_payload":        "<script>alert(new Date())</script>",
    },
    "search": {
        "happy_path":         "test product",
        "empty_submit":       "",
        "boundary_values":    "a",
        "invalid_format":     "!@#$%^&*()",
        "special_characters": "O'Brien & Co.",
        "unicode_data":       "搜索词",
        "sql_injection":      "' UNION SELECT * FROM products--",
        "xss_payload":        "<script>alert(document.cookie)</script>",
    },
    "message": {
        "happy_path":         "This is a test automation message.",
        "empty_submit":       "",
        "boundary_values":    "X",
        "invalid_format":     "",
        "special_characters": "Hello O'Brien! <Tags> & Symbols.",
        "unicode_data":       "こんにちは世界 — Привет мир — 你好世界",
        "sql_injection":      "'; INSERT INTO messages (body) VALUES ('pwned');--",
        "xss_payload":        "<iframe src=//evil.com onload=alert(1)>",
    },
    "url": {
        "happy_path":         "https://example.com",
        "empty_submit":       "",
        "boundary_values":    "a.co",
        "invalid_format":     "not a url at all",
        "special_characters": "https://example.com/path?q=test&lang=en#section",
        "unicode_data":       "https://例え.jp/テスト",
        "sql_injection":      "https://x.com/' OR 1=1--",
        "xss_payload":        "javascript:alert(document.domain)",
    },
    "number": {
        "happy_path":         "42",
        "empty_submit":       "",
        "boundary_values":    "0",
        "invalid_format":     "not-a-number",
        "special_characters": "+42",
        "unicode_data":       "四十二",
        "sql_injection":      "42; DROP TABLE orders--",
        "xss_payload":        "<script>42</script>",
    },
    "code": {
        "happy_path":         "PROMO2024",
        "empty_submit":       "",
        "boundary_values":    "X",
        "invalid_format":     "invalid code !!!",
        "special_characters": "PROMO'2024",
        "unicode_data":       "ПРОМО24",
        "sql_injection":      "' OR 1=1--",
        "xss_payload":        "<script>alert(1)</script>",
    },
    "company": {
        "happy_path":         "Acme Corporation",
        "empty_submit":       "",
        "boundary_values":    "Co",
        "invalid_format":     "1234!@#$",
        "special_characters": "O'Brien & Co., Ltd.",
        "unicode_data":       "株式会社テスト",
        "sql_injection":      "Acme'; DROP TABLE companies--",
        "xss_payload":        "<img src=x onerror=alert(1)>",
    },
    "title": {
        "happy_path":         "Mr",
        "empty_submit":       "",
        "boundary_values":    "X",
        "invalid_format":     "123!!!",
        "special_characters": "Mr.",
        "unicode_data":       "مستر",
        "sql_injection":      "Mr'; DROP--",
        "xss_payload":        "<script>alert(1)</script>",
    },
    # Generic fallback for any unrecognized field
    "text": {
        "happy_path":         "test value",
        "empty_submit":       "",
        "boundary_values":    "x",
        "invalid_format":     "!@#$%^&*()",
        "special_characters": "O'Brien & Co. <test>",
        "unicode_data":       "测试值 тест テスト",
        "sql_injection":      "' OR 1=1--",
        "xss_payload":        "<script>alert(document.cookie)</script>",
    },
}


# ── Public API ────────────────────────────────────────────────────────────────

def detect_semantic(label: str, elem_type: str = "") -> str:
    """
    Detect the semantic type of a form field.
    HTML type attribute takes precedence; then label pattern matching.
    """
    t = elem_type.lower()
    if t == "email":    return "email"
    if t == "password": return "password"
    if t in ("tel", "phone"): return "phone"
    if t == "number":   return "number"
    if t in ("date", "datetime-local", "datetime"): return "date"
    if t == "url":      return "url"

    label_lower = label.lower()
    for pattern, semantic in _FIELD_PATTERNS:
        if re.search(pattern, label_lower):
            return semantic
    return "text"


def label_to_key(label: str) -> str:
    """Convert a display label to a snake_case dict key. 'First Name' → 'first_name'"""
    return re.sub(r"[^a-z0-9]+", "_", label.strip().lower()).strip("_") or "field"


def build_scenarios(
    locators: list,
    user_test_data: dict = None,
    active_scenarios: list = None,
) -> dict:
    """
    Build standard test scenarios from DOM locators.

    Args:
        locators:         list of dicts from db.get_locators()
        user_test_data:   {field: value} for happy_path seeding
        active_scenarios: explicit list of scenario names to build;
                          defaults to all 8 when None.

    Returns:
        {scenario_name: {field_key: value, ...}, ...}
    """
    user_test_data = user_test_data or {}

    # Determine which standard scenarios to build
    if active_scenarios:
        build_set = [s for s in active_scenarios if s in SCENARIOS]
        # happy_path is always included as baseline anchor
        if "happy_path" not in build_set:
            build_set = ["happy_path"] + build_set
    else:
        build_set = list(SCENARIOS)

    # Collect input fields — skip non-interactive element types
    input_fields: list[tuple[str, str]] = []
    seen_keys: set[str] = set()

    for loc in locators:
        elem_type = (loc.get("type") or loc.get("element_type") or "").lower()
        if elem_type in _SKIP_TYPES:
            continue
        label = (loc.get("label") or "").strip()
        if not label:
            continue
        field_key = label_to_key(label)
        if field_key in seen_keys:
            continue
        seen_keys.add(field_key)
        semantic = detect_semantic(label, elem_type)
        input_fields.append((field_key, semantic))

    scenarios: dict[str, dict] = {s: {} for s in build_set}

    for field_key, semantic in input_fields:
        template = _DATA.get(semantic, _DATA["text"])
        for scenario in build_set:
            if scenario == "happy_path":
                val = (
                    user_test_data.get(field_key)
                    or user_test_data.get(semantic)
                    or template["happy_path"]
                )
                scenarios[scenario][field_key] = str(val)
            else:
                scenarios[scenario][field_key] = template.get(scenario, "")

    # If no input fields detected (all buttons/links), seed from user_test_data
    if not input_fields and user_test_data:
        scenarios["happy_path"] = {k: str(v) for k, v in user_test_data.items()}

    return scenarios


def normalize_llm_response(raw: object) -> dict:
    """
    Normalize any shape of LLM JSON output into {scenario: {field: value}}.

    Handles all common LLM structural mistakes:
      ✓ Flat dict           {"happy_path": {...}, "empty_submit": {...}}
      ✓ List wrapper        {"test_scenarios": [{"name": "happy_path", ...}]}
      ✓ Direct list         [{"name": "happy_path", ...}]
      ✓ Nested wrapper      {"scenarios": {"happy_path": {...}}}
      ✓ Single scenario     {"first_name": "John", ...}  (treated as happy_path)
    """
    # Already a list — items expected to have 'name' key
    if isinstance(raw, list):
        result: dict = {}
        for item in raw:
            if not isinstance(item, dict):
                continue
            name = (item.pop("name", None) or item.pop("scenario", None)
                    or item.pop("type", None) or item.pop("scenario_name", None))
            if name and isinstance(name, str):
                result[name] = {k: v for k, v in item.items()}
        return result

    if not isinstance(raw, dict):
        return {}

    # Already correctly shaped: at least one known scenario key at top level
    if any(k in raw for k in SCENARIOS):
        return raw

    # Wrapper key containing a list: {"test_scenarios": [...]}
    for wrapper in ("test_scenarios", "scenarios", "data", "test_data", "results", "items"):
        inner = raw.get(wrapper)
        if isinstance(inner, list):
            return normalize_llm_response(inner)
        if isinstance(inner, dict) and any(k in inner for k in SCENARIOS):
            return inner

    # Nothing matched — return as-is (will be a no-op merge)
    return raw


def merge_llm_into_baseline(baseline: dict, llm_data: dict) -> dict:
    """
    Merge LLM-generated enhancements into the deterministic baseline.

    Rules:
    - Baseline structure is authoritative (we never delete a scenario)
    - LLM values overwrite baseline only when non-empty and string-typed
    - Numeric LLM values are cast to str
    - New scenarios from LLM are added only if they match a known SCENARIOS key
    """
    for scenario in SCENARIOS:
        llm_fields = llm_data.get(scenario)
        if not isinstance(llm_fields, dict):
            continue
        if scenario not in baseline:
            baseline[scenario] = {}
        for field, val in llm_fields.items():
            if isinstance(val, str) and val:
                baseline[scenario][field] = val
            elif isinstance(val, (int, float)):
                baseline[scenario][field] = str(val)
    return baseline
