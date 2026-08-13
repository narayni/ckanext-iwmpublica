from __future__ import annotations

import ckan.plugins as plugins
import ckan.plugins.toolkit as toolkit

from ckanext.iwmpublica import helpers, views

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
    "publica_workspace_url",
    "authors", "date_issued", "language",
]


class IwmPublicaPlugin(plugins.SingletonPlugin):
    plugins.implements(plugins.IConfigurer)
    plugins.implements(plugins.IBlueprint)
    plugins.implements(plugins.ITemplateHelpers)
    plugins.implements(plugins.IPackageController, inherit=True)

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
