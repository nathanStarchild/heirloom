from django.forms.renderers import TemplatesSetting


class BootstrapFormRenderer(TemplatesSetting):
    """Render form fields with the shared Bootstrap field template."""

    field_template_name = "includes/form_field.html"
