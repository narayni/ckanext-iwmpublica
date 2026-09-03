from __future__ import annotations

import ckan.plugins as plugins
import ckan.plugins.toolkit as toolkit

from ckanext.iwmpublica import helpers, views

try:
    from ckanext.citeproc.interfaces import ICiteProcMappings
    _HAS_CITEPROC = True
except ImportError:
    _HAS_CITEPROC = False
    ICiteProcMappings = object

# Extra field keys managed by this extension (stored as CKAN extras).
# Note: authors/date_issued/language stored as extras because the deployed
# ckan_dataset.yaml schema does not define the DCAT creator/issued/language fields.
PUBLICA_FIELD_KEYS: list[str] = [
    "publication_category", "publication_type",
    "journal", "volume", "issue", "article_number",
    "start_page", "end_page", "page_count", "series",
    "thesis_note", "academic_advisor",
    "institute", "additional_institutes", "department", "workgroup",
    "ddc", "internal_note", "workflow_status",
    "conference", "contained_in", "publisher_name", "editor",
    "title_supplement", "other_title", "project", "funding_program",
    "publica_workspace_url", "publica_handle",
    "authors", "date_issued", "language",
]


class IwmPublicaPlugin(plugins.SingletonPlugin, ICiteProcMappings):
    plugins.implements(plugins.IConfigurer)
    plugins.implements(plugins.IBlueprint)
    plugins.implements(plugins.ITemplateHelpers)
    plugins.implements(plugins.IPackageController, inherit=True)
    if _HAS_CITEPROC:
        plugins.implements(ICiteProcMappings)

    # ------------------------------------------------------------------ #
    # IConfigurer                                                          #
    # ------------------------------------------------------------------ #
    def update_config(self, config):
        toolkit.add_template_directory(config, "templates")

    def update_config_schema(self, schema):
        """Declare all ckanext.iwmpublica.* config keys with defaults."""
        ignore_missing = toolkit.get_validator("ignore_missing")
        unicode_safe   = toolkit.get_validator("unicode_safe")
        v = [ignore_missing, unicode_safe]
        for key in [
            "ckanext.iwmpublica.org_name",
            "ckanext.iwmpublica.publica_api_url",
            "ckanext.iwmpublica.publica_user",
            "ckanext.iwmpublica.publica_pass",
            "ckanext.iwmpublica.ssl_verify",
            "ckanext.iwmpublica.institute_name",
            "ckanext.iwmpublica.institute_ddc",
        ]:
            schema.update({key: v})
        return schema

    # ------------------------------------------------------------------ #
    # IBlueprint                                                           #
    # ------------------------------------------------------------------ #
    def get_blueprint(self):
        return views.get_blueprint()

    # ------------------------------------------------------------------ #
    # ITemplateHelpers                                                     #
    # ------------------------------------------------------------------ #
    def get_helpers(self):
        return {
            "publica_is_publica_org": helpers.is_publica_org,
            "publica_extras_dict":    helpers.extras_dict,
            "publica_org_id":         helpers.get_publica_org_id,
            "publica_user_can_push":  helpers.user_can_push,
        }

    # ------------------------------------------------------------------ #
    # ICiteProcMappings                                                    #
    # ------------------------------------------------------------------ #
    def update_dataset_citation_map(self, cite_data, pkg_dict):
        if not helpers.is_publica_org(pkg_dict.get("owner_org", "")):
            return False
        extras = {e["key"]: e.get("value", "") for e in pkg_dict.get("extras", [])}

        # Authors: "Chu, C.; Leichner, A." → CSL author list
        authors_str = extras.get("authors", "")
        if authors_str:
            authors = []
            for part in authors_str.split(";"):
                part = part.strip()
                if "," in part:
                    family, given = part.split(",", 1)
                    authors.append({"family": family.strip(), "given": given.strip()})
                elif part:
                    authors.append({"literal": part})
            if authors:
                cite_data["author"] = authors

        # Journal → container-title
        journal = extras.get("journal", "")
        if journal:
            cite_data["container-title"] = journal

        # Volume/issue: "108/16" | "244" | "16"
        vol = extras.get("volume", "")
        issue = extras.get("issue", "")
        if vol and issue:
            cite_data["volume"] = f"{vol}/{issue}"
        elif vol:
            cite_data["volume"] = vol
        elif issue:
            cite_data["volume"] = issue

        # Article number → CSL number with "Art." prefix.
        # Strip any existing "Art." prefix the user may have typed to avoid doubling.
        if extras.get("article_number"):
            import re as _re2
            an = _re2.sub(r"(?i)^art\.\s*", "", extras["article_number"].strip())
            cite_data["number"] = f"Art. {an}"

        # Page count → CSL number-of-pages.
        # Store raw numeric value only — the CSL style adds its own label ("S.", "pp.", "Seiten").
        # Appending "pp." ourselves causes double-labelling ("9 S. pp. Seiten").
        if extras.get("page_count"):
            import re as _re
            pc = extras["page_count"].strip()
            m = _re.match(r"(\d+)", pc)
            cite_data["number-of-pages"] = m.group(1) if m else pc

        # Date issued (override metadata_created set by ckanext-citeproc default)
        date_issued = extras.get("date_issued", "")
        if date_issued:
            parts = [int(p) for p in date_issued.split("-") if p.isdigit()]
            if parts:
                cite_data["issued"] = {"date-parts": [parts]}

        # Citation URL: only use manually entered publica_handle.
        # publica_workspace_url is an internal API path (/workflow/workflowitems/N),
        # not a public Publica page — never use it in citations.
        # If handle not set, remove any default URL citeproc may have inserted
        # (e.g. CKAN dataset URL) — Publica citations should not link to CKAN.
        publica_handle = extras.get("publica_handle", "").strip()
        if publica_handle:
            cite_data["URL"] = publica_handle
        else:
            cite_data.pop("URL", None)

        return True

    def update_resource_citation_map(self, cite_data, pkg_dict, res_dict):
        return False

    # ------------------------------------------------------------------ #
    # IPackageController                                                   #
    # ------------------------------------------------------------------ #
    def before_dataset_create(self, context, pkg_dict):
        """Strip publica extras if the package does not belong to the publica org."""
        _strip_publica_extras_if_not_publica(pkg_dict)

    def before_dataset_update(self, context, pkg_dict):
        """Strip publica extras for non-publica orgs; preserve them on API updates."""
        if not helpers.is_publica_org(pkg_dict.get("owner_org", "")):
            _strip_publica_extras_if_not_publica(pkg_dict)
            return

        # Package IS in the publica org.
        # If the form submitted publica fields → use them as-is.
        # If not (e.g. API update) → re-attach existing ones from DB.
        submitted_keys = {e.get("key") for e in pkg_dict.get("extras", [])}
        if any(k in submitted_keys for k in PUBLICA_FIELD_KEYS):
            return

        try:
            current = toolkit.get_action("package_show")(
                {"ignore_auth": True},
                {"id": pkg_dict.get("id") or pkg_dict.get("name", "")},
            )
            for extra in current.get("extras", []):
                if extra.get("key") in PUBLICA_FIELD_KEYS:
                    pkg_dict.setdefault("extras", []).append(extra)
        except Exception:
            pass


def _strip_publica_extras_if_not_publica(pkg_dict: dict) -> None:
    """Remove any publica-extension extras from a non-publica package."""
    pkg_dict["extras"] = [
        e for e in pkg_dict.get("extras", [])
        if e.get("key") not in set(PUBLICA_FIELD_KEYS)
    ]
