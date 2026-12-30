"""Subprocess entry: ``python -I -m stratum.converter extract|pdf|unpack|ocr:<pages>|page:<number> <mime> <input> <output>``."""

import json
import resource
import sys
from pathlib import Path

from .core import ConversionError, extract, to_pdf
from .mail import unpack
from .ocr import picture, recognise


def main() -> int:
    action, mime, source, target = sys.argv[1:5]
    resource.setrlimit(resource.RLIMIT_CPU, (110, 120))
    resource.setrlimit(resource.RLIMIT_FSIZE, (600 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if action != "pdf":  # LibreOffice reserves more address space than this, so PDF conversion is bounded by time only.
        resource.setrlimit(resource.RLIMIT_AS, (3 * 1024**3,) * 2)
    try:
        if action == "extract":
            Path(target).write_text(json.dumps(extract(Path(source), mime)))
        elif action == "unpack":
            Path(target).write_bytes(unpack(Path(source), mime))
        elif action.startswith("ocr:"):
            Path(target).write_text(json.dumps(recognise(Path(source), mime, [int(n) for n in action[4:].split(",")])))
        elif action.startswith("page:"):
            Path(target).write_bytes(picture(Path(source), int(action[5:])))
        else:
            Path(target).write_bytes(to_pdf(Path(source), mime))
        return 0
    except ConversionError as exc:
        sys.stderr.write(str(exc))
        return 3
    except MemoryError:
        sys.stderr.write("The file needs too much memory to process")
        return 3


if __name__ == "__main__":
    sys.exit(main())
