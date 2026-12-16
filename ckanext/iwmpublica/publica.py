"""
Publica REST API client for use inside CKAN.

Field mapping — CKAN DCAT schema → Publica DC:

  DCAT native field          Publica DC field
  ─────────────────────────  ─────────────────────────────────────
  title                      dc.title
  notes                      dc.description.abstract
  tags[*].name               dc.subject
  dcat_type                  dc.type
  issued                     dc.date.issued
  creator[*].name            dc.contributor.author
  publisher[0].name          dc.publisher
  language[0]                dc.language.iso
  alternate_identifier[0]    dc.identifier.doi

  CKAN extra key             Publica DC field
  ─────────────────────────  ─────────────────────────────────────
  journal                    dc.relation.ispartof
  volume                     dc.description.volume
  issue                      dc.description.issue
  article_number             dcterms.bibliographicCitation.articlenumber
  start_page                 dc.description.startpage
  end_page                   dc.description.endpage
  page_count                 publica.description.pagecount
  series                     dc.relation.ispartofseries
  thesis_note                publica.description.thesisnote
  academic_advisor           dc.contributor.advisor
  institute                  publica.fhg.institute
  department                 publica.fhg.department
  workgroup                  publica.fhg.workgroup
  ddc                        dc.subject.ddc
  internal_note              publica.notes.internal
"""
from __future__ import annotations

import json
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


# ── Runtime config helpers ────────────────────────────────────────────────────
# All values read from ckan.ini / env at call time so the module can be
# imported before CKAN config is fully loaded (e.g. during plugin registration).

_PUBLICA_API_DEFAULT  = "https://publica-rest.fraunhofer.de/server/api"
_PUBLICA_USER_DEFAULT = ""
_PUBLICA_PASS_DEFAULT = ""


def _cfg(key: str, default: str = "") -> str:
    try:
        from ckan.plugins import toolkit as _t
        return _t.config.get(key, default) or default
    except Exception:
        return default


def get_api_url() -> str:
    return _cfg("ckanext.iwmpublica.publica_api_url", _PUBLICA_API_DEFAULT).rstrip("/")


def get_default_institute() -> str:
    return _cfg("ckanext.iwmpublica.institute_name", "")


def get_default_ddc() -> str:
    return _cfg("ckanext.iwmpublica.institute_ddc", "")


# Kept for backward compatibility — code that does `publica.PUBLICA_API` still works.
# Use get_api_url() for new code.
PUBLICA_API  = property(lambda self: get_api_url())  # type: ignore[assignment]

COLLECTION_MAP: dict[str, tuple[str, str]] = {
    "journal article":                     ("7a4a7df2-94d0-47da-a217-623c97d8d91f", "article"),
    "book article":                        ("7a4a7df2-94d0-47da-a217-623c97d8d91f", "article"),
    "editorial":                           ("7a4a7df2-94d0-47da-a217-623c97d8d91f", "article"),
    "review":                              ("7a4a7df2-94d0-47da-a217-623c97d8d91f", "article"),
    "bibliography":                        ("7a4a7df2-94d0-47da-a217-623c97d8d91f", "article"),
    "erratum":                             ("7a4a7df2-94d0-47da-a217-623c97d8d91f", "article"),
    "letter":                              ("7a4a7df2-94d0-47da-a217-623c97d8d91f", "article"),
    "note":                                ("7a4a7df2-94d0-47da-a217-623c97d8d91f", "article"),
    "conference paper":                    ("62dafb5d-399f-4d76-8547-7def2fe089da", "conference"),
    "conference paper not in proceedings": ("62dafb5d-399f-4d76-8547-7def2fe089da", "conference"),
    "conference proceeding":               ("62dafb5d-399f-4d76-8547-7def2fe089da", "conference"),
    "conference report":                   ("62dafb5d-399f-4d76-8547-7def2fe089da", "conference"),
    "lecture":                             ("62dafb5d-399f-4d76-8547-7def2fe089da", "conference"),
    "meeting abstract":                    ("62dafb5d-399f-4d76-8547-7def2fe089da", "conference"),
    "poster":                              ("62dafb5d-399f-4d76-8547-7def2fe089da", "conference"),
    "presentation":                        ("62dafb5d-399f-4d76-8547-7def2fe089da", "conference"),
    "doctoral thesis":                     ("f46474f6-d185-4ad0-8379-5808496f5782", "theses"),
    "master thesis":                       ("f46474f6-d185-4ad0-8379-5808496f5782", "theses"),
    "bachelor thesis":                     ("f46474f6-d185-4ad0-8379-5808496f5782", "theses"),
    "diploma thesis":                      ("f46474f6-d185-4ad0-8379-5808496f5782", "theses"),
    "habilitation thesis":                 ("f46474f6-d185-4ad0-8379-5808496f5782", "theses"),
    "magisterarbeit":                      ("f46474f6-d185-4ad0-8379-5808496f5782", "theses"),
    "seminar paper":                       ("f46474f6-d185-4ad0-8379-5808496f5782", "theses"),
    "book":                                ("2b4e7dd4-2788-457b-9e21-d3d7f6708a93", "book"),
    "report":                              ("2b4e7dd4-2788-457b-9e21-d3d7f6708a93", "book"),
    "study":                               ("2b4e7dd4-2788-457b-9e21-d3d7f6708a93", "book"),
    "annual report":                       ("2b4e7dd4-2788-457b-9e21-d3d7f6708a93", "book"),
    "anthology":                           ("2b4e7dd4-2788-457b-9e21-d3d7f6708a93", "book"),
    "patent":                              ("07c3c45b-3cf8-49e3-85f5-46416bffb353", "patent"),
    "paper":                               ("f8480402-7b1a-4cb4-b2b0-fc75618fecca", "other"),
    "internet contribution":               ("f8480402-7b1a-4cb4-b2b0-fc75618fecca", "other"),
    "website":                             ("f8480402-7b1a-4cb4-b2b0-fc75618fecca", "other"),
    "blog post":                           ("f8480402-7b1a-4cb4-b2b0-fc75618fecca", "other"),
    "blog":                                ("f8480402-7b1a-4cb4-b2b0-fc75618fecca", "other"),
    "podcast":                             ("f8480402-7b1a-4cb4-b2b0-fc75618fecca", "other"),
    "video":                               ("f8480402-7b1a-4cb4-b2b0-fc75618fecca", "other"),
    "other":                               ("f8480402-7b1a-4cb4-b2b0-fc75618fecca", "other"),
    "journal issue":                       ("f8480402-7b1a-4cb4-b2b0-fc75618fecca", "other"),
}
DEFAULT_COLLECTION = ("f8480402-7b1a-4cb4-b2b0-fc75618fecca", "other")

# Maps publication_category extra → (collection UUID, section prefix)
CATEGORY_COLLECTION_MAP: dict[str, tuple[str, str]] = {
    "article":    ("7a4a7df2-94d0-47da-a217-623c97d8d91f", "article"),
    "book":       ("2b4e7dd4-2788-457b-9e21-d3d7f6708a93", "book"),
    "conference": ("62dafb5d-399f-4d76-8547-7def2fe089da", "conference"),
    "other":      ("f8480402-7b1a-4cb4-b2b0-fc75618fecca", "other"),
    "thesis":     ("f46474f6-d185-4ad0-8379-5808496f5782", "theses"),
    "scopus":     ("e010f9a2-698f-4851-b18e-e9cc53d578c5", "scopus"),
}

# Kept for backward compat — prefer get_default_ddc() / get_default_institute()
IWM_DDC       = "620 Technik, Medizin, angewandte Wissenschaften::620 Ingenieurwissenschaften"
IWM_INSTITUTE = "Fraunhofer-Institut für Werkstoffmechanik IWM"


# ── helpers ──────────────────────────────────────────────────────────────────

def _get_extra(dataset: dict, key: str) -> str:
    for e in dataset.get("extras", []):
        if e.get("key") == key:
            return e.get("value", "") or ""
    return ""


def _as_list(value) -> list:
    """Ensure repeating DCAT fields are a Python list (scheming may return JSON str)."""
    if not value:
        return []
    if isinstance(value, list):
        return value
    try:
        return json.loads(value)
    except Exception:
        return []


def _val(value, language=None, authority=None, confidence=-1):
    v: dict = {"value": value, "confidence": confidence}
    if language is not None:
        v["language"] = language
    if authority is not None:
        v["authority"] = authority
    return v


def _op(section: str, field: str, values: list) -> dict:
    return {"op": "add", "path": f"/sections/{section}/{field}", "value": values}


# ── patch builder ─────────────────────────────────────────────────────────────

def build_patches(dataset: dict, section_prefix: str) -> list:
    """Map a CKAN dataset dict to Publica JSON-Patch operations.

    Reads from DCAT native fields first; falls back to extras for compatibility.
    """
    bib  = f"{section_prefix}_bibliographic_details"
    fhg  = f"{section_prefix}_fhg"
    idx  = f"{section_prefix}_indexing"
    pub  = f"{section_prefix}_pubtype"
    note = f"{section_prefix}_note"
    is_article    = section_prefix == "article"
    is_thesis     = section_prefix == "theses"
    is_book       = section_prefix == "book"
    is_conference = section_prefix == "conference"
    is_scopus     = section_prefix == "scopus"

    ops = []

    # ── Publication type (DCAT: dcat_type) ───────────────────────────────
    pub_type = (dataset.get("dcat_type") or
                _get_extra(dataset, "publication_type") or
                "journal article").strip()
    ops.append(_op(pub, "dc.type", [_val(pub_type)]))

    # ── DOI (DCAT: alternate_identifier[0]) ──────────────────────────────
    alt_ids = _as_list(dataset.get("alternate_identifier"))
    doi = alt_ids[0] if alt_ids else _get_extra(dataset, "doi")
    if doi:
        ops.append(_op(bib, "dc.identifier.doi", [_val(doi)]))

    # ── Title (DCAT: title) ───────────────────────────────────────────────
    title = dataset.get("title", "").strip()
    if title:
        ops.append(_op(bib, "dc.title", [_val(title)]))

    # ── Date issued (DCAT: issued) ────────────────────────────────────────
    date_issued = dataset.get("issued") or _get_extra(dataset, "date_issued")
    if date_issued:
        ops.append(_op(bib, "dc.date.issued", [_val(date_issued)]))

    # ── Language (DCAT: language — multiple_text list) ───────────────────
    lang_list = _as_list(dataset.get("language"))
    language = lang_list[0] if lang_list else _get_extra(dataset, "language") or "en"
    ops.append(_op(bib, "dc.language.iso", [_val(language)]))

    # ── Authors (DCAT: creator[*].name) ──────────────────────────────────
    creator_list = _as_list(dataset.get("creator"))
    if creator_list:
        author_vals = [_val(c.get("name", "").strip())
                       for c in creator_list if c.get("name")]
    else:
        authors_str = _get_extra(dataset, "authors")
        author_vals = ([_val(a.strip()) for a in authors_str.split(";") if a.strip()]
                       if authors_str else [])
    if author_vals:
        ops.append(_op(bib, "dc.contributor.author", author_vals))

    # ── Academic advisor (theses + scopus, extra) ─────────────────────────
    if is_thesis or is_scopus:
        advisor = _get_extra(dataset, "academic_advisor")
        if advisor:
            ops.append(_op(bib, "dc.contributor.advisor", [_val(advisor)]))

    # ── Publisher (DCAT: publisher[0].name, or extra publisher_name) ─────
    pub_list = _as_list(dataset.get("publisher"))
    publisher = (pub_list[0].get("name", "") if pub_list
                 else _get_extra(dataset, "publisher_name") or _get_extra(dataset, "publisher"))
    if publisher and not is_article:
        ops.append(_op(bib, "dc.publisher", [_val(publisher)]))

    # ── Journal (extra) ───────────────────────────────────────────────────
    journal = _get_extra(dataset, "journal")
    if journal:
        ops.append(_op(bib, "dc.relation.ispartof", [_val(journal)]))
    elif is_article:
        print("  WARN: journal mandatory for articles but not provided")

    # ── Contained in (conference + scopus, extra) ─────────────────────────
    contained_in = _get_extra(dataset, "contained_in")
    if contained_in and (is_conference or is_scopus):
        ops.append(_op(bib, "dc.relation.publication", [_val(contained_in)]))

    # ── Editor (book, conference, other, scopus, extra) ───────────────────
    editor = _get_extra(dataset, "editor")
    if editor and not is_article and not is_thesis:
        ops.append(_op(bib, "dc.contributor.editor", [_val(editor)]))

    # ── Volume / Issue / Article number (extras) ─────────────────────────
    for field, dc_field in [
        ("volume",         "dc.description.volume"),
        ("issue",          "dc.description.issue"),
        ("article_number", "dcterms.bibliographicCitation.articlenumber"),
        ("start_page",     "dc.description.startpage"),
        ("end_page",       "dc.description.endpage"),
    ]:
        v = _get_extra(dataset, field)
        if v:
            ops.append(_op(bib, dc_field, [_val(v)]))

    # ── Page count (extra) ────────────────────────────────────────────────
    page_count = _get_extra(dataset, "page_count")
    if page_count:
        ops.append(_op(bib, "publica.description.pagecount", [_val(page_count)]))
    elif is_thesis or is_book:
        print("  WARN: page_count mandatory for theses/books but not provided")

    # ── Series (extra) ────────────────────────────────────────────────────
    series = _get_extra(dataset, "series")
    if series:
        ops.append(_op(bib, "dc.relation.ispartofseries", [_val(series)]))

    # ── Thesis note (theses + scopus, extra) ─────────────────────────────
    if is_thesis or is_scopus:
        thesis_note = _get_extra(dataset, "thesis_note")
        if thesis_note:
            ops.append(_op(bib, "publica.description.thesisnote", [_val(thesis_note)]))
        elif is_thesis:
            print("  WARN: thesis_note mandatory for theses but not provided")

    # ── Conference event (conference only, extra) ─────────────────────────
    if is_conference:
        conference_name = _get_extra(dataset, "conference")
        if conference_name:
            ops.append(_op(f"{section_prefix}_event", "dc.relation.conference",
                           [_val(conference_name)]))

    # ── Abstract (DCAT: notes) ────────────────────────────────────────────
    abstract = dataset.get("notes", "").strip()
    if abstract:
        ops.append(_op(idx, "dc.description.abstract", [_val(abstract)]))

    # ── Keywords (DCAT: tags) ─────────────────────────────────────────────
    subjects = [t.get("name", "") for t in dataset.get("tags", []) if t.get("name")]
    if subjects:
        ops.append(_op(idx, "dc.subject", [_val(s) for s in subjects]))
        if len(subjects) < 3:
            print(f"  INFO: only {len(subjects)} keyword(s); at least 3 recommended")

    # ── DDC (extra, default IWM value) ───────────────────────────────────
    ddc = _get_extra(dataset, "ddc") or IWM_DDC
    ops.append(_op(idx, "dc.subject.ddc", [_val(ddc)]))

    # ── Institute (extra, default IWM) ────────────────────────────────────
    institute = _get_extra(dataset, "institute") or IWM_INSTITUTE
    ops.append(_op(fhg, "publica.fhg.institute", [_val(institute)]))

    department = _get_extra(dataset, "department")
    if department:
        dept_vals = [_val(d.strip()) for d in department.split(";") if d.strip()]
        if dept_vals:
            ops.append(_op(fhg, "publica.fhg.department", dept_vals))

    workgroup = _get_extra(dataset, "workgroup")
    if workgroup:
        ops.append(_op(fhg, "publica.fhg.workgroup", [_val(workgroup)]))

    # ── Internal note (extra) ─────────────────────────────────────────────
    internal_note = _get_extra(dataset, "internal_note")
    if internal_note:
        ops.append(_op(note, "publica.notes.internal", [_val(internal_note)]))

    return ops


# ── Publica session ───────────────────────────────────────────────────────────

class PublicaSession:
    """Thin wrapper around requests that keeps the Publica XSRF token fresh."""

    def __init__(self):
        self.api   = get_api_url()
        self._user = _cfg("ckanext.iwmpublica.publica_user", _PUBLICA_USER_DEFAULT)
        self._pass = _cfg("ckanext.iwmpublica.publica_pass", _PUBLICA_PASS_DEFAULT)
        ssl_raw    = _cfg("ckanext.iwmpublica.ssl_verify", "false")
        self.s = requests.Session()
        self.s.verify = ssl_raw.lower() not in ("false", "0", "no")
        self._xsrf = ""

    def login(self):
        r = self.s.get(f"{self.api}/authn/status",
                       headers={"Accept": "application/hal+json"})
        self._xsrf = r.headers.get("dspace-xsrf-token", "")
        self.s.headers.update({"X-XSRF-TOKEN": self._xsrf})

        r = self.s.post(f"{self.api}/authn/login",
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                        data={"user": self._user, "password": self._pass})
        if r.status_code != 200:
            raise RuntimeError(f"Publica login failed: {r.status_code} {r.text[:200]}")

        token = r.headers.get("Authorization", "").replace("Bearer ", "")
        self._xsrf = r.headers.get("dspace-xsrf-token", self._xsrf)
        self.s.headers.update({
            "Authorization": f"Bearer {token}",
            "X-XSRF-TOKEN":  self._xsrf,
        })

    def _refresh(self, resp):
        new = resp.headers.get("dspace-xsrf-token")
        if new:
            self._xsrf = new
            self.s.headers.update({"X-XSRF-TOKEN": new})

    def create_workspace_item(self, collection_uuid: str) -> int:
        r = self.s.post(
            f"{self.api}/submission/workspaceitems",
            params={"owningCollection": collection_uuid},
            headers={"Accept": "application/hal+json", "Content-Type": "application/json"},
        )
        self._refresh(r)
        if r.status_code != 201:
            raise RuntimeError(
                f"create workspaceitem failed: {r.status_code} {r.text[:300]}")
        return r.json().get("id")

    def get_workspace_item(self, ws_id: int) -> dict:
        r = self.s.get(
            f"{self.api}/submission/workspaceitems/{ws_id}",
            headers={"Accept": "application/hal+json"},
        )
        self._refresh(r)
        return r.json() if r.content else {}

    def patch(self, ws_id: int, operations: list) -> dict:
        result = {}
        for op in operations:
            r = self.s.patch(
                f"{self.api}/submission/workspaceitems/{ws_id}",
                headers={"Accept": "application/hal+json"},
                json=[op],
            )
            self._refresh(r)
            if r.status_code not in (200, 201):
                import logging as _log
                _log.getLogger(__name__).warning(
                    "patch skipped %s: %s %s",
                    op.get("path"), r.status_code, r.text[:200])
            else:
                result = r.json() if r.content else {}
        return result

    def submit_to_workflow(self, ws_id: int) -> int:
        """Submit a workspace item into the DSpace review workflow.

        POST /server/api/workflow/workflowitems with a text/uri-list body
        pointing at the workspace item.  Returns the new workflow item ID.
        """
        workspace_uri = f"{self.api}/submission/workspaceitems/{ws_id}"
        r = self.s.post(
            f"{self.api}/workflow/workflowitems",
            headers={
                "Content-Type": "text/uri-list",
                "Accept": "application/hal+json",
            },
            data=workspace_uri,
        )
        self._refresh(r)
        if r.status_code not in (200, 201):
            raise RuntimeError(
                f"submit to workflow failed: {r.status_code} {r.text[:300]}")
        return r.json().get("id")

    def workspace_item_url(self, ws_id: int) -> str:
        return f"{self.api}/submission/workspaceitems/{ws_id}"

    def fetch_institutes(self, page_size: int = 200) -> list:
        """Return sorted list of institute names from Publica facet."""
        institutes = []
        page = 0
        while True:
            r = self.s.get(
                f"{self.api}/discover/facets/institute",
                params={"size": page_size, "page": page},
                headers={"Accept": "application/hal+json"},
            )
            self._refresh(r)
            if r.status_code != 200:
                break
            values = (
                r.json()
                .get("_embedded", {})
                .get("values", [])
            )
            for v in values:
                label = v.get("label") or v.get("value", "")
                if label:
                    institutes.append(label)
            if len(values) < page_size:
                break
            page += 1
        return sorted(set(institutes))

    def find_by_doi(self, doi: str) -> dict:
        """Search DSpace for an item matching *doi*. Returns mapped metadata or {}."""
        r = self.s.get(
            f"{self.api}/discover/search/objects",
            params={"query": doi, "dsoType": "ITEM", "size": 1},
            headers={"Accept": "application/hal+json"},
        )
        self._refresh(r)
        if r.status_code != 200:
            return {}

        objects = (
            r.json()
            .get("_embedded", {})
            .get("searchResult", {})
            .get("_embedded", {})
            .get("objects", [])
        )
        if not objects:
            return {}

        item = objects[0].get("_embedded", {}).get("indexableObject", {}) or objects[0]
        md = item.get("metadata", {})

        def first(key: str) -> str:
            vals = md.get(key, [])
            return vals[0].get("value", "") if vals else ""

        def all_vals(key: str) -> list:
            return [v.get("value", "") for v in md.get(key, [])]

        date = first("dc.date.issued")          # e.g. "2023-05-12" or "2023"
        date_parts = date.split("-")

        return {
            "found": "publica",
            "title":            first("dc.title"),
            "abstract":         first("dc.description.abstract"),
            "authors":          "; ".join(all_vals("dc.contributor.author")),
            "doi":              first("dc.identifier.doi") or doi,
            "journal":          first("dc.relation.ispartof"),
            "volume":           first("dc.bibliographicCitation.volume"),
            "issue":            first("dc.bibliographicCitation.issue"),
            "start_page":       first("dc.bibliographicCitation.firstPage"),
            "end_page":         first("dc.bibliographicCitation.lastPage"),
            "date_year":        date_parts[0] if len(date_parts) > 0 else "",
            "date_month":       date_parts[1].lstrip("0") if len(date_parts) > 1 else "",
            "date_day":         date_parts[2].lstrip("0") if len(date_parts) > 2 else "",
            "language":         first("dc.language.iso"),
            "publication_type": first("dc.type"),
            "publisher_name":   first("dc.publisher"),
            "series":           first("dc.relation.ispartofseries"),
        }
