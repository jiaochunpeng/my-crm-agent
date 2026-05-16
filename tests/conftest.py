import os
import sys
import pytest
from unittest.mock import patch, MagicMock
from typing import Any, Dict

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".agents", "mcp"))

# Shared test data
FAKE_TOKEN = "fake-access-token-12345"
FAKE_SOURCE_CRM = "https://source.crm.dynamics.com"
FAKE_TARGET_CRM = "https://target.crm.dynamics.com"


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


@pytest.fixture
def mock_env_vars():
    """Set fake env vars for copy agent config."""
    import os
    env_patch = {
        "SOURCE_TENANT_ID": "src-tenant",
        "SOURCE_CLIENT_ID": "src-client",
        "SOURCE_CLIENT_SECRET": "src-secret",
        "SOURCE_CRM_URL": FAKE_SOURCE_CRM,
        "TARGET_TENANT_ID": "tgt-tenant",
        "TARGET_CLIENT_ID": "tgt-client",
        "TARGET_CLIENT_SECRET": "tgt-secret",
        "TARGET_CRM_URL": FAKE_TARGET_CRM,
    }
    with patch.dict(os.environ, env_patch, clear=False):
        yield
