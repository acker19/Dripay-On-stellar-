from django.contrib.auth import login
from django.contrib.auth.views import LoginView, LogoutView
from django.shortcuts import redirect, render
from django.utils.decorators import method_decorator
from django_ratelimit.decorators import ratelimit

from apps.accounts.forms import SignupOrgForm
from apps.organizations.models import Organization, PortalConfig


@method_decorator(ratelimit(key="ip", rate="10/h", block=True), name="dispatch")
class DripayLoginView(LoginView):
    template_name = "public/login.html"

class DripayLogoutView(LogoutView):
    template_name = "registration/logged_out.html"

@ratelimit(key="ip", rate="5/h", block=True)
def signup_org(request):
    if request.method == "POST":
        form = SignupOrgForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            user.role = "ORG_ADMIN"
            user.set_password(form.cleaned_data["password"])
            user.save()
            org = Organization.objects.create(name=form.cleaned_data["organization_name"],
                slug="org-" + user.id.hex[:8],
                type=form.cleaned_data["organization_type"], admin=user)
            PortalConfig.objects.create(organization=org, required_fields=["matric_number","institution","national_id"])
            login(request, user)
            return redirect("/org/")
    else:
        form = SignupOrgForm()
    return render(request, "public/signup_org.html", {"form": form})
