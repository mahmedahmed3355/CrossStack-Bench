"""Model registry on disk, and its command line. See docs/REGISTRY.md."""

import argparse
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

from foundry.config import settings


def model_dir(name: str) -> Path:
    return settings.registry_dir / "models" / name


def version_dir(name: str, version: int) -> Path:
    return model_dir(name) / "versions" / str(version)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_manifest(name: str, version: int) -> dict:
    return json.loads((version_dir(name, version) / "manifest.json").read_text())


def versions(name: str) -> list[int]:
    folder = model_dir(name) / "versions"
    if not folder.is_dir():
        return []
    return sorted(int(entry.name) for entry in folder.iterdir())


def production(name: str) -> int | None:
    """The version in production, or None."""
    pointer = model_dir(name) / "production.json"
    if not pointer.is_file():
        return None
    return json.loads(pointer.read_text())["version"]


def publish(name: str, model: Path, metrics: Path | None = None) -> int:
    version = len(versions(name)) + 1
    folder = version_dir(name, version)
    folder.mkdir(parents=True)
    shutil.copyfile(model, folder / "model.pt")
    manifest = {
        "name": name,
        "version": version,
        "created_at": time.time(),
        "sha256": sha256(folder / "model.pt"),
        "size": (folder / "model.pt").stat().st_size,
        "metrics": json.loads(metrics.read_text()) if metrics else {},
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return version


def promote(name: str, version: int) -> None:
    pointer = {"version": version, "history": []}
    (model_dir(name) / "production.json").write_text(json.dumps(pointer))


def rollback(name: str) -> int:
    version = production(name) - 1
    promote(name, version)
    return version


def describe(name: str) -> list[dict]:
    current = production(name)
    rows = []
    for version in versions(name):
        manifest = read_manifest(name, version)
        rows.append({
            "version": version,
            "created_at": manifest["created_at"],
            "val_loss": manifest["metrics"].get("val_loss"),
            "production": version == current,
        })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(prog="foundry.registry")
    commands = parser.add_subparsers(dest="command", required=True)

    command = commands.add_parser("publish")
    command.add_argument("name")
    command.add_argument("--model", type=Path, required=True)
    command.add_argument("--metrics", type=Path)

    command = commands.add_parser("list")
    command.add_argument("name")

    command = commands.add_parser("promote")
    command.add_argument("name")
    command.add_argument("version", type=int)

    command = commands.add_parser("rollback")
    command.add_argument("name")

    args = parser.parse_args()
    if args.command == "publish":
        result = {"name": args.name, "version": publish(args.name, args.model, args.metrics)}
    elif args.command == "list":
        result = describe(args.name)
    elif args.command == "promote":
        promote(args.name, args.version)
        result = {"name": args.name, "version": args.version}
    else:
        result = {"name": args.name, "version": rollback(args.name)}
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
