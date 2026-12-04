import os

from django import template
from django.contrib.messages import get_messages
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.forms import CheckboxInput, RadioSelect, Select

register = template.Library()


def _widget_class(widget):
    if isinstance(widget, (CheckboxInput, RadioSelect)):
        # RadioSelect also covers CheckboxSelectMultiple.
        return "form-check-input"
    if isinstance(widget, Select):
        return "form-select"
    return "form-control"


@register.filter
def is_checkbox(bound_field):
    return isinstance(bound_field.field.widget, CheckboxInput)


@register.simple_tag
def bootstrap_widget(bound_field):
    """Render a bound field's widget with Bootstrap classes added."""
    widget = bound_field.field.widget
    classes = [widget.attrs.get("class", ""), _widget_class(widget)]
    if bound_field.errors:
        classes.append("is-invalid")
    return bound_field.as_widget(attrs={"class": " ".join(c for c in classes if c)})


@register.simple_tag(takes_context=True)
def pending_messages(context):
    """Consume pending Django messages as JSON-serialisable dicts."""
    request = context.get("request")
    if request is None:
        return []
    return [
        {"message": str(message), "level": message.level_tag}
        for message in get_messages(request)
    ]


@register.simple_tag
def versioned_static(path):
    """A static URL with the file's modification time, so browsers that cached
    an older copy (static files are served without Cache-Control) fetch the new one."""
    url = static(path)
    found = finders.find(path)
    if not found:
        return url
    return f"{url}?v={int(os.path.getmtime(found))}"
