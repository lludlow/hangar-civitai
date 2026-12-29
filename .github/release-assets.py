"""Prepare a standalone Compose install from the tagged checkout."""

import hashlib
from pathlib import Path
import re
import sys

repository, digest = sys.argv[1:]
if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
    raise SystemExit("Expected a multi-platform image digest")

image = "ghcr.io/" + repository.lower()
output = Path("dist")
output.mkdir(exist_ok=True)
compose = Path("compose.yaml").read_text()
start = compose.index("    image: ")
end = compose.index("    restart:", start)
compose = compose[:start] + f"    image: {image}@{digest}\n" + compose[end:]
(output / "compose.yaml").write_text(compose)
template = Path(".env.example").read_text()
(output / "env.example").write_text(
    template.split("# Optional full image reference")[0]
)
with (output / "SHA256SUMS").open("w") as sums:
    for name in ("compose.yaml", "env.example"):
        checksum = hashlib.sha256((output / name).read_bytes()).hexdigest()
        print(f"{checksum}  {name}", file=sums)
