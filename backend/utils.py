from datetime import datetime
from backend.database import supabase


def get_and_lock_token():
    """Récupère UN token libre et le marque utilisé (atomique côté SQL)."""
    res = supabase.rpc("get_and_lock_token").execute()
    if not res.data:
        return None
    return res.data[0]  # {id, token}


def release_token(token_id: int):
    """Remet un token en 'disponible' si l'inscription a échoué."""
    try:
        supabase.table("tokens").update({"used": False}).eq("id", token_id).execute()
    except Exception as e:
        print(f"[ALERTE] Token {token_id} non libéré : {e}")


def create_candidate(data: dict):
    data["date"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    res = supabase.table("candidates").insert(data).execute()
    return res.data


def delete_candidate(candidate_id: int):
    res = supabase.table("candidates").delete().eq("id", candidate_id).execute()
    return bool(res.data)
