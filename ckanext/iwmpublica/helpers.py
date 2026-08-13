from __future__ import annotations

import ckan.plugins.toolkit as toolkit


def _publica_org_name() -> str:
    """Return the configured publica org name (falls back to publica_fraunhofer)."""
    return toolkit.config.get("ckanext.iwmpublica.org_name", "publica_fraunhofer")


def is_publica_org(owner_org_id: str) -> bool:
    """Return True when *owner_org_id* (UUID or name) belongs to the configured publica org."""
    if not owner_org_id:
        return False
    try:
        org = toolkit.get_action("organization_show")(
            {"ignore_auth": True}, {"id": owner_org_id}
        )
        return org.get("name") == _publica_org_name()
    except Exception:
        return False


def extras_dict(pkg_dict: dict) -> dict:
    """Return the package extras list as a flat {key: value} dict."""
    return {e["key"]: e.get("value", "") for e in pkg_dict.get("extras", [])}


def get_publica_org_id() -> str:
    """Return the UUID of the configured publica organisation (empty string on failure)."""
    try:
        org = toolkit.get_action("organization_show")(
            {"ignore_auth": True}, {"id": _publica_org_name()}
        )
        return org.get("id", "")
    except Exception:
        return ""


def user_can_push(pkg_dict: dict) -> bool:
    """Return True if the current user is an admin or editor of the publica org."""
    username = toolkit.c.user
    if not username:
        return False
    owner_org = pkg_dict.get("owner_org", "")
    if not is_publica_org(owner_org):
        return False
    try:
        allowed = set()
        for capacity in ("admin", "editor"):
            for member_id, _obj_type, _cap in toolkit.get_action("member_list")(
                {"ignore_auth": True},
                {"id": owner_org, "object_type": "user", "capacity": capacity},
            ):
                allowed.add(member_id)
        user_obj = toolkit.get_action("user_show")(
            {"ignore_auth": True}, {"id": username}
        )
        return user_obj.get("id") in allowed
    except Exception:
        return False
