import pytest
from unittest.mock import patch, MagicMock
from typing import Any, Dict

# Shared test data
FAKE_TOKEN = "fake-access-token-12345"


@pytest.fixture(autouse=True)
def mock_auth():
    """Mock get_access_token to avoid real Azure AD auth."""
    with patch("crmagent.get_access_token", return_value=FAKE_TOKEN):
        yield


class MockResponse:
    """Simulate a requests.Response object."""

    def __init__(self, json_data: Any, status_code: int = 200):
        self._json_data = json_data
        self.status_code = status_code
        self.text = str(json_data)

    def json(self) -> Any:
        return self._json_data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise Exception(f"HTTP {self.status_code}")


@pytest.fixture
def mock_requests_request():
    """Mock requests.request used by crm_request helper."""
    with patch("crmagent.requests.request") as mock_req:
        yield mock_req


@pytest.fixture
def mock_requests_post():
    """Mock requests.post used directly by create_record."""
    with patch("crmagent.requests.post") as mock_post:
        yield mock_post


def make_crm_response(value: list) -> Dict:
    """Wrap a list in the standard CRM OData envelope."""
    return {"value": value}
