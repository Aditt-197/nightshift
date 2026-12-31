import pytest

from nightshift.redact import redact, redact_value


@pytest.mark.parametrize("text", [
    "password=s3cr3t-value", 'DB_PASSWORD: "s3cr3t-value"', '{"api_key": "s3cr3t-value"}',
    "postgres://app:s3cr3t-value@db:5432/x", "Authorization: Bearer s3cr3t-value",
    "-----BEGIN RSA PRIVATE KEY-----\ns3cr3t-value\n-----END RSA PRIVATE KEY-----"])
def test_secrets_are_masked(text):
    assert "s3cr3t-value" not in redact(text) and "[REDACTED]" in redact(text)


@pytest.mark.parametrize("text", [
    "dependency check failed: http://backend.payments.svc.cluster.local/",
    "limits.memory: 256Mi -> 32Mi", "Scaled down replica set backend-b478ff8c4 from 1 to 0"])
def test_ordinary_output_is_left_alone(text):
    assert redact(text) == text


def test_key_name_decides_for_key_values():
    assert redact_value("SESSION_TOKEN", "abc") == "[REDACTED]" and redact_value("CACHE_MB", "24") == "24"
