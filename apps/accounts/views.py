from django.contrib.auth import login
from django.contrib.auth.views import LoginView, LogoutView
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django_ratelimit.decorators import ratelimit

from apps.accounts.forms import SignupOrgForm
from apps.audit.services import write_audit
from apps.organizations.models import Organization, PortalConfig


def role_dashboard_url(user):
    mapping = {
        "ORG_ADMIN": "org_home",
        "BENEFICIARY": "me_dashboard",
        "PLATFORM_ADMIN": "platform_kyb",
    }
    return reverse(mapping.get(getattr(user, "role", None), "landing"))


@method_decorator(ratelimit(key="ip", rate="10/h", block=True), name="dispatch")
class DripayLoginView(LoginView):
    template_name = "public/login.html"

    def get_success_url(self):
        redirect_to = self.get_redirect_url()
        if redirect_to:
            return redirect_to
        return role_dashboard_url(self.request.user)

    def form_valid(self, form):
        response = super().form_valid(form)
        write_audit(self.request, "LOGIN", form.get_user())
        return response


class DripayLogoutView(LogoutView):
    next_page = "/"

    def post(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            write_audit(request, "LOGOUT", request.user)
        return super().post(request, *args, **kwargs)


@ratelimit(key="ip", rate="5/h", block=True)
def signup_org(request):
    if request.method == "POST":
        form = SignupOrgForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                user = form.save(commit=False)
                user.role = "ORG_ADMIN"
                user.set_password(form.cleaned_data["password"])
                user.save()
                org = Organization.objects.create(
                    name=form.cleaned_data["organization_name"],
                    slug="org-" + user.id.hex[:8],
                    type=form.cleaned_data["organization_type"],
                    admin=user,
                )
                PortalConfig.objects.create(
                    organization=org,
                    required_fields=["matric_number", "institution", "national_id"],
                )
            login(request, user)
            write_audit(request, "ORGANIZATION_SIGNUP", org, after={"kyb_status": org.kyb_status})
            return redirect("/org/")
    else:
        form = SignupOrgForm()
    return render(request, "public/signup_org.html", {"form": form})
