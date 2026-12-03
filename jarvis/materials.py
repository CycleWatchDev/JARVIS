"""Open and read course material: fetch the Schoology object, download its
attachments, and extract text so JARVIS can summarize or quiz you on it."""
from __future__ import annotations

import re
from pathlib import Path

from .sources.schoology_api import SchoologyClient, SchoologyError, extract_attachments
from .tasks import strip_html

TEXT_LIMIT = 40_000


def _safe(name: str) -> str:
    return re.sub(r"[^\w.\- ]+", "_", name).strip()[:120] or "file"


def extract_text(path: Path) -> str:
    suf = path.suffix.lower()
    try:
        if suf == ".pdf":
            from pypdf import PdfReader
            return "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages)
        if suf == ".docx":
            import docx
            return "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
        if suf == ".pptx":
            try:
                from pptx import Presentation
            except ImportError:
                return "(install python-pptx to read slides)"
            out = []
            for i, slide in enumerate(Presentation(str(path)).slides, 1):
                texts = [sh.text for sh in slide.shapes if getattr(sh, "has_text_frame", False)]
                out.append(f"--- slide {i} ---\n" + "\n".join(texts))
            return "\n".join(out)
        if suf in (".txt", ".md", ".csv", ".html", ".htm"):
            raw = path.read_text(encoding="utf-8", errors="replace")
            return strip_html(raw) if suf in (".html", ".htm") else raw
    except Exception as exc:  # unreadable file shouldn't crash the agent
        return f"(could not extract text from {path.name}: {exc})"
    return f"(no text extractor for {suf or 'this file type'}; saved at {path})"


def read_material(item: dict, client: SchoologyClient | None, dest_root: Path) -> dict:
    """Returns {"text", "files": [paths], "links": [...], "notes": [...]}."""
    meta = item.get("meta") or {}
    out = {"text": "", "files": [], "links": [], "notes": []}
    body = strip_html(item.get("description"))
    if body:
        out["text"] += body + "\n\n"

    api_path = meta.get("api_path")
    if not api_path:
        if item.get("source", "").startswith("ical"):
            out["notes"].append("This came from a calendar feed only; the feed has no attached files.")
        return out
    if client is None:
        out["notes"].append("Schoology API keys not configured, so attachments can't be downloaded. "
                            "Open the link instead.")
        return out

    try:
        obj = client.get(api_path, {"with_attachments": 1, "richtext": 1})
    except SchoologyError as exc:
        out["notes"].append(f"Could not load from Schoology: {exc}")
        return out

    for fld in ("body", "description"):
        if obj.get(fld) and strip_html(obj[fld]) not in out["text"]:
            out["text"] += strip_html(obj[fld]) + "\n\n"

    folder = dest_root / _safe(item.get("course_title") or "course") / _safe(item.get("title") or "item")
    for att in extract_attachments(obj):
        if att["type"] != "file" or not att.get("url"):
            out["links"].append({"title": att["title"], "url": att.get("url")})
            continue
        dest = folder / _safe(att["filename"])
        try:
            if not dest.exists():
                client.download(att["url"], dest)
            out["files"].append(str(dest))
            out["text"] += f"===== {att['filename']} =====\n{extract_text(dest)}\n\n"
        except SchoologyError as exc:
            out["notes"].append(f"Download failed for {att['filename']}: {exc}")

    if len(out["text"]) > TEXT_LIMIT:
        out["text"] = out["text"][:TEXT_LIMIT] + "\n...(truncated)"
        out["notes"].append("Text truncated; full files are saved locally.")
    return out
