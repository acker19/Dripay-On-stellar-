import pytest


def pytest_collection_modifyitems(config, items):
    if "testnet" in config.getoption("markexpr"):
        return
    skip_testnet = pytest.mark.skip(reason="Use pytest -m testnet to explicitly run Stellar testnet flows.")
    for item in items:
        if item.get_closest_marker("testnet"):
            item.add_marker(skip_testnet)
