from supabase import create_client


SUPABASE_URL="https://jwektdrgxculmzpluvoy.supabase.co"
SUPABASE_KEY="sb_secret_KJTvcnkpYCmCN96mCSj8uQ_jDKjQ3mZ"

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
