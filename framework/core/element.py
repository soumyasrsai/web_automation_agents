"""Element model: unified representation of any UI control across all detection layers."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional, Tuple, Dict, Any, List
from enum import Enum


class DetectionLayer(str, Enum):
    KG_CACHE = "kg_cache"
    UIA = "uia"
    DOM = "dom"
    NATIVE_API = "native_api"
    OMNIPARSER = "omniparser"
    VISION_LLM = "vision_llm"
    OCR = "ocr"
    UNKNOWN = "unknown"


class ControlType(str, Enum):
    BUTTON = "button"
    INPUT = "input"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    DROPDOWN = "dropdown"
    LINK = "link"
    TEXT = "text"
    IMAGE = "image"
    TABLE = "table"
    TREE = "tree"
    MENU = "menu"
    DIALOG = "dialog"
    SCROLLBAR = "scrollbar"
    TAB = "tab"
    TOOLBAR = "toolbar"
    LISTBOX = "listbox"
    COMBOBOX = "combobox"
    CUSTOM = "custom"
    UNKNOWN = "unknown"


@dataclass
class BoundingBox:
    """Screen-space bounding rectangle (pixels, absolute coordinates)."""
    x: int
    y: int
    width: int
    height: int

    @property
    def center(self) -> Tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    def contains(self, px: int, py: int) -> bool:
        return self.x <= px <= self.right and self.y <= py <= self.bottom

    def to_dict(self) -> Dict[str, int]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}

    @classmethod
    def from_dict(cls, d: Dict[str, int]) -> "BoundingBox":
        return cls(d["x"], d["y"], d["width"], d["height"])

    @classmethod
    def from_xyxy(cls, x1: int, y1: int, x2: int, y2: int) -> "BoundingBox":
        return cls(x1, y1, x2 - x1, y2 - y1)


@dataclass
class Element:
    """
    Unified UI element produced by any detection layer.

    All fields are optional because different layers provide different metadata.
    The framework always has at least: name, bbox, and detection_layer.
    """
    name: str
    detection_layer: DetectionLayer = DetectionLayer.UNKNOWN
    control_type: ControlType = ControlType.UNKNOWN
    bbox: Optional[BoundingBox] = None

    # Accessibility / UIA properties
    automation_id: Optional[str] = None
    class_name: Optional[str] = None
    native_handle: Optional[int] = None
    is_enabled: bool = True
    is_visible: bool = True
    value: Optional[str] = None
    accelerator_key: Optional[str] = None

    # DOM / browser properties
    css_selector: Optional[str] = None
    xpath: Optional[str] = None
    aria_label: Optional[str] = None
    data_testid: Optional[str] = None
    tag_name: Optional[str] = None
    html_id: Optional[str] = None
    href: Optional[str] = None

    # SAP properties
    sap_id: Optional[str] = None

    # Vision properties (OmniParser / LLM)
    confidence: float = 1.0
    visual_label: Optional[str] = None

    # OCR properties
    ocr_text: Optional[str] = None

    # Raw source data from the detection layer
    raw: Dict[str, Any] = field(default_factory=dict)

    def click_point(self) -> Tuple[int, int]:
        """Returns the (x, y) point to click on this element."""
        if self.bbox:
            return self.bbox.center
        raise ValueError(f"Element '{self.name}' has no bounding box — cannot compute click point")

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "name": self.name,
            "detection_layer": self.detection_layer.value,
            "control_type": self.control_type.value,
            "confidence": self.confidence,
        }
        if self.bbox:
            d["bbox"] = self.bbox.to_dict()
        if self.automation_id:
            d["automation_id"] = self.automation_id
        if self.css_selector:
            d["css_selector"] = self.css_selector
        if self.sap_id:
            d["sap_id"] = self.sap_id
        return d


@dataclass
class ElementList:
    """Collection of elements parsed from a single screen scan."""
    elements: List[Element] = field(default_factory=list)
    screenshot_hash: str = ""
    timestamp: float = 0.0
    app_name: str = ""

    def find_by_name(self, name: str, fuzzy: bool = True) -> Optional[Element]:
        name_lower = name.lower()
        for el in self.elements:
            el_name = (el.name or "").lower()
            if fuzzy:
                if name_lower in el_name or el_name in name_lower:
                    return el
            else:
                if el_name == name_lower:
                    return el
        return None

    def find_by_type(self, control_type: ControlType) -> List[Element]:
        return [el for el in self.elements if el.control_type == control_type]

    def find_by_automation_id(self, aid: str) -> Optional[Element]:
        for el in self.elements:
            if el.automation_id == aid:
                return el
        return None

    def find_by_sap_id(self, sap_id: str) -> Optional[Element]:
        for el in self.elements:
            if el.sap_id == sap_id:
                return el
        return None

    def __len__(self) -> int:
        return len(self.elements)
