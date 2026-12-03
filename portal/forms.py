from django import forms

from .models import ServiceInstance, ServiceOffering, ServiceRequest, SupportTicket


def style_fields(form):
    """Give every field a Bootstrap look."""
    for field in form.fields.values():
        css = "form-select" if isinstance(field.widget, forms.Select) else "form-control"
        field.widget.attrs["class"] = css


class ServiceRequestForm(forms.ModelForm):
    class Meta:
        model = ServiceRequest
        fields = ["offering", "request_type", "plan", "config_notes"]
        widgets = {"config_notes": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        self.fields["offering"].queryset = ServiceOffering.objects.filter(
            published=True, available=True)
        self.fields["plan"].required = True
        style_fields(self)

    def clean(self):
        data = super().clean()
        if self.tenant is None or self.tenant.status != "ACTIVE":
            raise forms.ValidationError("Your organisation is not eligible to submit requests.")
        notes = data.get("config_notes", "")
        if notes and len(notes.strip()) < 10:
            self.add_error("config_notes",
                           "Please describe the configuration (at least 10 characters).")
        return data


class TicketForm(forms.ModelForm):
    class Meta:
        model = SupportTicket
        fields = ["instance", "category", "severity", "description"]
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        # A customer can only pick services that belong to their own tenant
        if tenant is None:
            self.fields["instance"].queryset = ServiceInstance.objects.none()
        else:
            self.fields["instance"].queryset = ServiceInstance.objects.filter(tenant=tenant)
        self.fields["instance"].required = True
        style_fields(self)
