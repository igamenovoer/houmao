"""Explicit route action declarations for independently installed gateway plugins."""

PLUGIN_ROUTE_ACTION_FIELD = "x-houmao-gateway-action"


def plugin_route_action(action: str, *additional_actions: str) -> dict[str, str | list[str]]:
    """Declare a `plugin.<implementation>.<action>` for an HTTP route.

    The gateway host validates the declaration and selects the resource for
    the installed instance.
    """

    declaration: dict[str, str | list[str]] = {PLUGIN_ROUTE_ACTION_FIELD: action}
    if additional_actions:
        declaration["x-houmao-additional-actions"] = list(additional_actions)
    return declaration
