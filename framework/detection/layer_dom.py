"""Layer 3: Browser DOM detection via Playwright CDP."""
from __future__ import annotations
import re
from typing import Optional, List
from framework.core.element import Element, BoundingBox, ControlType, DetectionLayer
from framework.core.context import AppContext
from framework.utils.logger import get_logger

log = get_logger("agentui.layer.dom")

# Splits a disambiguated target like "Add to cart button for Sauce Labs
# Backpack" into ("Add to cart button", "Sauce Labs Backpack") — see
# DOMLayer._scoped_context_find. Planner prompt (framework/utils/llm.py
# call_planner) is instructed to phrase repeated-element targets this way.
_CONTEXT_SPLIT_RE = re.compile(r"^(.*\S)\s+(?:for|near|in|within|under|of)\s+(\S.*)$", re.IGNORECASE)

_TAG_TYPE_MAP = {
    "button": ControlType.BUTTON,
    "input": ControlType.INPUT,
    "textarea": ControlType.INPUT,
    "select": ControlType.DROPDOWN,
    "a": ControlType.LINK,
    "table": ControlType.TABLE,
    "img": ControlType.IMAGE,
    "li": ControlType.LISTBOX,
    "ul": ControlType.LISTBOX,
    "nav": ControlType.MENU,
    "label": ControlType.TEXT,
    "p": ControlType.TEXT,
    "span": ControlType.TEXT,
    "h1": ControlType.TEXT,
    "h2": ControlType.TEXT,
    "h3": ControlType.TEXT,
}


class DOMLayer:
    """Playwright DOM-based element detection with full selector strategy cascade."""

    def find(self, target: str, action: str, context: AppContext) -> Optional[Element]:
        page = context.browser.page_object if context.browser else None
        if not page:
            return None

        # A target naming a specific item among several repeated/duplicate
        # elements (e.g. "Add to cart button for Sauce Labs Backpack" when
        # the page has 6 products, each with its own otherwise-identical "Add
        # to cart" button) must be scoped to that one item, not matched
        # against the whole page — page.locator("button:has-text('Add to
        # cart')").first would always grab the FIRST product's button
        # regardless of which one the goal actually asked for. Try this
        # before the generic strategies below since an explicit disambiguator
        # should always win.
        el = self._scoped_context_find(page, target, action)
        if el:
            return el

        strategies = self._build_strategies(target, action)

        for selector in strategies:
            try:
                loc = page.locator(selector)
                count = loc.count()
                if count > 0:
                    el_handle = loc.first
                    return self._locator_to_element(el_handle, selector, target)
            except Exception:
                continue

        # Playwright semantic API fallback: case-insensitive, works where CSS
        # attribute selectors fail (e.g. target="username" vs placeholder="Username",
        # or id="user-name" with a hyphen the target doesn't have). These APIs
        # match by ARIA accessible name / placeholder text / associated label text,
        # all case-insensitively when exact=False.
        el = self._semantic_api_find(page, target, action)
        if el:
            return el

        # Last resort: Playwright accessibility snapshot + name fuzzy match
        return self._accessibility_snapshot_find(page, target, action)

    def find_all(self, context: AppContext) -> List[Element]:
        page = context.browser.page_object if context.browser else None
        if not page:
            return []
        elements = []
        try:
            snapshot = page.accessibility.snapshot(interesting_only=True)
            if snapshot:
                self._flatten_snapshot(snapshot, elements)
        except Exception:
            pass
        return elements

    # ── Repeated-element disambiguation ─────────────────────────────────────

    @staticmethod
    def _xpath_literal(text: str) -> str:
        """XPath 1.0 has no escape char for quotes inside a string literal —
        if text contains a quote, wrap it via concat() instead."""
        if "'" not in text:
            return f"'{text}'"
        if '"' not in text:
            return f'"{text}"'
        parts = text.split("'")
        return "concat(" + ", \"'\", ".join(f"'{p}'" for p in parts) + ")"

    @staticmethod
    def _scoped_context_find(page, target: str, action: str) -> Optional[Element]:
        """Resolve 'element_phrase for context_phrase' (e.g. "Add to cart
        button for Sauce Labs Backpack") without page-specific knowledge.

        Two strategies are tried in order:

        A) JS DOM-walk — iterates every button/link whose accessible name
           matches *element_text* (suffix-stripped phrase) and walks up ≤10
           ancestor elements to check whether any ancestor's textContent
           contains *context_phrase*.  Returns the first such button with a
           compound xpath= selector so the locator is re-evaluated against the
           live DOM at click time rather than relying on frozen bbox coords.

        B) XPath container — finds the deepest ancestor element that both
           contains *context_phrase* text AND has interactive children, then
           searches for a matching button within it.  Returns a compound
           xpath= selector for the same staleness-safe reason.
        """
        m = _CONTEXT_SPLIT_RE.match(target.strip())
        if not m:
            return None
        element_phrase, context_phrase = m.group(1).strip(), m.group(2).strip()
        if not element_phrase or not context_phrase:
            return None

        # Strip trailing structural-hint words that the planner appends to
        # describe the role ("Add to cart **button**", "username **field**").
        # These words are NOT part of the on-page text so :has-text() with the
        # full phrase never matches; we need the bare content words only.
        _STRUCTURAL = {"button", "btn", "field", "input", "box", "icon",
                       "link", "label", "element", "checkbox", "dropdown",
                       "item", "option", "control", "widget"}
        words = element_phrase.split()
        while words and words[-1].lower() in _STRUCTURAL:
            words.pop()
        element_text = " ".join(words) if words else element_phrase

        context_xpath = DOMLayer._xpath_literal(context_phrase)
        el_xpath      = DOMLayer._xpath_literal(element_text)

        # Compound xpath= that encodes both the container and the element.
        # Playwright evaluates this FRESH at click time → immune to bbox
        # staleness when a previous step mutated the DOM (e.g. one "Add to
        # cart" button became "Remove", shifting viewport coordinates).
        compound_xpath = (
            f"xpath=((//*[contains(normalize-space(.), {context_xpath})]"
            f"[count(.//button) + count(.//a) + count(.//input) > 0])[last()]"
            f"//button[contains(normalize-space(.), {el_xpath})]"
            f" | "
            f"(//*[contains(normalize-space(.), {context_xpath})]"
            f"[count(.//button) + count(.//a) + count(.//input) > 0])[last()]"
            f"//a[contains(normalize-space(.), {el_xpath})])[1]"
        )

        # ── Strategy A: JS DOM-walk ──────────────────────────────────────────
        # Walk up DOM ancestors from each candidate button/link to find which
        # one is inside the context item's card/row.  This works on any page
        # layout without knowing class names or nesting depth.
        _js_has_ancestor_text = """
            (el, ctx) => {
                let n = el;
                for (let i = 0; i < 10; i++) {
                    n = n.parentElement;
                    if (!n) return false;
                    if (n.textContent && n.textContent.toLowerCase().indexOf(ctx) !== -1)
                        return true;
                }
                return false;
            }
        """
        ctx_lower = context_phrase.lower()
        try:
            for candidates in (
                page.get_by_role("button", name=element_text, exact=False),
                page.get_by_role("button", name=element_phrase, exact=False),
                page.locator(f"button:has-text('{element_text}')"),
                page.get_by_role("link", name=element_text, exact=False),
            ):
                try:
                    n = candidates.count()
                except Exception:
                    continue
                if n == 0:
                    continue
                for i in range(min(n, 20)):
                    btn = candidates.nth(i)
                    try:
                        if not btn.evaluate(_js_has_ancestor_text, ctx_lower):
                            continue
                        # Prefer a stable CSS selector (id / data-test) so
                        # selectors survive minor DOM reorders.  Fall back to
                        # the compound xpath= built above.
                        btn_id        = btn.get_attribute("id") or ""
                        btn_data_test = btn.get_attribute("data-test") or ""
                        selector = (f"#{btn_id}"                  if btn_id        else
                                    f"[data-test='{btn_data_test}']" if btn_data_test else
                                    compound_xpath)
                        return DOMLayer._locator_to_element(btn, selector, target)
                    except Exception:
                        continue
        except Exception as e:
            log.debug(f"Scoped DOM-walk failed for '{target}': {e}")

        # ── Strategy B: XPath container → scoped search ─────────────────────
        try:
            container = page.locator(
                f"xpath=(//*[contains(normalize-space(.), {context_xpath})]"
                f"[count(.//button) + count(.//a) + count(.//input) > 0])[last()]"
            )
            if container.count() == 0:
                return None
            for role_sel in (
                f"button:has-text('{element_text}')",    # stripped (e.g. "Add to cart")
                f"button:has-text('{element_phrase}')",  # original, just in case
                f"a:has-text('{element_text}')",
                f"a:has-text('{element_phrase}')",
                f"[role='button']:has-text('{element_text}')",
                "button",
                "a",
            ):
                try:
                    loc = container.locator(role_sel)
                    if loc.count() > 0:
                        # Return compound_xpath as selector so the locator is
                        # re-evaluated at click time (not frozen bbox coords).
                        return DOMLayer._locator_to_element(loc.first, compound_xpath, target)
                except Exception:
                    continue
        except Exception as e:
            log.debug(f"Scoped context find failed for '{target}': {e}")
        return None

    # ── Strategy builder ───────────────────────────────────────────────────

    # Words that describe an element's role rather than its visible text.
    # Stripped before building href / text-match selectors so "cart link"
    # → "cart" → a[href*='cart'] finds the shopping-cart icon even when the
    # anchor has no visible text label.
    _STRUCTURAL_WORDS = {
        "button", "btn", "field", "input", "box", "icon", "link",
        "label", "element", "checkbox", "dropdown", "item", "option",
        "control", "widget",
    }

    @staticmethod
    def _build_strategies(target: str, action: str) -> List[str]:
        # Strip trailing structural hint words to expose the bare content
        # phrase that actually appears on-page (e.g. "cart link" → "cart").
        words = target.split()
        while words and words[-1].lower() in DOMLayer._STRUCTURAL_WORDS:
            words.pop()
        bare = " ".join(words) if words else target

        strategies = [
            # Exact attribute matches (most stable)
            f"[id='{target}']",
            f"[name='{target}']",
            f"[data-testid='{target}']",
            f"[data-test='{target}']",
            f"[aria-label='{target}']",
            f"[placeholder='{target}']",
            f"[title='{target}']",
        ]

        # When a structural suffix was stripped (e.g. "cart link" → "cart"),
        # prioritise href-based lookup BEFORE text-match. This correctly finds
        # icon-only navigation links (shopping-cart, home, etc.) that have no
        # visible text but always have href="/cart" or similar.
        if bare and bare != target and action in ("click",):
            strategies += [
                f"a[href*='{bare}']",
                f"[href*='{bare}']",
                f"[aria-label*='{bare}' i]",
                f"[title*='{bare}' i]",
            ]

        strategies += [
            # Text content matches
            f"text='{target}'",
            f"button:has-text('{target}')",
            f"a:has-text('{target}')",
            f"label:has-text('{target}')",
            # Partial matches
            f"[aria-label*='{target}']",
            f"[placeholder*='{target}']",
        ]

        # For click actions, include role-based selectors
        if action in ("click", "check"):
            strategies.extend([
                f"role=button[name='{target}']",
                f"role=link[name='{target}']",
                f"role=checkbox[name='{target}']",
                f"role=radio[name='{target}']",
            ])
        if action in ("type", "fill"):
            strategies.extend([
                f"role=textbox[name='{target}']",
                f"role=searchbox[name='{target}']",
            ])
        return strategies

    @staticmethod
    def _semantic_api_find(page, target: str, action: str) -> Optional[Element]:
        """Try Playwright's semantic built-in locators (get_by_placeholder,
        get_by_role, get_by_label) which match case-insensitively and
        handle accessible-name computation — covering common mismatches
        like target='username' vs placeholder='Username', or a label
        'Username' pointing to an input whose id contains a hyphen."""
        candidates = []
        # get_by_placeholder: case-insensitive partial match — most reliable
        # for inputs where the placeholder IS the visible label (very common)
        candidates.append(("placeholder", page.get_by_placeholder(target, exact=False)))
        # get_by_label: matches <label>text</label> that wraps or points to an input
        candidates.append(("label", page.get_by_label(target, exact=False)))
        if action in ("type", "fill"):
            candidates.append(("textbox", page.get_by_role("textbox", name=target, exact=False)))
            candidates.append(("searchbox", page.get_by_role("searchbox", name=target, exact=False)))
        elif action in ("click", "check"):
            candidates.append(("button", page.get_by_role("button", name=target, exact=False)))
            candidates.append(("checkbox", page.get_by_role("checkbox", name=target, exact=False)))
            candidates.append(("radio", page.get_by_role("radio", name=target, exact=False)))
            candidates.append(("link", page.get_by_role("link", name=target, exact=False)))

        for hint, loc in candidates:
            try:
                if loc.count() > 0:
                    # Build a stable CSS selector from the first match's id/name attrs
                    el_id = loc.first.get_attribute("id")
                    el_name = loc.first.get_attribute("name")
                    if el_id:
                        selector = f"#{el_id}"
                    elif el_name:
                        selector = f"[name='{el_name}']"
                    else:
                        # No stable ID/name — fall back to the locator itself
                        selector = f"[placeholder*='{target}' i]"
                    result = DOMLayer._locator_to_element(loc.first, selector, target)
                    if result:
                        return result
            except Exception:
                continue
        return None

    @staticmethod
    def _accessibility_snapshot_find(page, target: str, action: str) -> Optional[Element]:
        """Use Playwright accessibility snapshot + LLM semantic matching."""
        try:
            snapshot = page.accessibility.snapshot(interesting_only=True)
            if not snapshot:
                return None

            nodes = []
            def collect(node, depth=0):
                if depth > 5:
                    return
                name = node.get("name", "")
                role = node.get("role", "")
                if name:
                    nodes.append({"name": name, "role": role})
                for child in node.get("children", []):
                    collect(child, depth + 1)

            collect(snapshot)

            # Simple fuzzy match
            target_lower = target.lower()
            for node in nodes:
                if target_lower in node["name"].lower():
                    selector = f"[aria-label*='{node['name']}']"
                    try:
                        loc = page.locator(selector).first
                        return DOMLayer._locator_to_element(loc, selector, target)
                    except Exception:
                        pass
        except Exception as e:
            log.debug(f"Accessibility snapshot search failed: {e}")
        return None

    @staticmethod
    def _locator_to_element(locator, selector: str, name: str) -> Optional[Element]:
        try:
            bbox_dict = locator.bounding_box()
            bbox = None
            if bbox_dict:
                bbox = BoundingBox(
                    int(bbox_dict["x"]),
                    int(bbox_dict["y"]),
                    int(bbox_dict["width"]),
                    int(bbox_dict["height"]),
                )
            tag = locator.evaluate("el => el.tagName.toLowerCase()") if bbox_dict else ""
            return Element(
                name=name,
                detection_layer=DetectionLayer.DOM,
                control_type=_TAG_TYPE_MAP.get(tag, ControlType.UNKNOWN),
                bbox=bbox,
                css_selector=selector,
                tag_name=tag,
                raw={"selector": selector},
            )
        except Exception:
            return None

    @staticmethod
    def _flatten_snapshot(node: dict, out: List[Element], depth: int = 0) -> None:
        if depth > 6:
            return
        name = node.get("name", "")
        role = node.get("role", "")
        if name and role not in ("none", "generic", "presentation"):
            out.append(Element(
                name=name,
                detection_layer=DetectionLayer.DOM,
                control_type=_TAG_TYPE_MAP.get(role, ControlType.UNKNOWN),
                aria_label=node.get("description", ""),
                raw=node,
            ))
        for child in node.get("children", []):
            DOMLayer._flatten_snapshot(child, out, depth + 1)
