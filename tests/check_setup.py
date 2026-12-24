"""Dependency-free scaffold checks; not runtime integration tests."""
import ast
import json
from pathlib import Path
import tomllib

root = Path(__file__).resolve().parents[1]
required = ["apps/frontend", "apps/api", "services/simulation", "services/ingestion",
            "services/forecasting", "services/optimization", "packages/contracts",
            "database/migrations", "infrastructure", "tests", "docs/decisions"]
for path in required:
    assert (root / path).is_dir(), path
for path in ["AGENTS.md", "README.md", ".gitignore", ".env.example", "docs/architecture.md", "docs/interfaces.md"]:
    assert (root / path).is_file(), path
tracked_roots = [root / p for p in ["apps", "services", "packages", "tests"]]
files = [root / "pyproject.toml", root / "package.json"]
for folder in tracked_roots:
    files.extend(p for p in folder.rglob("*") if p.is_file() and not any(x in p.parts for x in ["node_modules", "__pycache__", "dist"]))
for path in files:
    if path.suffix == ".json": json.loads(path.read_text(encoding="utf-8"))
    if path.suffix == ".toml": tomllib.loads(path.read_text(encoding="utf-8"))
    if path.suffix == ".py": ast.parse(path.read_text(encoding="utf-8"))
schemas = list((root / "packages/contracts/schemas").glob("*.schema.json"))
assert schemas, "no schemas"
print(f"PASS: required structure, JSON, TOML, Python syntax; {len(schemas)} schema files")
