from __future__ import annotations

import logging
import re
import unicodedata

from flask import Blueprint, jsonify, redirect, request, url_for
import ckan.plugins.toolkit as toolkit

from ckanext.iwmpublica import helpers
from ckanext.iwmpublica import publica
from ckanext.iwmpublica.publica import (
    PublicaSession,
    COLLECTION_MAP,
    CATEGORY_COLLECTION_MAP,
    DEFAULT_COLLECTION,
    build_patches,
)

log = logging.getLogger(__name__)

def _publica_org() -> str:
    return toolkit.config.get("ckanext.iwmpublica.org_name", "")


def _default_institute() -> str:
    return toolkit.config.get("ckanext.iwmpublica.institute_name", "")


def _default_ddc() -> str:
    return toolkit.config.get("ckanext.iwmpublica.institute_ddc", "")

blueprint = Blueprint("iwmpublica", __name__)


# ── helpers ───────────────────────────────────────────────────────────────────

def _slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^\w\s-]", "", text).strip().lower()
    text = re.sub(r"[\s_-]+", "-", text)
    return text[:90].strip("-") or "publication"


def _make_name(title: str) -> str:
    base = _slugify(title)
    context = {"ignore_auth": True}
    name = base
    suffix = 1
    while True:
        try:
            toolkit.get_action("package_show")(context, {"id": name})
            name = f"{base}-{suffix}"
            suffix += 1
        except toolkit.ObjectNotFound:
            return name


# ── New Publication form ───────────────────────────────────────────────────────

@blueprint.route("/dataset/publica-new", methods=["GET"])
def publica_new_get():
    if not toolkit.c.user:
        return redirect(url_for("user.login"))
    try:
        orgs = toolkit.get_action("organization_list")(
            {"ignore_auth": True},
            {"all_fields": True, "include_extras": False},
        )
    except Exception:
        orgs = []

    # Use group_tree to get org hierarchy.
    # Tree roots are top-level CKAN orgs (e.g. "iwm", "projekte", "publica_fraunhofer").
    # Departments = children of the main institute node (the root with most children).
    # Workgroups  = all their descendants (grandchildren, great-grandchildren, …).
    dept_orgs: list = []
    workgroup_orgs: list = []
    try:
        org_tree = toolkit.get_action("group_tree")(
            {"ignore_auth": True},
            {"type": "organization"},
        )

        def _node_title(node: dict) -> str:
            return node.get("title") or node.get("display_name") or node.get("name", "")

        def _collect_descendants(nodes: list, target: list) -> None:
            for node in nodes:
                target.append({"name": node.get("name", ""), "title": _node_title(node)})
                _collect_descendants(node.get("children", []), target)

        # The main institute node has the most direct children
        main_node = max(org_tree, key=lambda n: len(n.get("children", [])), default=None)
        if main_node:
            for child in main_node.get("children", []):
                dept_orgs.append({"name": child.get("name", ""), "title": _node_title(child)})
                _collect_descendants(child.get("children", []), workgroup_orgs)

    except Exception:
        log.debug("group_tree unavailable, falling back to flat org list", exc_info=True)
        dept_orgs = orgs
        workgroup_orgs = orgs

    return toolkit.render(
        "package/publica_new.html",
        extra_vars={
            "errors":            {},
            "ckan_orgs":         orgs,
            "dept_orgs":         dept_orgs,
            "workgroup_orgs":    workgroup_orgs,
            "publica_org_name":  _publica_org(),
            "default_institute": _default_institute(),
            "default_ddc":       _default_ddc(),
        },
    )


@blueprint.route("/dataset/publica-new", methods=["POST"])
def publica_new_post():
    if not toolkit.c.user:
        return redirect(url_for("user.login"))

    form = request.form

    title = form.get("title", "").strip()
    if not title:
        toolkit.h.flash_error(toolkit._("Title is required."))
        return redirect(url_for("iwmpublica.publica_new_get"))

    # Date
    year  = form.get("date_year", "").strip()
    month = form.get("date_month", "").strip()
    day   = form.get("date_day", "").strip()
    if year and month and day:
        issued = f"{year}-{month.zfill(2)}-{day.zfill(2)}"
    elif year and month:
        issued = f"{year}-{month.zfill(2)}-01"
    elif year:
        issued = f"{year}-01-01"
    else:
        issued = ""

    # Authors (stored as extras — schema does not define DCAT creator field)
    authors_raw = form.get("authors", "").strip()

    # DOI → scheming alternate_identifier
    doi = form.get("doi", "").strip()

    # Language
    language = form.get("language", "").strip()

    # Keywords → CKAN tags
    kw_raw = form.get("subject_keywords", "").strip()
    tags = [{"name": k.strip()} for k in kw_raw.split(";") if k.strip()]

    # Extras
    extra_keys = [
        "publication_category", "publication_type",
        "title_supplement", "other_title",
        "journal", "volume", "issue", "article_number",
        "start_page", "end_page", "page_count", "series",
        "thesis_note", "academic_advisor",
        "publisher_name", "editor", "contained_in", "conference",
        "project", "funding_program",
        "institute",
        "ddc", "internal_note", "publica_handle",
    ]
    extras = []
    for key in extra_keys:
        val = form.get(key, "").strip()
        if val:
            extras.append({"key": key, "value": val})

    # department is a multi-select — join selected values with semicolon
    departments = form.getlist("department")
    dept_val = "; ".join(d.strip() for d in departments if d.strip())
    if dept_val:
        extras.append({"key": "department", "value": dept_val})

    # workgroup is a multi-select — join selected values with semicolon
    workgroups = form.getlist("workgroup")
    workgroup_val = "; ".join(w.strip() for w in workgroups if w.strip())
    if workgroup_val:
        extras.append({"key": "workgroup", "value": workgroup_val})

    # additional institutes from Publica dropdown
    add_insts = form.getlist("additional_institutes")
    add_inst_val = "; ".join(i.strip() for i in add_insts if i.strip())
    if add_inst_val:
        extras.append({"key": "additional_institutes", "value": add_inst_val})

    # Store authors, date, language as extras — DCAT scheming fields
    # (creator/issued/language) not in this instance's ckan_dataset.yaml schema.
    if authors_raw:
        extras.append({"key": "authors", "value": authors_raw})
    if issued:
        extras.append({"key": "date_issued", "value": issued})
    if language:
        extras.append({"key": "language", "value": language})

    default_inst = _default_institute()
    if default_inst and not any(e["key"] == "institute" for e in extras):
        extras.append({"key": "institute", "value": default_inst})
    default_ddc = _default_ddc()
    if default_ddc and not any(e["key"] == "ddc" for e in extras):
        extras.append({"key": "ddc", "value": default_ddc})
    extras.append({"key": "workflow_status", "value": "draft"})

    pkg_dict: dict = {
        "name":      _make_name(title),
        "title":     title,
        "notes":     form.get("abstract", "").strip() or " ",
        "owner_org": _publica_org(),
        "state":     "active",
        "extras":    extras,
        "tags":      tags,
    }
    if doi:
        pkg_dict["alternate_identifier"] = [doi]

    context = {"user": toolkit.c.user}
    try:
        pkg = toolkit.get_action("package_create")(context, pkg_dict)
    except toolkit.ValidationError as exc:
        errors = "; ".join(
            f"{k}: {', '.join(v)}" for k, v in exc.error_dict.items()
        )
        toolkit.h.flash_error(toolkit._("Validation error: {}").format(errors))
        return redirect(url_for("iwmpublica.publica_new_get"))
    except Exception as exc:
        log.exception("Failed to create publication")
        toolkit.h.flash_error(str(exc))
        return redirect(url_for("iwmpublica.publica_new_get"))

    # Check if DOI already exists in Publica
    doi_in_publica = False
    if doi:
        try:
            _session = PublicaSession()
            _session.login()
            doi_in_publica = bool(_session.find_by_doi(doi))
        except Exception:
            pass

    if doi_in_publica:
        toolkit.h.flash_notice(
            toolkit._("Publication saved. This DOI already exists in Publica — no export needed.")
        )
    else:
        toolkit.h.flash_success(
            toolkit._("Publication saved as draft. Use 'Export to Publica' to submit for review.")
        )
    return redirect(url_for("dataset.read", id=pkg["name"]))


# ── Export to Publica ─────────────────────────────────────────────────────────

@blueprint.route("/dataset/<id>/push_to_publica", methods=["POST"])
def push_to_publica(id: str):
    """Export a CKAN dataset to Publica as a draft workspace item for review."""

    try:
        context = {"user": toolkit.c.user, "auth_user_obj": toolkit.c.userobj}
        pkg = toolkit.get_action("package_show")(context, {"id": id})
    except toolkit.ObjectNotFound:
        toolkit.abort(404, toolkit._("Dataset not found"))
    except toolkit.NotAuthorized:
        toolkit.abort(403, toolkit._("Not authorized"))

    if not helpers.is_publica_org(pkg.get("owner_org", "")):
        toolkit.h.flash_error(
            toolkit._("This dataset does not belong to the Publica organisation.")
        )
        return redirect(url_for("dataset.read", id=id))

    if not helpers.user_can_push(pkg):
        toolkit.abort(403, toolkit._("Only org admins/editors may export to Publica."))

    # Determine collection: category wins over type
    extras = {e["key"]: e.get("value", "") for e in pkg.get("extras", [])}
    category = extras.get("publication_category", "").strip().lower()
    if category and category in CATEGORY_COLLECTION_MAP:
        collection_uuid, section_prefix = CATEGORY_COLLECTION_MAP[category]
    else:
        pub_type = (extras.get("publication_type") or
                    pkg.get("dcat_type") or "journal article").lower()
        collection_uuid, section_prefix = COLLECTION_MAP.get(pub_type, DEFAULT_COLLECTION)

    try:
        session = PublicaSession()
        session.login()

        # Block export if DOI already exists in Publica
        doi = extras.get("doi") or next(
            (v for v in (pkg.get("alternate_identifier") or []) if v), ""
        )
        if doi and session.find_by_doi(doi):
            toolkit.h.flash_error(
                toolkit._("This DOI already exists in Publica. Export cancelled to avoid duplicate.")
            )
            return redirect(url_for("dataset.read", id=id))

        ws_id = session.create_workspace_item(collection_uuid)
        ops   = build_patches(pkg, section_prefix)
        session.patch(ws_id, ops)

        # Check validation state before submitting — Publica returns 422
        # if the workspace item has errors, even when PATCH succeeded.
        ws_state = session.get_workspace_item(ws_id)
        ws_errors = ws_state.get("errors", [])
        if ws_errors:
            error_parts = []
            for e in ws_errors:
                msg = e.get("message", "unknown")
                paths = e.get("paths", [])
                field = paths[0].split("/")[-1] if paths else "?"
                error_parts.append(f"{field}: {msg}")
            toolkit.h.flash_error(
                toolkit._("Export to Publica failed: missing/invalid fields: {}").format(
                    "; ".join(error_parts)
                )
            )
            return redirect(url_for("dataset.read", id=id))

        wf_id = session.submit_to_workflow(ws_id)
        workspace_url = f"{publica.get_api_url()}/workflow/workflowitems/{wf_id}"
    except Exception as exc:
        log.exception("Export to Publica failed for dataset %s", id)
        toolkit.h.flash_error(
            toolkit._("Export to Publica failed: {}").format(str(exc))
        )
        return redirect(url_for("dataset.read", id=id))

    new_extras = [
        e for e in pkg.get("extras", [])
        if e.get("key") not in ("workflow_status", "publica_workspace_url")
    ]
    new_extras.append({"key": "workflow_status",       "value": "in review"})
    new_extras.append({"key": "publica_workspace_url", "value": workspace_url})

    try:
        toolkit.get_action("package_patch")(
            {"user": toolkit.c.user},
            {"id": pkg["id"], "extras": new_extras},
        )
    except Exception as exc:
        log.exception("Failed to update CKAN extras after export for %s", id)
        toolkit.h.flash_error(
            toolkit._("Exported to Publica but could not update CKAN status: {}").format(str(exc))
        )
        return redirect(url_for("dataset.read", id=id))

    toolkit.h.flash_success(
        toolkit._("Publication submitted to Publica review workflow.")
    )
    return redirect(url_for("dataset.read", id=id))


_institutes_cache: list = []

@blueprint.route("/dataset/publica-institutes")
def publica_institutes():
    """Return JSON list of institute names fetched from Publica facet (cached per process)."""
    global _institutes_cache
    if not toolkit.c.user:
        return jsonify({"error": "not_authenticated"}), 403
    if not _institutes_cache:
        try:
            session = PublicaSession()
            session.login()
            _institutes_cache = session.fetch_institutes()
        except Exception:
            log.debug("Failed to fetch institutes from Publica", exc_info=True)
            return jsonify({"error": "fetch_failed"}), 500
    return jsonify(_institutes_cache)


@blueprint.route("/dataset/publica-doi-lookup")
def publica_doi_lookup():
    """Return JSON metadata for a DOI: checks Publica first, falls back to CrossRef."""
    if not toolkit.c.user:
        return jsonify({"error": "not_authenticated"}), 403

    doi = request.args.get("doi", "").strip()
    if not doi:
        return jsonify({"error": "missing_doi"}), 400

    # ── Try Publica DSpace ────────────────────────────────────────────────
    try:
        session = PublicaSession()
        session.login()
        data = session.find_by_doi(doi)
        if data:
            return jsonify(data)
    except Exception:
        log.debug("Publica DOI lookup failed for %s", doi, exc_info=True)

    # ── Fallback: CrossRef public API ─────────────────────────────────────
    try:
        import requests as _req
        import re as _re
        cr = _req.get(
            f"https://api.crossref.org/works/{doi}",
            headers={"User-Agent": "IWM-CKAN-Publica/1.0"},
            timeout=10,
            verify=False,
        )
        if cr.status_code == 200:
            work = cr.json().get("message", {})
            title_list = work.get("title", [])
            abstract   = _re.sub(r"<[^>]+>", "", work.get("abstract", "")).strip()
            authors    = []
            for a in work.get("author", []):
                family = a.get("family", "")
                given  = a.get("given", "")
                if family:
                    authors.append(f"{family}, {given}".rstrip(", "))
                elif a.get("name"):
                    authors.append(a["name"])
            published = work.get("published") or work.get("published-print") or {}
            dp = published.get("date-parts", [[]])[0] if published else []
            page       = work.get("page", "")
            page_parts = page.split("-") if "-" in page else [page, ""]
            container  = work.get("container-title", [])
            return jsonify({
                "found":            "crossref",
                "title":            title_list[0] if title_list else "",
                "abstract":         abstract,
                "authors":          "; ".join(authors),
                "doi":              work.get("DOI", doi),
                "journal":          container[0] if container else "",
                "volume":           work.get("volume", ""),
                "issue":            work.get("issue", ""),
                "start_page":       page_parts[0],
                "end_page":         page_parts[1] if len(page_parts) > 1 else "",
                "date_year":        str(dp[0]) if len(dp) > 0 else "",
                "date_month":       str(dp[1]) if len(dp) > 1 else "",
                "date_day":         str(dp[2]) if len(dp) > 2 else "",
                "language":         work.get("language", ""),
                "publication_type": work.get("type", ""),
                "publisher_name":   work.get("publisher", ""),
            })
    except Exception:
        log.debug("CrossRef DOI lookup failed for %s", doi, exc_info=True)

    return jsonify({"error": "not_found"}), 404


@blueprint.route("/dataset/publica-org-tree-debug")
def publica_org_tree_debug():
    """Temporary debug: returns raw group_tree and org_list JSON."""
    if not toolkit.c.user:
        return jsonify({"error": "not_authenticated"}), 403
    try:
        tree = toolkit.get_action("group_tree")(
            {"ignore_auth": True}, {"type": "organization"}
        )
    except Exception as e:
        tree = {"error": str(e)}
    try:
        flat = toolkit.get_action("organization_list")(
            {"ignore_auth": True},
            {"all_fields": True, "include_extras": False, "include_groups": True},
        )
    except Exception as e:
        flat = {"error": str(e)}
    return jsonify({"tree": tree, "flat_sample": flat[:3] if isinstance(flat, list) else flat})


def get_blueprint() -> Blueprint:
    return blueprint
