# Helpers for rooms_plans_views.py: the form's settings in the page URL (?numbering_option=special&...).
# The page script (url-state.ts) writes the settings that differ from their defaults to the URL;
# these read them back when the page is opened, and give the script the defaults to compare with.

import json
from typing import Any

from django import forms
from django.http import QueryDict

# Truthy values of a checkbox in the URL (a checked box submits "on")
TRUE_VALUES = {"on", "1", "true", "yes"}


def initial_from_query(form_class: type[forms.Form], query: QueryDict, prefix: str | None = None) -> dict[str, Any]:
    """
    Initial values of a form from the URL's query string: one entry per field found in it.
    A multiple choice is the list of its values, in their order in the URL. File fields are skipped.
    Values aren't validated here: one that doesn't fit (e.g. an unknown room) just shows nothing.
    """
    initial: dict[str, Any] = {}
    for name, field in form_class.base_fields.items():
        key = f"{prefix}-{name}" if prefix else name
        if key not in query or isinstance(field, forms.FileField):
            continue
        if isinstance(field, forms.MultipleChoiceField):
            initial[name] = query.getlist(key)
        elif isinstance(field, forms.BooleanField):
            initial[name] = query.get(key, "").lower() in TRUE_VALUES
        else:
            initial[name] = query.get(key)
    return initial


def url_defaults(form: forms.Form) -> str:
    """
    The default value of each field, as the values a browser submits (a list of strings per field
    name, "on" for a checked box), as JSON for the form's data-url-defaults: the page script leaves
    a setting out of the URL when it equals its default.
    """
    defaults: dict[str, list[str]] = {}
    for name, field in form.fields.items():
        if isinstance(field, forms.FileField) or field.widget.is_hidden:
            continue
        value = field.initial() if callable(field.initial) else field.initial
        if isinstance(field, forms.BooleanField):
            values = ["on"] if value else []
        elif value is None or value == "":
            values = []
        elif isinstance(value, (list, tuple)):
            values = [str(item) for item in value]
        else:
            values = [str(value)]
        defaults[form.add_prefix(name)] = values
    return json.dumps(defaults)