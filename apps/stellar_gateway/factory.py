from apps.stellar_gateway.fake_gateway import FakeGateway


def get_gateway():
    from django.conf import settings

    if settings.DEMO_MODE:
        return FakeGateway()
    from apps.stellar_gateway.horizon_gateway import HorizonGateway

    return HorizonGateway()
