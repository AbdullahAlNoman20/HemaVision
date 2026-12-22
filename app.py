# app.py
import os
import uuid
import json
import logging
import pandas as pd
from datetime import datetime
from flask import Flask, render_template, flash, redirect, url_for
from flask_wtf import FlaskForm
from flask_wtf.file import FileField, FileRequired, FileAllowed
from flask_wtf.csrf import CSRFProtect
from werkzeug.utils import secure_filename
from config import Config
from processing.pdf_extractor import extract_statistics_table, PDFExtractionError
from processing.marker_aggregator import aggregate_tube
from processing.interpreter import interpret_results
from processing.chart_builder import build_vega_lite_spec

app = Flask(__name__)
app.config.from_object(Config)
csrf = CSRFProtect(app)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class UploadForm(FlaskForm):
    report = FileField(
        "Flow Cytometry Report (PDF)",
        validators=[
            FileRequired(message="Please select a file."),
            FileAllowed(["pdf"], message="Only PDF files are allowed."),
        ],
    )


DOCTOR_PROFILE = {
    "name": "Assoc. Prof. Dr. Momena Begum",
    "designation": "Associate Professor, Pediatric Hematology & Oncology",
    "institute": "Bangladesh Medical University",
    "location": "Shahbagh, Dhaka-1000, Bangladesh",
    "photo": "img/dr-momena-begum.png",
}

# To add a photo: put the file in static/img/ and set "photo": "img/<file>.png"
CHAIRMAN_PROFILE = {
    "name": "Prof. Dr. Md. Anwarul Karim",
    "tag": "Department Chairman",
    "designation": "Chairman",
    "institute": "Pediatric Hematology and Oncology Department, BMU",
    "photo": None,
    "initials": "AK",
}

SCIENTIFIC_OFFICER_PROFILE = {
    "name": "Layla Fatema",
    "tag": "Scientific Officer",
    "designation": "Deputy Chief Scientific Officer",
    "photo": None,
    "initials": "LF",
}

# Home page card order
TEAM = [SCIENTIFIC_OFFICER_PROFILE, CHAIRMAN_PROFILE, DOCTOR_PROFILE]

# Report signature order: left, middle, right
SIGNATORIES = [SCIENTIFIC_OFFICER_PROFILE, CHAIRMAN_PROFILE, DOCTOR_PROFILE]

COMING_SOON_SERVICES = [
    {"title": "AI Radiology Assistant", "desc": "X-ray and CT scan analysis", "icon": "scan"},
    {"title": "Cardiology AI Screening", "desc": "ECG pattern risk detection", "icon": "heart"},
    {"title": "Pathology Report AI", "desc": "Histopathology report assistance", "icon": "flask"},
    {"title": "Genomics Insight Engine", "desc": "Genetic marker analysis", "icon": "dna"},
]


def extract_blast_percent(df: pd.DataFrame) -> str:
    # Uses the first gate whose name contains "blast"; takes its last percentage (%Total)
    rows = df[df["Name"].str.contains("blast", case=False, na=False)]
    if rows.empty:
        return ""

    values = pd.to_numeric(rows.iloc[0][["%Parent", "%Grandparent", "%Total"]], errors="coerce").dropna()
    if values.empty or not 0 <= values.iloc[-1] <= 100:
        return ""

    return f"{values.iloc[-1]:.2f}"


@app.route("/", methods=["GET"])
def home():
    return render_template(
        "home.html",
        doctor=DOCTOR_PROFILE,
        team=TEAM,
        services=COMING_SOON_SERVICES,
    )


@app.route("/analyze", methods=["GET"])
def analyze():
    form = UploadForm()
    return render_template("index.html", form=form, doctor=DOCTOR_PROFILE)


@app.route("/process", methods=["POST"])
def process():
    form = UploadForm()

    if not form.validate_on_submit():
        flash("File validation failed. Please try again.")
        return redirect(url_for("analyze"))

    file = form.report.data
    filename = secure_filename(file.filename)

    if not filename:
        flash("Invalid file name.")
        return redirect(url_for("analyze"))

    safe_name = f"{uuid.uuid4().hex}_{filename}"
    save_path = os.path.join(app.config["UPLOAD_FOLDER"], safe_name)

    try:
        os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
        file.save(save_path)

        raw_df = extract_statistics_table(save_path)

        tube1 = aggregate_tube(
            raw_df,
            tube_prefix="Tube_001",
                        marker_groups=[
                ("CD7 APC-A", "cyCD3 V450-A"),
                ("Anti-MPO FITC-A", "CD34 PerCP-Cy5.5-A"),
                ("CD79a PE-A", "CD19 PE-Cy7-A"),
            ],
            tube_label="Tube 001",
        )

        tube2 = aggregate_tube(
            raw_df,
            tube_prefix="Tube_002",
            marker_groups=[
                ("CD13 PE-A", "CD33 APC-R700-A"),
                ("CD10 APC-A", "CD5 PerCP-Cy5.5-A"),
                ("CD117 PE-Cy7-A", "Anti-HLA-DR V450-A"),
            ],
            tube_label="Tube 002",
        )

        combined_df = pd.concat([tube1, tube2], ignore_index=True)
        interpretation = interpret_results(combined_df)
        chart_spec = build_vega_lite_spec(combined_df)

        marker_summary = (
            combined_df.groupby("Marker", sort=False)["Sum Percent"]
            .first()
            .reset_index()
            .to_dict(orient="records")
        )

        now = datetime.now()
        return render_template(
            "report.html",
            doctor=DOCTOR_PROFILE,
            signatories=SIGNATORIES,
            markers=marker_summary,
            interpretation=interpretation,
            report_id=f"BMU-HEM-{now.strftime('%Y%m%d-%H%M')}",
            patient_id=f"BMU-PT-{now.strftime('%Y%m%d-%H%M')}",
            blast_percent=extract_blast_percent(raw_df),
            report_date=now.strftime("%d %B %Y"),
            chart_spec=json.dumps(chart_spec),
        )

    except PDFExtractionError as e:
        logger.warning("PDF extraction failed: %s", e)
        flash("Could not extract data from the PDF. Please upload a valid raw flow cytometry report.")
        return redirect(url_for("analyze"))

    except Exception:
        logger.exception("Unexpected error while processing report")
        flash("Something went wrong while processing the report. Please try again.")
        return redirect(url_for("analyze"))

    finally:
        if os.path.exists(save_path):
            os.remove(save_path)


@app.errorhandler(413)
def file_too_large(e):
    flash("File is too large (max 5 MB).")
    return redirect(url_for("analyze"))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)