"""Document Understanding Agent: intelligent extraction, classification, summarization."""
from __future__ import annotations
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.doc")


class DocUnderstandingAgent:
    """Extracts structured data from any document type using LLM + OCR."""

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "extract":          self.extract_fields,
            "classify":         self.classify_document,
            "summarize":        self.summarize,
            "translate":        self.translate,
            "compare":          self.compare_docs,
            "validate":         self.validate_data,
            "extract_table":    self.extract_table,
            "extract_invoice":  self.extract_invoice,
            "extract_contract": self.extract_contract,
            "extract_id":       self.extract_id_document,
            "redact":           self.redact_pii,
            "convert_text":     self.convert_to_text,
            "qa":               self.question_answer,
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown doc action: {action}"}

    def convert_to_text(self, file_path: str, _="") -> Dict[str, Any]:
        """Convert any file to plain text using the best available method."""
        ext = Path(file_path).suffix.lower()
        try:
            if ext in (".pdf",):
                return self._pdf_to_text(file_path)
            elif ext in (".docx", ".doc"):
                return self._docx_to_text(file_path)
            elif ext in (".xlsx", ".xls"):
                return self._xlsx_to_text(file_path)
            elif ext in (".txt", ".csv", ".json", ".xml", ".html", ".md"):
                return {"success": True, "extracted": Path(file_path).read_text(encoding="utf-8", errors="replace")}
            elif ext in (".png", ".jpg", ".jpeg", ".tiff", ".bmp"):
                return self._image_to_text(file_path)
            else:
                return {"success": True, "extracted": Path(file_path).read_text(encoding="utf-8", errors="replace")}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": ""}

    def extract_fields(self, file_path: str, fields_spec: str = "") -> Dict[str, Any]:
        """Extract named fields from a document using LLM."""
        text_result = self.convert_to_text(file_path)
        if not text_result.get("success"):
            return text_result
        text = text_result.get("extracted", "")
        fields = [f.strip() for f in fields_spec.split(",") if f.strip()] if fields_spec else []
        return self._llm_extract(text, fields)

    def classify_document(self, file_path: str, categories: str = "") -> Dict[str, Any]:
        """Classify a document into one of the given categories (or auto-detect type)."""
        text_result = self.convert_to_text(file_path)
        text = text_result.get("extracted", "")[:4000]
        cats = [c.strip() for c in categories.split(",") if c.strip()] or [
            "invoice", "purchase_order", "contract", "report", "correspondence",
            "id_document", "form", "technical_document", "presentation", "other"
        ]
        try:
            from framework.utils.llm import call_llm
            raw = call_llm(
                system="Classify the document. Return JSON: {\"type\": \"...\", \"confidence\": 0.9, \"key_indicators\": [...]}",
                user=f"Categories: {cats}\n\nDocument text:\n{text}",
                json_response=True,
                max_tokens=256,
            )
            return {"success": True, "extracted": json.loads(raw)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def summarize(self, file_path: str, style: str = "brief") -> Dict[str, Any]:
        """Summarize a document. style: brief|detailed|bullets"""
        text_result = self.convert_to_text(file_path)
        text = text_result.get("extracted", "")[:8000]
        prompts = {
            "brief": "Summarize in 2-3 sentences.",
            "detailed": "Write a comprehensive summary covering all key points.",
            "bullets": "Summarize as a bulleted list of key points.",
        }
        try:
            from framework.utils.llm import call_llm
            summary = call_llm(
                system=prompts.get(style, prompts["brief"]),
                user=f"Document:\n{text}",
                max_tokens=512,
            )
            return {"success": True, "extracted": summary}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def translate(self, file_path: str, target_language: str = "English") -> Dict[str, Any]:
        text_result = self.convert_to_text(file_path)
        text = text_result.get("extracted", "")
        try:
            from framework.utils.llm import call_llm
            translated = call_llm(
                system=f"Translate the following document to {target_language}. Preserve formatting.",
                user=text[:8000],
                max_tokens=4096,
            )
            return {"success": True, "extracted": translated}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def compare_docs(self, file1: str, file2: str) -> Dict[str, Any]:
        """Compare two documents and return differences."""
        t1 = self.convert_to_text(file1).get("extracted", "")
        t2 = self.convert_to_text(file2).get("extracted", "")
        try:
            from framework.utils.llm import call_llm
            result = call_llm(
                system="Compare these two documents. Return JSON: {\"differences\": [...], \"similarities\": [...], \"summary\": \"...\"}",
                user=f"Document 1:\n{t1[:4000]}\n\nDocument 2:\n{t2[:4000]}",
                json_response=True,
                max_tokens=1024,
            )
            return {"success": True, "extracted": json.loads(result)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def validate_data(self, file_path: str, rules_json: str = "") -> Dict[str, Any]:
        """Validate extracted data against business rules."""
        extract_result = self.extract_fields(file_path, "")
        data = extract_result.get("extracted", {})
        rules = json.loads(rules_json) if rules_json else {}
        errors = []
        for field, rule in rules.items():
            val = data.get(field)
            if rule.get("required") and not val:
                errors.append(f"{field}: required but missing")
            if rule.get("pattern") and val:
                if not re.match(rule["pattern"], str(val)):
                    errors.append(f"{field}: value '{val}' does not match pattern '{rule['pattern']}'")
        return {"success": not errors, "extracted": data, "errors": errors}

    def extract_table(self, file_path: str, _="") -> Dict[str, Any]:
        """Extract all tables from a document."""
        ext = Path(file_path).suffix.lower()
        if ext == ".pdf":
            try:
                import pdfplumber
                tables = []
                with pdfplumber.open(file_path) as pdf:
                    for page in pdf.pages:
                        page_tables = page.extract_tables()
                        tables.extend(page_tables)
                return {"success": True, "extracted": tables}
            except Exception as e:
                return {"success": False, "error": str(e)}
        elif ext in (".xlsx", ".xls"):
            try:
                import pandas as pd
                all_tables = {}
                xl = pd.ExcelFile(file_path)
                for sheet in xl.sheet_names:
                    df = xl.parse(sheet)
                    all_tables[sheet] = df.to_dict(orient="records")
                return {"success": True, "extracted": all_tables}
            except Exception as e:
                return {"success": False, "error": str(e)}
        else:
            text = self.convert_to_text(file_path).get("extracted", "")
            return self._llm_extract(text, ["tables"])

    def extract_invoice(self, file_path: str, _="") -> Dict[str, Any]:
        fields = "invoice_number,invoice_date,due_date,vendor_name,vendor_address,bill_to,line_items,subtotal,tax,total,currency,payment_terms"
        return self.extract_fields(file_path, fields)

    def extract_contract(self, file_path: str, _="") -> Dict[str, Any]:
        fields = "parties,effective_date,expiration_date,governing_law,payment_terms,termination_clause,key_obligations,signatures"
        return self.extract_fields(file_path, fields)

    def extract_id_document(self, file_path: str, _="") -> Dict[str, Any]:
        """Extract data from ID cards, passports, driving licences."""
        # Prefer vision-based extraction for IDs
        try:
            from framework.vision.vision_llm import extract_data_from_screen
            fields = ["full_name", "date_of_birth", "id_number", "expiry_date",
                      "nationality", "document_type", "issuing_country", "address"]
            data = extract_data_from_screen(file_path, fields)
            return {"success": bool(data), "extracted": data}
        except Exception:
            return self.extract_fields(
                file_path,
                "full_name,date_of_birth,id_number,expiry_date,nationality,document_type"
            )

    def redact_pii(self, file_path: str, output_path: str = "") -> Dict[str, Any]:
        """Redact PII from text documents."""
        text_result = self.convert_to_text(file_path)
        text = text_result.get("extracted", "")
        from framework.utils.security import redact_pii
        redacted = redact_pii(text)
        out = output_path or str(Path(file_path).with_stem(Path(file_path).stem + "_redacted"))
        Path(out).write_text(redacted, encoding="utf-8")
        return {"success": True, "extracted": out}

    def question_answer(self, file_path: str, question: str = "") -> Dict[str, Any]:
        """Answer a question based on document content (RAG-like)."""
        text_result = self.convert_to_text(file_path)
        text = text_result.get("extracted", "")[:8000]
        try:
            from framework.utils.llm import call_llm
            answer = call_llm(
                system="Answer the question based solely on the provided document. If the answer is not in the document, say 'Not found in document'.",
                user=f"Document:\n{text}\n\nQuestion: {question}",
                max_tokens=512,
            )
            return {"success": True, "extracted": answer}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _pdf_to_text(self, path: str) -> Dict[str, Any]:
        try:
            import fitz
            doc = fitz.open(path)
            text = "".join(page.get_text() for page in doc)
            if len(text.strip()) < 100:  # likely scanned — use OCR
                return self._ocr_pdf(path)
            return {"success": True, "extracted": text}
        except ImportError:
            try:
                import pdfplumber
                with pdfplumber.open(path) as pdf:
                    text = "\n".join(p.extract_text() or "" for p in pdf.pages)
                return {"success": True, "extracted": text}
            except Exception as e:
                return {"success": False, "error": str(e), "extracted": ""}

    def _ocr_pdf(self, path: str) -> Dict[str, Any]:
        try:
            from pdf2image import convert_from_path
            import pytesseract
            from PIL import Image
            images = convert_from_path(path, dpi=150)
            text = "\n".join(pytesseract.image_to_string(img) for img in images)
            return {"success": True, "extracted": text}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": ""}

    def _docx_to_text(self, path: str) -> Dict[str, Any]:
        try:
            from docx import Document
            doc = Document(path)
            text = "\n".join(p.text for p in doc.paragraphs)
            return {"success": True, "extracted": text}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": ""}

    def _xlsx_to_text(self, path: str) -> Dict[str, Any]:
        try:
            import pandas as pd
            xl = pd.ExcelFile(path)
            parts = []
            for sheet in xl.sheet_names:
                df = xl.parse(sheet)
                parts.append(f"=== Sheet: {sheet} ===\n{df.to_string()}")
            return {"success": True, "extracted": "\n\n".join(parts)}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": ""}

    def _image_to_text(self, path: str) -> Dict[str, Any]:
        try:
            import pytesseract
            from PIL import Image
            text = pytesseract.image_to_string(Image.open(path))
            return {"success": True, "extracted": text}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": ""}

    def _llm_extract(self, text: str, fields: List[str]) -> Dict[str, Any]:
        try:
            from framework.utils.llm import call_llm
            fields_str = ", ".join(fields) if fields else "all relevant fields"
            raw = call_llm(
                system=f"Extract these fields from the document: {fields_str}. Return valid JSON object.",
                user=f"Document:\n{text[:8000]}",
                json_response=True,
                max_tokens=2048,
            )
            return {"success": True, "extracted": json.loads(raw)}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": {}}
