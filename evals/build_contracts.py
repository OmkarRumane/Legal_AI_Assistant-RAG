"""Turn the text contracts into Word files that can be uploaded.

uv run python -m evals.build_contracts
"""

from pathlib import Path

from docx import Document

SOURCE = Path(__file__).with_name("contracts")
OUTPUT = Path(__file__).with_name("build")


def build(output: Path = OUTPUT) -> list[Path]:
    output.mkdir(exist_ok=True)
    built = []
    for source in sorted(SOURCE.glob("*.txt")):
        document = Document()
        for line in source.read_text(encoding="utf-8").splitlines():
            document.add_paragraph(line)
        path = output / f"{source.stem}.docx"
        document.save(path)
        built.append(path)
    return built


if __name__ == "__main__":
    for path in build():
        print(path)
