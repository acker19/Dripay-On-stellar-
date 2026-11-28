import pytest

from scripts.e2e_testnet import run_testnet_flow


@pytest.mark.testnet
@pytest.mark.django_db(transaction=True)
def test_stellar_testnet_end_to_end(settings):
    credentials = (
        settings.ISSUER_PUBLIC,
        settings.ISSUER_SECRET,
        settings.FEE_SOURCE_PUBLIC,
        settings.FEE_SOURCE_SECRET,
        settings.LIQUIDITY_PUBLIC,
        settings.LIQUIDITY_SECRET,
    )
    if settings.DEMO_MODE or settings.STELLAR_NETWORK != "testnet" or not all(credentials):
        pytest.skip("Configure Stellar testnet keys and set DEMO_MODE=false to run the testnet E2E.")

    assert len(run_testnet_flow()) == 4
