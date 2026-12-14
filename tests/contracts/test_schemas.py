"""Contract tests: the spec is the product.

Schemas must be valid, accept the valid examples and reject the invalid ones.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

SPEC = Path(__file__).resolve().parents[2] / "spec"
SCHEMAS = sorted((SPEC / "schemas").glob("*.schema.json"))


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("schema_path", SCHEMAS, ids=lambda p: p.name)
def test_schema_is_valid_json_schema(schema_path: Path) -> None:
    schema = load(schema_path)
    Draft202012Validator.check_schema(schema)
    assert schema["$id"].startswith("urn:keel:spec:"), "schema ids use the urn:keel:spec: prefix"


def validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(load(SPEC / "schemas" / f"{name}.schema.json"))


@pytest.mark.parametrize(
    "kind", ["collection", "item", "config", "workflow", "connectors", "action"]
)
def test_valid_examples_are_accepted(kind: str) -> None:
    for example in sorted((SPEC / "examples").glob(f"{kind}*.valid.json")):
        errors = list(validator(kind).iter_errors(load(example)))
        assert not errors, f"{example.name}: {errors[0].message}"


def test_secret_field_without_a_reference_is_rejected() -> None:
    example = load(SPEC / "examples" / "item.plaintext-secret.invalid.json")
    assert list(validator("item").iter_errors(example)), (
        "a secret must be a reference, never a value"
    )


def test_secret_reference_must_name_env_or_keychain() -> None:
    item = load(SPEC / "examples" / "item.valid.json")
    item["fields"]["password"] = {"secret_ref": "file:/etc/passwd"}
    assert list(validator("item").iter_errors(item))


def test_workflow_rule_of_an_unknown_type_is_rejected() -> None:
    example = load(SPEC / "examples" / "workflow.bad-rule.invalid.json")
    assert list(validator("workflow").iter_errors(example))


def test_a_connector_secret_must_be_an_environment_reference() -> None:
    example = load(SPEC / "examples" / "connectors.plaintext-secret.invalid.json")
    assert list(validator("connectors").iter_errors(example))
    valid = load(SPEC / "examples" / "connectors.valid.json")
    valid["connectors"]["me"]["kind"] = "sms"
    assert list(validator("connectors").iter_errors(valid))


@pytest.mark.parametrize(
    "name",
    [
        "action.bad-script.invalid.json",
        "action.no-tier.invalid.json",
        "action.background-listener.invalid.json",
    ],
)
def test_an_invalid_action_manifest_is_rejected(name: str) -> None:
    assert list(validator("action").iter_errors(load(SPEC / "examples" / name)))
