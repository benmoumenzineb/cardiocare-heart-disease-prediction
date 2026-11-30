from __future__ import annotations

import json
import os
import time
from datetime import date
from pathlib import Path
from typing import Literal

import joblib
import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field

from backend.database import connect, initialize_database
from backend.security import TOKEN_TTL_SECONDS, create_token, hash_password, read_token, token_digest, verify_password

ROOT = Path(__file__).resolve().parent.parent
MODEL_PATH = Path(os.getenv("MODEL_PATH", ROOT / "pipeline_heart.joblib"))
FEATURES = ["Age", "Sex", "ChestPainType", "RestingBP", "Cholesterol", "FastingBS", "RestingECG", "MaxHR", "ExerciseAngina", "Oldpeak", "ST_Slope"]
THRESHOLD = 0.5

app = FastAPI(title="CardioCare API", version="0.3.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:5174"],
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Patient-ID"],
)
model = None


class ClinicalInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    Age: int = Field(ge=18, le=110)
    Sex: Literal["M", "F"]
    ChestPainType: Literal["ASY", "ATA", "NAP", "TA"]
    RestingBP: int = Field(ge=60, le=250)
    Cholesterol: int = Field(ge=50, le=700)
    FastingBS: int = Field(ge=0, le=1)
    RestingECG: Literal["Normal", "ST", "LVH"]
    MaxHR: int = Field(ge=40, le=230)
    ExerciseAngina: Literal["Y", "N"]
    Oldpeak: float = Field(ge=-3, le=7)
    ST_Slope: Literal["Up", "Flat", "Down"]


class LoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class AccountInput(LoginInput):
    display_name: str = Field(min_length=2, max_length=100)
    role: Literal["doctor", "nurse"]
    password: str = Field(min_length=12, max_length=256)


class PatientInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: str = Field(min_length=2, max_length=120)
    patient_code: str | None = Field(default=None, max_length=40)
    birth_date: date | None = None
    sex: Literal["M", "F"] | None = None


class PatientSearch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    search: str = Field(default="", max_length=120)


class FeedbackInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=1000)


class ConfirmationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    diagnosis: Literal[0, 1]


def _user_public(row) -> dict:
    return {"id": row["id"], "username": row["username"], "display_name": row["display_name"], "role": row["role"], "active": bool(row["active"])}


def current_user(authorization: str | None = Header(default=None)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Connectez-vous pour continuer.")
    user_id = read_token(authorization.removeprefix("Bearer ").strip())
    if user_id is None:
        raise HTTPException(status_code=401, detail="Session expirée. Connectez-vous à nouveau.")
    with connect() as db:
        user = db.execute(
            "SELECT u.id, u.username, u.display_name, u.role, u.active "
            "FROM users u JOIN sessions s ON s.user_id=u.id "
            "WHERE u.id=? AND s.token_hash=? AND s.revoked=0 AND s.expires_at>?",
            (user_id, token_digest(authorization.removeprefix("Bearer ").strip()), int(time.time())),
        ).fetchone()
    if user is None or not user["active"]:
        raise HTTPException(status_code=401, detail="Ce compte est indisponible.")
    return _user_public(user)


def require_doctor(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "doctor":
        raise HTTPException(status_code=403, detail="Cette action est réservée aux médecins.")
    return user


def _patient_or_404(db, patient_id: int, *, active: bool = True):
    suffix = " AND active=1" if active else ""
    patient = db.execute(f"SELECT * FROM patients WHERE id=?{suffix}", (patient_id,)).fetchone()
    if patient is None:
        raise HTTPException(status_code=404, detail="Dossier patient introuvable.")
    return patient


def _patient_public(row) -> dict:
    return {"id": row["id"], "patient_code": row["patient_code"], "full_name": row["full_name"], "birth_date": row["birth_date"], "sex": row["sex"], "active": bool(row["active"]), "created_at": row["created_at"], "updated_at": row["updated_at"]}


def _evaluation_public(row) -> dict:
    return {
        "id": row["id"], "patient_id": row["patient_id"], "patient_name": row["patient_name"] if "patient_name" in row.keys() else None, "performed_by": row["performed_by"],
        "performed_by_name": row["performed_by_name"], "clinical_data": json.loads(row["clinical_json"]),
        "prediction": row["prediction"], "probability": row["probability"],
        "response_time_ms": row["response_time_ms"], "confirmed_diagnosis": row["confirmed_diagnosis"],
        "confirmed_by": row["confirmed_by"], "confirmed_by_name": row["confirmed_by_name"],
        "confirmed_at": row["confirmed_at"], "created_at": row["created_at"],
    }


@app.on_event("startup")
def startup() -> None:
    global model
    initialize_database()
    if MODEL_PATH.exists():
        model = joblib.load(MODEL_PATH)


@app.get("/api/health")
def health():
    return {"status": "ok", "api_version": app.version, "model_loaded": model is not None, "database_ready": True, "auth_enabled": True}


@app.post("/api/auth/login")
def login(payload: LoginInput):
    with connect() as db:
        row = db.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (payload.username.strip(),)).fetchone()
    if row is None or not row["active"] or not verify_password(payload.password, row["password_hash"]):
        raise HTTPException(status_code=401, detail="Identifiants incorrects ou compte désactivé.")
    token = create_token(row["id"])
    with connect() as db:
        db.execute("DELETE FROM sessions WHERE expires_at<=? OR revoked=1", (int(time.time()),))
        db.execute("INSERT INTO sessions(token_hash, user_id, expires_at) VALUES (?, ?, ?)", (token_digest(token), row["id"], int(time.time()) + TOKEN_TTL_SECONDS))
    return {"access_token": token, "token_type": "bearer", "user": _user_public(row)}


@app.get("/api/auth/me")
def who_am_i(user: dict = Depends(current_user)):
    return user


@app.post("/api/auth/logout")
def logout(authorization: str | None = Header(default=None), _user: dict = Depends(current_user)):
    token = authorization.removeprefix("Bearer ").strip()
    with connect() as db:
        db.execute("UPDATE sessions SET revoked=1 WHERE token_hash=?", (token_digest(token),))
    return {"status": "logged_out"}


@app.get("/api/users")
def list_users(_user: dict = Depends(require_doctor)):
    with connect() as db:
        rows = db.execute("SELECT id, username, display_name, role, active, created_at FROM users ORDER BY display_name").fetchall()
    return [dict(row) for row in rows]


@app.post("/api/users", status_code=201)
def create_user(payload: AccountInput, user: dict = Depends(require_doctor)):
    username = payload.username.strip()
    if not username:
        raise HTTPException(status_code=422, detail="Le nom de compte est requis.")
    try:
        with connect() as db:
            cursor = db.execute(
                "INSERT INTO users(username, display_name, role, password_hash) VALUES (?, ?, ?, ?)",
                (username, payload.display_name.strip(), payload.role, hash_password(payload.password)),
            )
            new_id = cursor.lastrowid
            db.execute("INSERT INTO audit_log(user_id, action, entity_type, entity_id) VALUES (?, 'create', 'user', ?)", (user["id"], new_id))
            row = db.execute("SELECT id, username, display_name, role, active FROM users WHERE id=?", (new_id,)).fetchone()
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise HTTPException(status_code=409, detail="Ce nom de compte existe déjà.") from exc
        raise
    return _user_public(row)


@app.delete("/api/users/{user_id}")
def deactivate_user(user_id: int, user: dict = Depends(require_doctor)):
    if user_id == user["id"]:
        raise HTTPException(status_code=409, detail="Un médecin ne peut pas désactiver son propre compte.")
    with connect() as db:
        cursor = db.execute("UPDATE users SET active=0 WHERE id=? AND active=1", (user_id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Compte introuvable ou déjà désactivé.")
        db.execute("INSERT INTO audit_log(user_id, action, entity_type, entity_id) VALUES (?, 'deactivate', 'user', ?)", (user["id"], user_id))
    return {"status": "deactivated"}


@app.get("/api/dashboard")
def dashboard(_user: dict = Depends(current_user)):
    with connect() as db:
        patients = db.execute("SELECT COUNT(*) FROM patients WHERE active=1").fetchone()[0]
        evaluations_today = db.execute("SELECT COUNT(*) FROM evaluations WHERE date(created_at)=date('now')").fetchone()[0]
        avg_ms = db.execute("SELECT AVG(response_time_ms) FROM evaluations").fetchone()[0]
        confirmed = db.execute("SELECT COUNT(*) FROM evaluations WHERE confirmed_diagnosis IS NOT NULL").fetchone()[0]
        feedback_count = db.execute("SELECT COUNT(*) FROM feedback").fetchone()[0]
        feedback_average = db.execute("SELECT AVG(rating) FROM feedback").fetchone()[0]
    return {"patients_count": patients, "evaluations_today": evaluations_today, "average_response_ms": round(avg_ms, 2) if avg_ms is not None else None, "confirmed_diagnoses": confirmed, "feedback_count": feedback_count, "feedback_average": round(feedback_average, 2) if feedback_average is not None else None}


@app.get("/api/patients")
def list_patients(limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0), _user: dict = Depends(current_user)):
    return _find_patients("", limit, offset)


def _find_patients(search: str, limit: int, offset: int):
    pattern = f"%{search.strip()}%"
    with connect() as db:
        rows = db.execute(
            "SELECT p.*, COUNT(e.id) AS evaluation_count, MAX(e.created_at) AS last_evaluation_at "
            "FROM patients p LEFT JOIN evaluations e ON e.patient_id=p.id "
            "WHERE p.active=1 AND (p.full_name LIKE ? OR p.patient_code LIKE ?) "
            "GROUP BY p.id ORDER BY p.full_name LIMIT ? OFFSET ?",
            (pattern, pattern, limit, offset),
        ).fetchall()
    return [{**_patient_public(row), "evaluation_count": row["evaluation_count"], "last_evaluation_at": row["last_evaluation_at"]} for row in rows]


@app.post("/api/patients/search")
def search_patients(payload: PatientSearch, _user: dict = Depends(current_user)):
    return _find_patients(payload.search, 100, 0)


@app.post("/api/patients", status_code=201)
def create_patient(payload: PatientInput, user: dict = Depends(require_doctor)):
    try:
        with connect() as db:
            cursor = db.execute(
                "INSERT INTO patients(patient_code, full_name, birth_date, sex, created_by) VALUES (?, ?, ?, ?, ?)",
                (payload.patient_code.strip() or None if payload.patient_code else None, payload.full_name.strip(), payload.birth_date.isoformat() if payload.birth_date else None, payload.sex, user["id"]),
            )
            patient_id = cursor.lastrowid
            db.execute("INSERT INTO audit_log(user_id, action, entity_type, entity_id) VALUES (?, 'create', 'patient', ?)", (user["id"], patient_id))
            row = db.execute("SELECT * FROM patients WHERE id=?", (patient_id,)).fetchone()
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise HTTPException(status_code=409, detail="Ce numéro de dossier est déjà utilisé.") from exc
        raise
    return _patient_public(row)


@app.put("/api/patients/{patient_id}")
def update_patient(patient_id: int, payload: PatientInput, user: dict = Depends(require_doctor)):
    try:
        with connect() as db:
            _patient_or_404(db, patient_id)
            db.execute(
                "UPDATE patients SET patient_code=?, full_name=?, birth_date=?, sex=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
                (payload.patient_code.strip() or None if payload.patient_code else None, payload.full_name.strip(), payload.birth_date.isoformat() if payload.birth_date else None, payload.sex, patient_id),
            )
            db.execute("INSERT INTO audit_log(user_id, action, entity_type, entity_id) VALUES (?, 'update', 'patient', ?)", (user["id"], patient_id))
            row = db.execute("SELECT * FROM patients WHERE id=?", (patient_id,)).fetchone()
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise HTTPException(status_code=409, detail="Ce numéro de dossier est déjà utilisé.") from exc
        raise
    return _patient_public(row)


@app.delete("/api/patients/{patient_id}")
def archive_patient(patient_id: int, user: dict = Depends(require_doctor)):
    with connect() as db:
        _patient_or_404(db, patient_id)
        db.execute("UPDATE patients SET active=0, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?", (patient_id,))
        db.execute("INSERT INTO audit_log(user_id, action, entity_type, entity_id) VALUES (?, 'archive', 'patient', ?)", (user["id"], patient_id))
    return {"status": "archived"}


@app.get("/api/patients/{patient_id}/evaluations")
def patient_evaluations(patient_id: int, limit: int = Query(default=100, ge=1, le=500), _user: dict = Depends(current_user)):
    with connect() as db:
        _patient_or_404(db, patient_id, active=False)
        rows = db.execute(
            "SELECT e.*, p.full_name AS patient_name, u.display_name AS performed_by_name, c.display_name AS confirmed_by_name "
            "FROM evaluations e JOIN patients p ON p.id=e.patient_id JOIN users u ON u.id=e.performed_by LEFT JOIN users c ON c.id=e.confirmed_by "
            "WHERE e.patient_id=? ORDER BY e.created_at DESC LIMIT ?", (patient_id, limit),
        ).fetchall()
    return [_evaluation_public(row) for row in rows]


@app.post("/api/predict")
def predict(payload: ClinicalInput, patient_id: int = Header(alias="X-Patient-ID", gt=0), user: dict = Depends(current_user)):
    if model is None:
        raise HTTPException(status_code=503, detail="Le modèle est indisponible. Redémarrez l’application et vérifiez le pipeline.")
    started = time.perf_counter()
    values = payload.model_dump()
    frame = pd.DataFrame([{key: values[key] for key in FEATURES}], columns=FEATURES)
    try:
        probability = float(model.predict_proba(frame)[0, 1])
        prediction = int(probability >= THRESHOLD)
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Le pipeline n’a pas pu traiter ces données.") from exc
    duration_ms = (time.perf_counter() - started) * 1000
    with connect() as db:
        _patient_or_404(db, patient_id)
        cursor = db.execute(
            "INSERT INTO evaluations(patient_id, performed_by, clinical_json, prediction, probability, response_time_ms) VALUES (?, ?, ?, ?, ?, ?)",
            (patient_id, user["id"], json.dumps(values, ensure_ascii=False, separators=(",", ":")), prediction, probability, duration_ms),
        )
        evaluation_id = cursor.lastrowid
        db.execute("INSERT INTO audit_log(user_id, action, entity_type, entity_id) VALUES (?, 'predict', 'evaluation', ?)", (user["id"], evaluation_id))
    return {"prediction": prediction, "probability": probability, "evaluation_id": evaluation_id, "response_time_ms": round(duration_ms, 2)}


@app.post("/api/evaluations/{evaluation_id}/feedback")
def save_feedback(evaluation_id: int, payload: FeedbackInput, user: dict = Depends(current_user)):
    with connect() as db:
        if db.execute("SELECT 1 FROM evaluations WHERE id=?", (evaluation_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="Évaluation introuvable.")
        db.execute(
            "INSERT INTO feedback(evaluation_id, user_id, rating, comment) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(evaluation_id, user_id) DO UPDATE SET rating=excluded.rating, comment=excluded.comment, created_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')",
            (evaluation_id, user["id"], payload.rating, payload.comment.strip()),
        )
    return {"status": "saved"}


@app.post("/api/evaluations/{evaluation_id}/confirmation")
def confirm_diagnosis(evaluation_id: int, payload: ConfirmationInput, user: dict = Depends(require_doctor)):
    with connect() as db:
        cursor = db.execute(
            "UPDATE evaluations SET confirmed_diagnosis=?, confirmed_by=?, confirmed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
            (payload.diagnosis, user["id"], evaluation_id),
        )
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Évaluation introuvable.")
        db.execute("INSERT INTO audit_log(user_id, action, entity_type, entity_id) VALUES (?, 'confirm', 'evaluation', ?)", (user["id"], evaluation_id))
    return {"status": "confirmed"}


@app.get("/api/evaluations/confirmed")
def confirmed_cases(limit: int = Query(default=500, ge=1, le=5000), _user: dict = Depends(require_doctor)):
    with connect() as db:
        rows = db.execute("SELECT clinical_json, confirmed_diagnosis FROM evaluations WHERE confirmed_diagnosis IS NOT NULL ORDER BY confirmed_at DESC LIMIT ?", (limit,)).fetchall()
    return [{**json.loads(row["clinical_json"]), "HeartDisease": row["confirmed_diagnosis"]} for row in rows]


@app.get("/api/evaluations/recent")
def recent_evaluations(limit: int = Query(default=10, ge=1, le=100), _user: dict = Depends(current_user)):
    with connect() as db:
        rows = db.execute(
            "SELECT e.*, p.full_name AS patient_name, u.display_name AS performed_by_name, c.display_name AS confirmed_by_name "
            "FROM evaluations e JOIN patients p ON p.id=e.patient_id JOIN users u ON u.id=e.performed_by LEFT JOIN users c ON c.id=e.confirmed_by "
            "ORDER BY e.created_at DESC LIMIT ?", (limit,),
        ).fetchall()
    return [_evaluation_public(row) for row in rows]
