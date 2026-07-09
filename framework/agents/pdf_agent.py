"""PDF Agent: digital extraction, OCR, form filling, manipulation."""
from __future__ import annotations
from pathlib import Path
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.pdf")


class PDFAgent:
    def __init__(self, file_path: str = ""):
        self.file_path = file_path

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "extract_text":     self.extract_text,
            "extract_tables":   self.extract_tables,
            "extract_fields":   self.extract_fields_llm,
            "fill_form":        self.fill_form,
            "read_form":        self.read_form_fields,
            "merge":            self.merge_pdfs,
            "split":            self.split_pdf,
            "encrypt":          self.encrypt,
            "decrypt":          self.decrypt,
            "to_image":         self.to_images,
            "watermark":        self.add_watermark,
            "ocr":              self.ocr_pdf,
            "get_page_count":   self.get_page_count,
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown PDF action: {action}"}

    def extract_text(self, _="", pages: str = "") -> Dict[str, Any]:
        try:
            import fitz  # pymupdf
            doc = fitz.open(self.file_path)
            text = ""
            page_range = self._parse_page_range(pages, doc.page_count)
            for i in page_range:
                text += doc[i].get_text() + "\n"
            return {"success": True, "extracted": text}
        except ImportError:
            return self._extract_text_fallback()
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": ""}

    def _extract_text_fallback(self) -> Dict[str, Any]:
        try:
            import pdfplumber
            with pdfplumber.open(self.file_path) as pdf:
                text = "\n".join(page.extract_text() or "" for page in pdf.pages)
            return {"success": True, "extracted": text}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": ""}

    def extract_tables(self, _="", __="") -> Dict[str, Any]:
        try:
            import pdfplumber
            tables = []
            with pdfplumber.open(self.file_path) as pdf:
                for page in pdf.pages:
                    page_tables = page.extract_tables()
                    tables.extend(page_tables)
            return {"success": True, "extracted": tables}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def extract_fields_llm(self, fields_spec: str, _="") -> Dict[str, Any]:
        """Use Claude Vision to extract structured fields from a PDF."""
        try:
            images = self.to_images("", "")
            if not images.get("success"):
                text_result = self.extract_text()
                return self._extract_from_text(text_result.get("extracted", ""), fields_spec)

            image_paths = images.get("extracted", [])
            fields = [f.strip() for f in fields_spec.split(",") if f.strip()]

            from framework.vision.vision_llm import extract_data_from_screen
            all_data = {}
            for img_path in image_paths[:5]:  # limit to 5 pages
                page_data = extract_data_from_screen(img_path, fields)
                for k, v in page_data.items():
                    if v and k not in all_data:
                        all_data[k] = v

            return {"success": True, "extracted": all_data}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": {}}

    def _extract_from_text(self, text: str, fields_spec: str) -> Dict[str, Any]:
        try:
            from framework.utils.llm import call_llm
            import json
            fields = [f.strip() for f in fields_spec.split(",") if f.strip()]
            raw = call_llm(
                system="Extract the requested fields from this document text. Return JSON.",
                user=f"Fields: {fields}\n\nText:\n{text[:8000]}",
                json_response=True,
                max_tokens=1024,
            )
            return {"success": True, "extracted": json.loads(raw)}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": {}}

    def fill_form(self, field_map_json: str, _="") -> Dict[str, Any]:
        try:
            import json, pypdf
            field_map = json.loads(field_map_json)
            reader = pypdf.PdfReader(self.file_path)
            writer = pypdf.PdfWriter()
            writer.append(reader)
            writer.update_page_form_field_values(writer.pages[0], field_map)
            out_path = self.file_path.replace(".pdf", "_filled.pdf")
            with open(out_path, "wb") as f:
                writer.write(f)
            return {"success": True, "extracted": out_path}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def read_form_fields(self, _="", __="") -> Dict[str, Any]:
        try:
            import pypdf
            reader = pypdf.PdfReader(self.file_path)
            fields = reader.get_fields() or {}
            data = {k: str(v.get("/V", "")) for k, v in fields.items()}
            return {"success": True, "extracted": data}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": {}}

    def merge_pdfs(self, pdf_paths: str, output: str = "") -> Dict[str, Any]:
        try:
            import pypdf
            paths = [p.strip() for p in pdf_paths.split(",")]
            writer = pypdf.PdfWriter()
            for p in paths:
                writer.append(p)
            out = output or "merged.pdf"
            with open(out, "wb") as f:
                writer.write(f)
            return {"success": True, "extracted": out}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def split_pdf(self, output_dir: str = "", _="") -> Dict[str, Any]:
        try:
            import pypdf
            out_dir = Path(output_dir or ".")
            out_dir.mkdir(parents=True, exist_ok=True)
            reader = pypdf.PdfReader(self.file_path)
            paths = []
            for i, page in enumerate(reader.pages):
                writer = pypdf.PdfWriter()
                writer.add_page(page)
                out = str(out_dir / f"page_{i+1:04d}.pdf")
                with open(out, "wb") as f:
                    writer.write(f)
                paths.append(out)
            return {"success": True, "extracted": paths}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def encrypt(self, password: str, _="") -> Dict[str, Any]:
        try:
            import pypdf
            reader = pypdf.PdfReader(self.file_path)
            writer = pypdf.PdfWriter()
            writer.append(reader)
            writer.encrypt(password)
            with open(self.file_path, "wb") as f:
                writer.write(f)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def decrypt(self, password: str, _="") -> Dict[str, Any]:
        try:
            import pypdf
            reader = pypdf.PdfReader(self.file_path)
            reader.decrypt(password)
            writer = pypdf.PdfWriter()
            writer.append(reader)
            out = self.file_path.replace(".pdf", "_decrypted.pdf")
            with open(out, "wb") as f:
                writer.write(f)
            return {"success": True, "extracted": out}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def to_images(self, output_dir: str = "", _="") -> Dict[str, Any]:
        try:
            from pdf2image import convert_from_path
            out_dir = Path(output_dir or "pdf_images")
            out_dir.mkdir(parents=True, exist_ok=True)
            images = convert_from_path(self.file_path, dpi=150)
            paths = []
            for i, img in enumerate(images):
                path = str(out_dir / f"page_{i+1:04d}.png")
                img.save(path, "PNG")
                paths.append(path)
            return {"success": True, "extracted": paths}
        except ImportError:
            return {"success": False, "error": "Install pdf2image: pip install pdf2image"}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def ocr_pdf(self, _="", __="") -> Dict[str, Any]:
        """OCR a scanned PDF and return extracted text."""
        images = self.to_images()
        if not images.get("success"):
            return images
        try:
            import pytesseract
            from PIL import Image
            full_text = ""
            for img_path in images["extracted"]:
                img = Image.open(img_path)
                full_text += pytesseract.image_to_string(img) + "\n"
            return {"success": True, "extracted": full_text}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def add_watermark(self, text: str, _="") -> Dict[str, Any]:
        try:
            import fitz
            doc = fitz.open(self.file_path)
            for page in doc:
                page.insert_text((100, page.rect.height / 2), text,
                                  fontsize=40, color=(0.8, 0.8, 0.8), rotate=45)
            out = self.file_path.replace(".pdf", "_watermarked.pdf")
            doc.save(out)
            return {"success": True, "extracted": out}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_page_count(self, _="", __="") -> Dict[str, Any]:
        try:
            import fitz
            doc = fitz.open(self.file_path)
            return {"success": True, "extracted": doc.page_count}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def _parse_page_range(spec: str, total: int) -> range:
        if not spec:
            return range(total)
        if "-" in spec:
            parts = spec.split("-")
            return range(int(parts[0]) - 1, int(parts[1]))
        return range(int(spec) - 1, int(spec))
