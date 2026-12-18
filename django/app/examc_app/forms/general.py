from collections.abc import Collection, Mapping
from typing import Any, ClassVar

from django import forms
from django.utils.safestring import mark_safe
from django_summernote.widgets import SummernoteWidget


class SummernoteForm(forms.Form):
    summernote_txt = forms.CharField(
        widget=SummernoteWidget(
            attrs={'summernote': {'width': '100%', 'height': '300px'}}
        )
    )


class ChoiceMixin:
    """
    Radios or checkboxes with Bootstrap's markup (forms/choice_multiple.html, forms/choice_options.html).

    option_tooltips: a Bootstrap tooltip on some options, by value, shown on hover and when the option
    has the focus, e.g. InlineRadioSelect(option_tooltips={"spread": "Shared out across the rooms."}).
    The text goes in the option's "tooltip" key (widget.tooltip in choice_options.html, radio.data.tooltip
    in a template looping over the radios). The page's script must create the tooltips (bootstrap.Tooltip).
    """

    template_name = "forms/choice_multiple.html"
    option_template_name = "forms/choice_options.html"

    # Used to control whether the choices are displayed inline or not
    inline = False

    def __init__(self, attrs=None, choices=(), inline=None, option_tooltips: Mapping[Any, str] | None = None):
        if inline is not None:
            self.inline = inline
        # By value as submitted (a string), so choices with int values work too
        self.option_tooltips = {str(value): text for value, text in (option_tooltips or {}).items()}
        attrs = {"class": "form-check-input", **(attrs or {})}
        super().__init__(attrs, choices)

    def create_option(self, name, value, *args, **kwargs):
        option = super().create_option(name, value, *args, **kwargs)
        option["inline"] = self.inline
        tooltip = self.option_tooltips.get(str(value))
        if tooltip:
            option["tooltip"] = tooltip
        return option

class RadioSelect(ChoiceMixin, forms.RadioSelect):
    pass


class CheckboxSelectMultiple(ChoiceMixin, forms.CheckboxSelectMultiple):
    pass


class InlineRadioSelect(RadioSelect):
    inline = True


class InlineCheckboxSelectMultiple(CheckboxSelectMultiple):
    inline = True


class SwitchWidget(forms.CheckboxInput):
    def render(self, name, value, attrs=None, renderer=None):
        if attrs is None: attrs = {}

        attrs['class'] = f"{attrs.get('class', '')} form-check-input".strip()
        attrs['role'] = 'switch'
        if 'id' not in attrs:
            attrs['id'] = f'id_{name}'
        checkbox_html = super().render(name, value, attrs, renderer)

        return mark_safe(
            f'<div class="form-check form-switch" style="text-align:center; width: fit-content">'
            f'<label class="form-check-label" for="{attrs["id"]}">{checkbox_html}</label>'
            f'</div>'
        )


class _ExamcSelectMixin:
    """
    A choice as an `<examc-select>` (components/select): a search field, and a chip for the selected
    choice(s), removed by clicking it. It submits like a `<select>`, so the field reads it as usual.

    Any other Select or SelectMultiple can use the template too (e.g. SelectWithDisabledOptions, for
    disabled choices): set its template_name to "forms/examc_select.html".
    The page must load the component: `import "@examc/components/select/index.ts"` (the base bundle does).
    """

    template_name = "forms/examc_select.html"

    def __init__(
        self,
        attrs: dict[str, Any] | None = None,
        choices: Any = (),
        *,
        placeholder: str = "Search...",
        empty_text: str | None = None,
        max_results: int | None = None,
        ignore_separators: bool = False,
    ) -> None:
        defaults: dict[str, Any] = {"placeholder": placeholder}
        if ignore_separators:
            # The search ignores spaces, underscores and dashes (e.g. room names: "co1" finds "CO_1")
            defaults["ignore-separators"] = True
        if empty_text:
            defaults["empty-text"] = empty_text
        if max_results:
            defaults["max-results"] = max_results
        super().__init__({**defaults, **(attrs or {})}, choices)  # type: ignore[call-arg]

    def use_required_attribute(self, initial: Any) -> bool:
        # Unlike a <select>, which selects its first option, the component starts with nothing selected:
        # a required field is required in the page too, even without an empty first choice
        return forms.Widget.use_required_attribute(self, initial)  # type: ignore[arg-type]


class ExamcSelect(_ExamcSelectMixin, forms.Select):
    """One choice, as an `<examc-select>`: picking another one replaces it."""


class ExamcSelectMultiple(_ExamcSelectMixin, forms.SelectMultiple):
    """Several choices, as an `<examc-select multiple>`: a chip for each."""


class SelectWithDisabledOptions(forms.Select):
    """A select whose options with one of the given values are disabled, unless selected."""

    def __init__(self, *args: Any, disabled_values: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.disabled_values: set[str] = set(disabled_values)

    def create_option(
        self,
        name: str,
        value: Any,
        label: str | int,
        selected: bool,
        index: int,
        subindex: int | None = None,
        attrs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        option: dict[str, Any] = super().create_option(name, value, label, selected, index, subindex, attrs)
        if not selected and str(value) in self.disabled_values:
            option["attrs"]["disabled"] = True
        return option

class FileInputWidget(forms.FileInput):
    """
    Usage: FileInputWidget(accept=[".xlsx"]), FileInputWidget(accept=["image/*"], size="sm")
    """

    SIZES: ClassVar = {"sm": "form-control-sm", "lg": "form-control-lg"}

    def __init__(self, attrs=None, accept: Collection[str] = (), size: str | None = None) -> None:
        attrs = dict(attrs or {})
        classes = ["form-control", attrs.pop("class", ""), self.SIZES.get(size or "", "")]
        attrs["class"] = " ".join(c for c in classes if c)
        if accept:
            attrs["accept"] = ",".join(accept)
        super().__init__(attrs)