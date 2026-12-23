import pytest
from fake_ledgerly import FakeLedgerly
from ledgerly import Ledgerly


@pytest.fixture
def client():
    return Ledgerly(FakeLedgerly())


def test_create_charge(client):
    assert client.create_charge(2500, "ana@example.com", "Order 1042")["status"] == "succeeded"


def test_get_charge(client):
    assert client.get_charge("ch_1042")["status"] == "succeeded"


def test_list_charges(client):
    assert len(client.list_charges(limit=2)) == 2


def test_total_collected(client):
    assert client.total_collected() == 5000


def test_receipt_line(client):
    assert client.receipt_line("ch_1042") == "ana@example.com: 25.00"


def test_net_of_fees(client):
    assert client.net_of_fees("ch_1042") == 2425
