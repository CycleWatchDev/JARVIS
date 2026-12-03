"""A fake Schoology API so the whole pipeline can be tested offline."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from urllib.parse import urlparse, parse_qs


class FakeResponse:
    def __init__(self, status=200, body=None, headers=None, raw=b""):
        self.status_code = status
        self.headers = headers or {}
        self._body = body
        self.content = json.dumps(body).encode() if body is not None else raw
        self.text = self.content.decode(errors="replace")

    def json(self):
        return json.loads(self.content)

    def iter_content(self, n):
        yield self.content


def fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


class FakeSchoology:
    """Two courses, 205 biology assignments (forces pagination), nested folders,
    a document with a PDF, grades, a submission, an announcement."""

    def __init__(self, now: datetime, pdf_bytes: bytes = b""):
        self.now = now
        self.pdf = pdf_bytes
        self.calls: list[tuple[str, dict, dict]] = []
        self.nonces: list[str] = []
        bio_asg = [{"id": 1000 + i, "title": f"Bio worksheet {i}", "due": fmt(now + timedelta(days=30 + i)),
                    "allow_dropbox": "0", "grade_item_id": 1000 + i, "web_url": f"https://x.schoology.com/assignment/{1000+i}"}
                   for i in range(203)]
        bio_asg += [
            {"id": 1, "title": "Cell Biology Test", "due": fmt(now + timedelta(days=2, hours=1)),
             "allow_dropbox": "0", "grade_item_id": 1, "description": "<p>Chapters 3-4</p>"},
            {"id": 2, "title": "Lab report: osmosis", "due": fmt(now - timedelta(days=1)),
             "allow_dropbox": "1", "grade_item_id": 2},
        ]
        self.data = {
            "users/me": ("redirect", "users/42"),
            "users/42": {"id": 42, "name_display": "Test Student"},
            "users/42/sections": {"section": [
                {"id": 11, "course_title": "Biology", "section_title": "Period 2"},
                {"id": 22, "course_title": "English 10", "section_title": ""}], "total": 2},
            "sections/11/assignments": bio_asg,
            "sections/22/assignments": {"assignment": [
                {"id": 3, "title": "Gatsby essay draft", "due": fmt(now + timedelta(hours=2)),
                 "allow_dropbox": "1", "grade_item_id": 3},
                {"id": 4, "title": "Vocab quiz 5", "due": fmt(now - timedelta(days=3)),
                 "allow_dropbox": "0", "grade_item_id": 4}], "total": 2},
            "sections/11/events": {"event": [
                {"id": 900, "title": "Field trip", "start": fmt(now + timedelta(days=5)), "all_day": "0"}], "total": 1},
            "sections/22/events": {"event": [], "total": 0},
            "courses/11/folder/0": {"folder-item": [
                {"id": 500, "title": "Unit 3 - Cells", "type": "folder"},
                {"id": 1, "title": "Cell Biology Test", "type": "assignment"},
                {"id": 600, "title": "Syllabus", "type": "document"}]},
            "courses/11/folder/500": {"folder-item": [
                {"id": 601, "title": "Cell notes", "type": "document"},
                {"id": 602, "title": "Mitosis overview", "type": "page", "body": "<p>Prophase...</p>"}]},
            "courses/22/folder/0": None,   # 404 -> try sections/22/folder/0
            "sections/22/folder/0": {"folder-item": [{"id": 700, "title": "Gatsby ch 1-3", "type": "document"}]},
            "sections/11/updates": {"update": [{"id": 77, "body": "Test moved to Thursday!", "created": 1700000000}]},
            "sections/22/updates": {"update": []},
            "sections/22/submissions/3/42": {"revision": [{"revision_id": 1}]},
            "users/42/events": {"event": [], "total": 0},
            "users/42/grades": {"section": [{"section_id": 22, "period": [
                {"assignment": [{"assignment_id": 4, "grade": 9, "max_points": 10}]}]}]},
            "sections/11/documents/601": {"id": 601, "title": "Cell notes", "attachments": {
                "files": {"file": [{"title": "cells.pdf", "filename": "cells.pdf",
                                    "download_path": "https://api.schoology.com/v1/attachment/9/source/x.pdf"}]},
                "links": {"link": [{"title": "Khan video", "url": "https://khanacademy.org/cells"}]}}},
            "attachment/9/source/x.pdf": ("redirect", "https://files-cdn.example.com/x.pdf"),
        }

    def get(self, url, params=None, headers=None, allow_redirects=True, stream=False, timeout=None):
        assert allow_redirects is False
        u = urlparse(url)
        params = dict(params or {})
        params.update({k: v[0] for k, v in parse_qs(u.query).items()})
        headers = headers or {}
        auth = headers.get("Authorization", "")
        self.calls.append((url, params, headers))
        if "files-cdn.example.com" in u.netloc:
            assert not auth, "credentials must not leak to file storage"
            return FakeResponse(raw=self.pdf)
        m = re.search(r'oauth_nonce="([^"]+)"', auth)
        assert m, "missing auth"
        assert m.group(1) not in self.nonces, "nonce reused"
        self.nonces.append(m.group(1))
        path = u.path.split("/v1/", 1)[1]
        if path not in self.data or self.data[path] is None:
            return FakeResponse(404, {"error": "not found"})
        val = self.data[path]
        if isinstance(val, tuple) and val[0] == "redirect":
            loc = val[1] if val[1].startswith("http") else f"https://api.schoology.com/v1/{val[1]}"
            return FakeResponse(303, {}, {"Location": loc})
        if isinstance(val, list):  # paginate
            start, limit = int(params.get("start", 0)), int(params.get("limit", 20))
            return FakeResponse(body={"assignment": val[start:start + limit], "total": len(val),
                                      "links": {"next": "x"} if start + limit < len(val) else {}})
        return FakeResponse(body=val)
