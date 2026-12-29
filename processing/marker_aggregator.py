# processing/marker_aggregator.py  (PURO FILE REPLACE)
import pandas as pd

from processing.pdf_extractor import PDFExtractionError

QUADRANTS = ["UL", "UR", "LL", "LR"]


def _quadrant_groups(stats: pd.DataFrame, tube: str) -> list:
    rows = stats[stats["Name"].str.fullmatch(rf"{tube}:(UL|UR|LL|LR)")]
    if rows.empty or len(rows) % 4:
        raise PDFExtractionError(f"{tube} quadrant rows are incomplete.")

    groups = []
    for start in range(0, len(rows), 4):
        group = rows.iloc[start:start + 4]
        if [name.split(":")[1] for name in group["Name"]] != QUADRANTS:
            raise PDFExtractionError(f"{tube} quadrant order is invalid.")
        groups.append(group["%Parent"].tolist())
    return groups


def aggregate_markers(stats: pd.DataFrame, graphs: list) -> pd.DataFrame:
    results = []

    for graph in graphs:
        # match by the four values, never by row order
        match = next(
            (group for group in _quadrant_groups(stats, graph["tube"])
             if all(abs(a - b) < 0.005 for a, b in zip(group, graph["values"]))),
            None,
        )
        if match is None:
            raise PDFExtractionError(
                f"Cross-check failed for {graph['y']} / {graph['x']}."
            )

        ul, ur, _, lr = match
        tube_label = graph["tube"].replace("_", " ")
        results.append({"Marker": graph["y"], "Sum Percent": round(ul + ur, 2), "Tube": tube_label})
        results.append({"Marker": graph["x"], "Sum Percent": round(ur + lr, 2), "Tube": tube_label})

    df = pd.DataFrame(results)
    return df.sort_values("Tube", kind="stable").reset_index(drop=True)