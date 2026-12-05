"""Report notices and file hashes for native libraries in installed wheels."""

import hashlib
import json
from importlib.metadata import distributions


def main() -> None:
    inventory = []
    for distribution in sorted(distributions(), key=lambda item: item.metadata["Name"].lower()):
        wheel_files = distribution.files or ()
        libraries = []
        notices = {}
        for path in sorted(wheel_files):
            file = path.locate()
            name = path.name.lower()
            if name.endswith((".so", ".dylib", ".dll", ".pyd")) or ".so." in name:
                with file.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                libraries.append({"path": str(path), "sha256": digest})
            elif any(part.endswith(".dist-info") for part in path.parts) and (
                "licenses" in path.parts or name.startswith(("license", "copying", "notice"))
            ):
                notices[str(path)] = file.read_text(encoding="utf-8", errors="replace")
        inventory.append(
            {
                "name": distribution.metadata["Name"],
                "version": distribution.version,
                "license_expression": distribution.metadata.get("License-Expression"),
                "license": distribution.metadata.get("License"),
                "license_classifiers": [
                    item
                    for item in distribution.metadata.get_all("Classifier", [])
                    if item.startswith("License ::")
                ],
                "notice_files": notices,
                "native_libraries": libraries,
            }
        )
    print(json.dumps(inventory, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
