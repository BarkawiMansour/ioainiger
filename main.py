import os
import re
import hmac
from datetime import date, datetime, timedelta, timezone
from typing import Literal, Optional

import time
from collections import defaultdict
from fastapi import Request

import jwt  # pip install PyJWT
from fastapi import FastAPI, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.database import supabase
from backend.utils import (
    get_and_lock_token, release_token, create_candidate, delete_candidate,
)

# --- Config (variables d'environnement Render) ---
ADMIN_USERNAME = os.environ["ADMIN_USERNAME"]
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
JWT_SECRET = os.environ["JWT_SECRET"]  # longue chaîne aléatoire
JWT_HOURS = 8
REF_DATE = date(2027, 8, 1)

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://ioai.indabaxniger.com",
        "https://www.ioai.indabaxniger.com",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- Auth JWT ---
bearer = HTTPBearer(auto_error=False)


def require_admin(cred: Optional[HTTPAuthorizationCredentials] = Depends(bearer)):
    if not cred:
        raise HTTPException(status_code=401, detail="Non authentifié")
    try:
        payload = jwt.decode(cred.credentials, JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Session expirée ou invalide")
    return payload


class LoginIn(BaseModel):
    username: str
    password: str


@app.post("/admin/login")
def admin_login(body: LoginIn):
    ok_user = hmac.compare_digest(body.username.encode(), ADMIN_USERNAME.encode())
    ok_pass = hmac.compare_digest(body.password.encode(), ADMIN_PASSWORD.encode())
    if not (ok_user and ok_pass):
        raise HTTPException(status_code=401, detail="Identifiants incorrects")
    token = jwt.encode(
        {"sub": "admin", "exp": datetime.now(timezone.utc) + timedelta(hours=JWT_HOURS)},
        JWT_SECRET,
        algorithm="HS256",
    )
    return {"success": True, "token": token}


# --- Validation inscription ---
def age_at_ref(b: date) -> int:
    return REF_DATE.year - b.year - ((REF_DATE.month, REF_DATE.day) < (b.month, b.day))


class CandidateCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    sexe: Literal["Masculin", "Féminin", "Autre"]
    birthdate: date
    phone: str
    email: str = ""
    city: str = Field(min_length=1, max_length=80)
    school: str = Field(min_length=1, max_length=150)
    address: str = Field(default="", max_length=300)
    category: str
    level: Literal["Collège", "Lycée", "Université", "Autre"]

    @field_validator("phone")
    @classmethod
    def check_phone(cls, v):
        v = re.sub(r"[\s.\-()]", "", v)
        if not re.fullmatch(r"\+?\d{8,15}", v):
            raise ValueError("Numéro de téléphone invalide")
        return v

    @field_validator("email")
    @classmethod
    def check_email(cls, v):
        if v and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
            raise ValueError("Email invalide")
        return v

    @model_validator(mode="after")
    def check_age_category(self):
        age = age_at_ref(self.birthdate)
        if not 5 <= age <= 100:
            raise ValueError("Date de naissance invalide")
        if "Internationale" in self.category:
            if age >= 20:
                raise ValueError(
                    "Catégorie Internationale réservée aux moins de 20 ans au 1er août 2027"
                )
            self.category = "Internationale"
        elif "Nationale" in self.category:
            self.category = "Nationale"
        else:
            raise ValueError("Catégorie invalide")
        return self


# --- Route publique ---
@app.post("/candidate")
def register_candidate(c: CandidateCreate):
    data = c.model_dump(mode="json")

    exists = (
        supabase.table("candidates").select("id")
        .eq("phone", data["phone"]).limit(1).execute()
    )
    if exists.data:
        raise HTTPException(
            status_code=400,
            detail="Vous êtes déjà inscrit. Candidature non retenue.",
        )

    token = get_and_lock_token()
    if not token:
        raise HTTPException(status_code=400, detail="Aucun token disponible")

    data["token"] = token["token"]
    data["id"] = token["id"]

    try:
        create_candidate(data)
    except Exception as e:
        release_token(token["id"])  # le token n'est pas perdu
        msg = str(e).lower()
        if "duplicate" in msg or "23505" in msg:
            raise HTTPException(status_code=400, detail="Vous êtes déjà inscrit.")
        raise HTTPException(status_code=500, detail="Erreur lors de l'enregistrement")

    return data


# --- Routes admin (JWT) ---
@app.get("/candidates", dependencies=[Depends(require_admin)])
def get_candidates():
    res = supabase.table("candidates").select("*").order("id").execute()
    return res.data


@app.delete("/candidate/{candidate_id}", dependencies=[Depends(require_admin)])
def remove_candidate(candidate_id: int):
    if not delete_candidate(candidate_id):
        raise HTTPException(status_code=404, detail="Candidat introuvable")
    return {"success": True}


@app.get("/tokens", dependencies=[Depends(require_admin)])
def get_all_tokens():
    all_tokens, start, batch = [], 0, 1000
    while True:
        res = supabase.table("tokens").select("*").range(start, start + batch - 1).execute()
        if not res.data:
            break
        all_tokens.extend(res.data)
        start += batch
    return all_tokens


class TokenIn(BaseModel):
    id: int
    token: str = Field(min_length=1, max_length=200)


@app.post("/tokens/import", dependencies=[Depends(require_admin)])
def import_tokens(tokens: list[TokenIn]):
    rows = [{"id": t.id, "token": t.token, "used": False} for t in tokens]
    for i in range(0, len(rows), 500):
        supabase.table("tokens").upsert(rows[i:i + 500], on_conflict="id").execute()
    return {"success": True, "count": len(rows)}


@app.delete("/tokens", dependencies=[Depends(require_admin)])
def delete_all_tokens():
    supabase.table("tokens").delete().neq("id", -1).execute()
    return {"success": True}

# Token perdu
_attempts = defaultdict(list)  # ip -> timestamps
MAX_ATTEMPTS, WINDOW = 5, 15 * 60  # 5 essais / 15 min


def _check_rate_limit(request: Request):
    fwd = request.headers.get("x-forwarded-for", "")
    ip = fwd.split(",")[0].strip() if fwd else request.client.host
    now = time.time()
    _attempts[ip] = [t for t in _attempts[ip] if now - t < WINDOW]
    if len(_attempts[ip]) >= MAX_ATTEMPTS:
        raise HTTPException(status_code=429, detail="Trop de tentatives. Réessayez dans 15 minutes.")
    _attempts[ip].append(now)


class RecoverIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    phone: str
    last_name: str = Field(min_length=1, max_length=80)
    birthdate: date


@app.post("/candidate/recover")
def recover_token(body: RecoverIn, request: Request):
    _check_rate_limit(request)

    phone = re.sub(r"[\s.\-()]", "", body.phone)
    res = (
        supabase.table("candidates")
        .select("token, first_name, last_name, category, birthdate")
        .eq("phone", phone).limit(1).execute()
    )
    c = res.data[0] if res.data else None

    # Même message si téléphone inconnu ou infos incorrectes (pas d'énumération)
    if (
        not c
        or str(c["birthdate"])[:10] != body.birthdate.isoformat()
        or c["last_name"].strip().lower() != body.last_name.lower()
    ):
        raise HTTPException(status_code=404, detail="Informations incorrectes ou candidature introuvable.")

    return {
        "token": c["token"],
        "first_name": c["first_name"],
        "last_name": c["last_name"],
        "category": c["category"],
    }
