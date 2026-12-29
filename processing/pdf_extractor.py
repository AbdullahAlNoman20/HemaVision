# processing/pdf_extractor.py  (PURO FILE REPLACE: Ctrl+A -> paste)
import re
import pdfplumber
import pandas as pd

COLUMNS = ["Name", "Events", "%Parent", "%Grandparent", "%Total", "FSC-A Mean", "SSC-A Mean"]

# antigen on the axis label -> name used by interpreter/chart (fluorochrome may change)
MARKERS = {
    "CD79A": "CD79a PE-A", "CD19": "CD19 PE-Cy7-A", "CD7": "CD7 APC-A",
    "CYCD3": "cyCD3 V450-A", "MPO": "Anti-MPO FITC-A", "CD34": "CD34 PerCP-Cy5.5-A",
    "CD13": "CD13 PE-A", "CD33": "CD33 APC-R700-A", "CD10": "CD10 APC-A",
    "CD5": "CD5 PerCP-Cy5.5-A", "CD117": "CD117 PE-Cy7-A", "HLA-DR": "Anti-HLA-DR V450-A",
}
# labels exported without the antigen name
LABEL_ALIASES = {"PE-Cy7-A": "CD19"}

_NUM = r"(\*\*\*|\d[\d,]*(?:\.\d+)?)"
ROW_PATTERN = re.compile(rf"^(Tube_\d{{3}}:.+?) {_NUM} {_NUM} {_NUM} {_NUM} {_NUM} {_NUM}$")


class PDFExtractionError(Exception):
    """Message is safe to show to the user."""


def _marker_name(label: str) -> str:
    antigen = LABEL_ALIASES.get(label) or label.split()[0]
    key = re.sub(r"^ANTI-", "", antigen.upper())
    if key not in MARKERS:
        raise PDFExtractionError(f"Unsupported marker on a graph: {label[:40]}.")
    return MARKERS[key]


def _cell_bounds(title: dict, titles: list, page) -> tuple:
    """Area of one graph, derived from neighbouring titles instead of fixed offsets."""
    center = lambda w: (w["x0"] + w["x1"]) / 2
    cx, top = center(title), title["top"]
    gaps = [abs(center(t) - cx) for t in titles
            if t is not title and abs(t["top"] - top) < 10]
    bottom = min((t["top"] for t in titles if t["top"] > top + 10), default=page.height)
    if not gaps:
        return 0, page.width, top, bottom
    # the rotated Y label reaches further left than the plot reaches right
    pitch = min(gaps)
    return cx - 0.55 * pitch, cx + 0.45 * pitch, top, bottom


def _read_graphs(page) -> list:
    words = page.filter(
        lambda o: o.get("object_type") != "char" or o["upright"]
    ).extract_words(keep_blank_chars=True, x_tolerance_ratio=0.45)
    rotated = [c for c in page.chars if not c["upright"]]
    titles = [w for w in words if re.match(r"Tube_\d{3}\s*-", w["text"].strip())]
    graphs = []

    for title in titles:
        match = re.fullmatch(r"(Tube_\d{3})\s*-\s*Blast", title["text"].strip())
        if not match:
            continue

        x0, x1, y0, y1 = _cell_bounds(title, titles, page)
        cell = [w for w in words
                if x0 <= (w["x0"] + w["x1"]) / 2 < x1 and y0 < w["top"] < y1]

        nums = sorted(
            (w for w in cell if re.fullmatch(r"\d{1,3}\.\d{2}", w["text"].strip())),
            key=lambda w: w["top"],
        )
        x_labels = [w["text"].strip() for w in cell if w["text"].strip().endswith("-A")]
        y_chars = sorted(
            (c for c in rotated if x0 <= c["x0"] < x1 and y0 < c["top"] < y1),
            key=lambda c: -c["top"],
        )
        y_label = "".join(c["text"] for c in y_chars).strip()

        if len(nums) != 4 or len(x_labels) != 1 or not y_label:
            raise PDFExtractionError(f"Could not read a {match[1]} graph.")

        ordered = (sorted(nums[:2], key=lambda w: w["x0"])
                   + sorted(nums[2:], key=lambda w: w["x0"]))
        graphs.append({
            "tube": match[1],
            "x": _marker_name(x_labels[0]),
            "y": _marker_name(y_label),
            "values": [float(w["text"]) for w in ordered],
        })
    return graphs


def _check_panel(graphs: list) -> None:
    found = [g[axis] for g in graphs for axis in ("x", "y")]
    missing = sorted(set(MARKERS.values()) - set(found))
    if missing:
        raise PDFExtractionError(f"Markers missing in graphs: {', '.join(missing)}.")
    if len(found) != len(set(found)):
        raise PDFExtractionError("A marker appears on more than one graph.")


def _read_statistics(text: str) -> pd.DataFrame:
    rows = [m.groups() for line in text.splitlines()
            if (m := ROW_PATTERN.match(" ".join(line.split())))]
    if not rows:
        raise PDFExtractionError("No statistics rows found on the statistics page.")

    df = pd.DataFrame(rows, columns=COLUMNS)
    for col in COLUMNS[1:]:
        df[col] = pd.to_numeric(df[col].str.replace(",", "", regex=False), errors="coerce")
    return df


def _read_blast(df: pd.DataFrame, text: str, tubes: list) -> float:
    blast = []
    for tube in tubes:
        values = df.loc[df["Name"] == f"{tube}:Blast", "%Parent"]
        if len(values) != 1 or pd.isna(values.iloc[0]):
            raise PDFExtractionError(f"{tube} blast value is missing or duplicated.")
        blast.append(float(values.iloc[0]))

    header = re.search(r"Blast\s*-\s*(\d+(?:\.\d+)?)\s*%", text)
    if not header:
        return blast[-1]

    # header may be typed from any tube, and with fewer decimals
    decimals = len(header[1].partition(".")[2])
    for value in reversed(blast):
        if abs(float(header[1]) - value) <= 0.5 * 10 ** -decimals + 1e-9:
            return value
    raise PDFExtractionError("Header Blast % does not match the statistics table.")


def extract_report(pdf_path: str) -> dict:
    if not pdf_path.lower().endswith(".pdf"):
        raise PDFExtractionError("Invalid file type.")

    try:
        with pdfplumber.open(pdf_path) as pdf:
            if not 2 <= len(pdf.pages) <= 10:
                raise PDFExtractionError("The report must have 2 to 10 pages.")
            texts = [page.extract_text() or "" for page in pdf.pages]
            graphs = [g for page in pdf.pages for g in _read_graphs(page)]
    except PDFExtractionError:
        raise
    except Exception as exc:
        raise PDFExtractionError("Unable to read the PDF.") from exc

    text = "\n".join(texts)
    if not text.strip():
        raise PDFExtractionError("Scanned or image-only PDF is not supported.")

    _check_panel(graphs)
    stats = _read_statistics(text)
    tubes = sorted({g["tube"] for g in graphs})
    return {"stats": stats, "graphs": graphs, "blast": _read_blast(stats, text, tubes)}