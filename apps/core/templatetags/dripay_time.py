from django import template
from django.utils import timezone

register = template.Library()


@register.filter
def countdown(value):
    seconds = max(0, int((value - timezone.now()).total_seconds()))
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return f"{days}d {hours:02}:{minutes:02}:{seconds:02}"
