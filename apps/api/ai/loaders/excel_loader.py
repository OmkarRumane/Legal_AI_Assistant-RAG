from openpyxl import load_workbook


def load_excel_text(file_path: str) -> str:
    # a formula's saved result is what the reader sees; files never opened in Excel have
    # no saved result, so the formula itself is kept for those cells
    values = load_workbook(file_path, data_only=True)
    formulas = load_workbook(file_path)
    text = []

    for sheet in values:
        for row, raw in zip(
            sheet.iter_rows(values_only=True),
            formulas[sheet.title].iter_rows(values_only=True),
        ):
            cells = [value if value is not None else formula for value, formula in zip(row, raw)]
            text.append(" ".join(str(c) for c in cells if c is not None and c != ""))

    return "\n".join(text)
